"""snack01 (Tad 2026-12-20 «add marquesitas, no free americano»): a category can be a «treat» (antojo) — sold like anything
else, but it does not make an Americano free and it is not a drink (no stamp, never the free drink)."""
from sqlalchemy import select

from test_cafe01 import _biz
from test_cafe03 import TEL, _last_sale, _ring, _setup
from test_web import csrf
from valeria_one import db
from valeria_one.services import cafe as CF


def _marquesita(client):
    t, ids, oat, P = _setup(client, need=3)
    tok = csrf(client, "/cafe/menu")
    client.post("/cafe/menu/cat", data={"csrf": tok, "name": "Marquesitas", "name_en": "Marquesitas", "kind": "snack"})
    with db.tx() as conn:
        m = CF.menu(conn, _biz()["id"])
    cat = next(c for c in m["cats"] if c["name"] == "Marquesitas")
    assert cat["snack"] is True and cat["food"] is False
    client.post("/cafe/menu/item", data={"csrf": tok, "cat": cat["id"], "name": "Marquesita de queso", "size_price_0": "50", "on": "1"})
    with db.tx() as conn:
        ids = {i["name"]: i["id"] for i in CF.menu(conn, _biz()["id"])["items"]}
    return ids, cat, tok


def test_a_treat_gives_no_free_americano_and_no_stamp(client):
    ids, cat, tok = _marquesita(client)
    r = _ring(client, [{"item": ids["Marquesita de queso"]}, {"item": ids["Americano"]}], phone=TEL)
    assert r.status_code == 200, r.text
    assert _last_sale()["total_minor"] == 5000 + 3500                    # Americano paid: a marquesita is not food
    with db.tx() as conn:
        assert CF.stamps(conn, _biz()["id"], CF.norm_phone(_biz(), TEL)) == 1   # only the Americano
    _ring(client, [{"item": ids["Americano"]}], phone=TEL)
    _ring(client, [{"item": ids["Americano"]}], phone=TEL)              # 3 stamps → may redeem
    r = _ring(client, [{"item": ids["Marquesita de queso"]}, {"item": ids["Americano"]}], phone=TEL, redeem="1")
    assert r.status_code == 200 and r.json()["cafe"]["loyal_free"] == 3500     # the drink is free, never the dearer marquesita
    assert _ring(client, [{"item": ids["Marquesita de queso"]}], phone=TEL, redeem="1").status_code == 400
    j = client.get("/c/de-pinta-t/menu.json").json()
    c = next(c for c in j["categories"] if c["name"] == "Marquesitas")
    assert c["food"] is False                                            # the website gives no free Americano either


def test_kind_is_kept_and_the_old_checkbox_still_works(client):
    ids, cat, tok = _marquesita(client)
    client.post("/cafe/menu/cat", data={"csrf": tok, "id": cat["id"], "name": "Marquesitas", "kind": "food"})
    with db.tx() as conn:
        c = next(c for c in CF.menu(conn, _biz()["id"])["cats"] if c["id"] == cat["id"])
    assert c["food"] is True and c["snack"] is False
    client.post("/cafe/menu/cat", data={"csrf": tok, "id": cat["id"], "name": "Marquesitas", "kind": "bogus"})
    with db.tx() as conn:
        c = next(c for c in CF.menu(conn, _biz()["id"])["cats"] if c["id"] == cat["id"])
    assert c["food"] is False and c["snack"] is False                    # unknown kind = drink, as with no checkbox
    html = client.get("/cafe/menu").text
    assert 'value="snack"' in html and "Antojo" in html
