"""cafe01 (Tad 2026-12-19 «usm go build the admin» — De Pinta con Valé): a café's own admin — menu, register, orders, day close."""
import io
import json
import re

from sqlalchemy import select, update

from test_web import csrf, signup
from valeria_one import db
from valeria_one.services import cafe as CF


def _cafe(client, on=True):
    signup(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(name="De Pinta", slug="de-pinta-t", features={"cafe_admin": on}))
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
    return biz


def _menu(client):
    """Owner builds the menu through the screens: 2 categories, 2 extras, Americano (free with food), Latte (hot/iced), cookie."""
    tok = csrf(client, "/cafe/menu")
    client.post("/cafe/menu/cat", data={"csrf": tok, "name": "Café", "name_en": "Coffee"})
    client.post("/cafe/menu/cat", data={"csrf": tok, "name": "Galletas", "name_en": "Cookies", "food": "1"})
    client.post("/cafe/menu/extra", data={"csrf": tok, "name": "Leche de avena", "name_en": "Oat milk", "price": "10"})
    client.post("/cafe/menu/extra", data={"csrf": tok, "name": "Shot extra", "price": "15"})
    with db.tx() as conn:
        m = CF.menu(conn, _biz()["id"])
    cafe, gal = m["cats"][0]["id"], m["cats"][1]["id"]
    oat, shot = m["extras"][0]["id"], m["extras"][1]["id"]
    client.post("/cafe/menu/item", data={"csrf": tok, "cat": cafe, "name": "Americano", "size_name_0": "Chico", "size_price_0": "35",
                                         "size_name_1": "Grande", "size_price_1": "45", "temp": "hot", "extras": shot,
                                         "free_with_food": "1", "on": "1"})
    client.post("/cafe/menu/item", data={"csrf": tok, "cat": cafe, "name": "Latte", "size_name_0": "Chico", "size_price_0": "50",
                                         "size_name_1": "Grande", "size_price_1": "60", "temp": "both", "extras": [oat, shot], "on": "1"})
    client.post("/cafe/menu/item", data={"csrf": tok, "cat": gal, "name": "Galleta chocochip", "size_price_0": "30", "on": "1"})
    with db.tx() as conn:
        m = CF.menu(conn, _biz()["id"])
    ids = {i["name"]: i["id"] for i in m["items"]}
    return tok, m, ids, oat, shot


def _biz():
    with db.tx() as conn:
        return dict(conn.execute(select(db.businesses)).mappings().one())


def test_off_unless_switched_on(client):
    _cafe(client, on=False)
    assert client.get("/cafe").status_code == 404
    assert client.get("/c/de-pinta-t/menu.json").status_code == 404


def test_menu_built_on_screen_and_shown_on_the_website(client):
    _cafe(client)
    tok, m, ids, oat, shot = _menu(client)
    assert [c["name"] for c in m["cats"]] == ["Café", "Galletas"] and m["cats"][1]["food"] is True
    lat = next(i for i in m["items"] if i["name"] == "Latte")
    assert lat["sizes"] == [{"name": "Chico", "name_en": "", "price_minor": 5000}, {"name": "Grande", "name_en": "", "price_minor": 6000}]
    assert lat["temp"] == "both" and lat["extras"] == [oat, shot]
    # two sizes, one without a name: refused (nothing half-saved)
    client.post("/cafe/menu/item", data={"csrf": tok, "cat": m["cats"][0]["id"], "name": "Mocha", "size_price_0": "50", "size_price_1": "60"})
    with db.tx() as conn:
        assert "Mocha" not in [i["name"] for i in CF.menu(conn, _biz()["id"])["items"]]
    # hide the cookie: gone from the website, still in the admin
    client.post("/cafe/menu/item_on", data={"csrf": tok, "id": ids["Galleta chocochip"]})
    j = client.get("/c/de-pinta-t/menu.json").json()
    names = [i["name"] for c in j["categories"] for i in c["items"]]
    assert names == ["Americano", "Latte"] and "Galletas" not in [c["name"] for c in j["categories"]]
    assert j["categories"][0]["items"][1]["sizes"][1]["price"].startswith("$") and "cost" not in json.dumps(j)
    page = client.get("/cafe/menu").text
    assert "Galleta chocochip" in page and "built-in method" not in page and ">Productos<" in page
    client.post("/cafe/menu/item_on", data={"csrf": tok, "id": ids["Galleta chocochip"]})
    # order: Latte up above Americano
    client.post("/cafe/menu/item_up", data={"csrf": tok, "id": ids["Latte"]})
    with db.tx() as conn:
        assert [i["name"] for i in CF.menu(conn, _biz()["id"])["items"]][:2] == ["Latte", "Americano"]
    # a category with items can't be deleted
    client.post("/cafe/menu/cat_del", data={"csrf": tok, "id": m["cats"][0]["id"]})
    with db.tx() as conn:
        assert len(CF.menu(conn, _biz()["id"])["cats"]) == 2


def test_photo_is_reencoded_and_public_only_while_the_cafe_is_on(client):
    _cafe(client)
    tok, m, ids, *_ = _menu(client)
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 100, 50)).save(buf, "PNG")
    client.post("/cafe/menu/foto", data={"csrf": tok, "id": ids["Americano"]}, files={"photo": ("a.png", buf.getvalue(), "image/png")})
    client.post("/cafe/menu/foto", data={"csrf": tok, "id": ids["Latte"]}, files={"photo": ("x.png", b"<svg onload=alert(1)>", "image/png")})
    with db.tx() as conn:
        mm = CF.menu(conn, _biz()["id"])
    pid = next(i for i in mm["items"] if i["name"] == "Americano")["photo"]
    assert pid and next(i for i in mm["items"] if i["name"] == "Latte")["photo"] is None
    r = client.get(f"/c/foto/{pid}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8"
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(features={"cafe_admin": False}))
    assert client.get(f"/c/foto/{pid}").status_code == 404


def test_register_prices_are_the_servers_and_the_americano_is_free_with_food(client):
    _cafe(client)
    tok, m, ids, oat, shot = _menu(client)
    tok = csrf(client, "/cafe/caja")
    picks = [{"item": ids["Americano"], "size": 1, "qty": 1, "unit_minor": 1},          # a made-up price is ignored
             {"item": ids["Galleta chocochip"], "size": 0, "qty": 1},
             {"item": ids["Latte"], "size": 1, "temp": "cold", "extras": [oat], "qty": 2}]
    r = client.post("/cafe/caja", data={"csrf": tok, "pay": "efectivo", "cash": "300", "picks": json.dumps(picks)})
    assert r.status_code == 200, r.text
    with db.tx() as conn:
        s = dict(conn.execute(select(db.pos_sales)).mappings().one())
    # Americano grande 45 free (one cookie) · cookie 30 · 2× latte grande frío + avena (60+10)
    assert s["discount_minor"] == 4500 and s["total_minor"] == 30 * 100 + 2 * 7000 and s["method"] == "cash"
    assert s["change_minor"] == 30000 - s["total_minor"] and "Latte (Grande, Frío, Leche de avena)" in json.dumps(s["lines"], ensure_ascii=False)
    # an extra the item doesn't take, a hidden item, a transfer
    bad = client.post("/cafe/caja", data={"csrf": tok, "pay": "tarjeta", "picks": json.dumps([{"item": ids["Americano"], "extras": [oat]}])})
    assert bad.status_code == 400
    r = client.post("/cafe/caja", data={"csrf": tok, "pay": "transferencia", "picks": json.dumps([{"item": ids["Americano"], "size": 0}])})
    assert r.status_code == 200
    with db.tx() as conn:
        last = conn.execute(select(db.pos_sales).order_by(db.pos_sales.c.number.desc())).mappings().first()
    assert last["method"] == "other" and last["total_minor"] == 3500 and last["discount_minor"] == 0


def test_website_order_queue_charge_once_and_transfer_reference(client):
    _cafe(client)
    tok, m, ids, oat, shot = _menu(client)
    client.post("/cafe/menu/orders", data={"csrf": tok, "pickup": "1", "sala": "1", "delivery": "1", "zone_name_0": "Campus",
                                           "zone_fee_0": "10", "zone_min_0": "0", "zone_name_1": "Cerca", "zone_fee_1": "30",
                                           "zone_min_1": "120", "transfer": "Banco X · Café SA · CLABE de ejemplo"})
    body = {"name": "Ana López", "phone": "9991234567", "mode": "llevar", "pay": "transferencia", "detail": "en 15 min",
            "lines": [{"item": ids["Latte"], "size": 0, "temp": "hot", "qty": 1}]}
    r = client.post("/c/de-pinta-t/pedido", json=body)
    j = r.json()
    assert r.status_code == 200 and j["ok"] and j["number"] == 1 and j["transfer"].startswith("Banco X")
    assert 5000 - 99 <= j["total_minor"] <= 5000 - 1                                   # 1–99 centavos off: a unique amount
    assert r.headers["access-control-allow-origin"] == "*"
    # delivery below the zone minimum, a mode not offered, no phone: refused
    assert client.post("/c/de-pinta-t/pedido", json={**body, "mode": "entrega", "zone": "z1"}).status_code == 400
    assert client.post("/c/de-pinta-t/pedido", json={**body, "phone": ""}).status_code == 400
    ok = client.post("/c/de-pinta-t/pedido", json={**body, "mode": "entrega", "zone": "z0", "pay": "efectivo", "cash": "100"})
    assert ok.status_code == 200 and ok.json()["total_minor"] == 5000 + 1000
    page = client.get("/cafe").text
    assert "#1" in page and "Ana López" in page and "wa.me/52" in page and "Revise en SU banco" in page
    with db.tx() as conn:
        o1 = conn.execute(select(db.cafe_orders).where(db.cafe_orders.c.number == 1)).mappings().one()
    tok = csrf(client, "/cafe")
    client.post(f"/cafe/pedido/{o1['id']}", data={"csrf": tok, "act": "listo"})          # a step forward skipping one is fine
    client.post(f"/cafe/pedido/{o1['id']}", data={"csrf": tok, "act": "preparando"})     # backwards: refused
    client.post(f"/cafe/pedido/{o1['id']}", data={"csrf": tok, "act": "charge"})
    client.post(f"/cafe/pedido/{o1['id']}", data={"csrf": tok, "act": "charge"})          # twice: still one sale
    client.post(f"/cafe/pedido/{o1['id']}", data={"csrf": tok, "act": "cancelado"})       # paid: can't cancel
    with db.tx() as conn:
        o1 = conn.execute(select(db.cafe_orders).where(db.cafe_orders.c.number == 1)).mappings().one()
        sales = conn.execute(select(db.pos_sales)).mappings().all()
    assert o1["status"] == "listo" and o1["paid"] and len(sales) == 1
    assert sales[0]["total_minor"] == o1["total_minor"] and sales[0]["method"] == "other" and sales[0]["id"] == o1["sale_id"]


def test_employee_sees_orders_register_and_a_blind_count_only(client):
    _cafe(client)
    _menu(client)
    tok = csrf(client, "/cafe/equipo")
    client.post("/cafe/equipo", data={"csrf": tok, "do": "add", "name": "Luz Pérez", "username": "luz", "password": "una-clave-de-luz"})
    with db.tx() as conn:
        email = conn.execute(select(db.users.c.email).where(db.users.c.email.like("luz@%"))).scalar()
    assert email
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    s = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    stok = re.search(r'name="csrf" value="([^"]+)"', s.get("/login").text).group(1)
    s.post("/login", data={"csrf": stok, "email": email, "password": "una-clave-de-luz"})
    t = s.get("/cafe").text
    assert "/cafe/caja" in t and 'href="/cafe/menu"' not in t and 'href="/cafe/equipo"' not in t
    for page in ("/cafe/menu", "/cafe/equipo"):
        r = s.get(page, follow_redirects=False)
        assert r.status_code in (302, 303) and r.headers["location"] == "/cafe", page
    c = s.get("/cafe/corte").text
    assert "Contado en caja" in c and "Neto del día" not in c and "Debe haber" not in c
    ctok = re.search(r'name="csrf" value="([^"]+)"', c).group(1)
    s.post("/cafe/corte", data={"csrf": ctok, "float": "500", "counted": "480"})
    with db.tx() as conn:
        d = conn.execute(select(db.pos_days)).mappings().one()
    assert d["float_minor"] == 50000 and d["counted_minor"] == 48000 and d["expected_minor"] == 50000
    assert "Diferencia" in client.get("/cafe/corte").text                                # the owner sees it


def test_one_migration_head(client):
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    assert len(script.get_heads()) == 1 and script.get_revision("e1c4a7b9d2f6").down_revision == "d7a3f1c9e5b2"   # cafe03 sits on top


def test_hostile_input_is_refused_cleanly(client):
    _cafe(client)
    tok, m, ids, oat, shot = _menu(client)
    client.post("/cafe/menu/item", data={"csrf": tok, "id": ids["Latte"], "cat": m["cats"][0]["id"], "name": "</script><b>x", "size_price_0": "50", "on": "1"})
    t = client.get("/cafe/caja").text
    assert "</script><b>x" not in t and "\\u003c/script" in t                       # tojson escapes < in the register menu
    for bad in ({"item": ids["Americano"], "extras": {"a": 1}}, {"item": ids["Americano"], "extras": "x"}, "nope", {"item": ids["Americano"], "qty": 99}):
        r = client.post("/c/de-pinta-t/pedido", json={"name": "Ana", "phone": "9991234567", "mode": "llevar", "pay": "efectivo", "lines": [bad]})
        assert r.status_code == 400, bad


def test_a_second_charge_racing_the_first_is_voided_not_kept(client, monkeypatch):
    _cafe(client)
    tok, m, ids, *_ = _menu(client)
    o = client.post("/c/de-pinta-t/pedido", json={"name": "Ana", "phone": "9991234567", "mode": "llevar", "pay": "tarjeta",
                                                   "lines": [{"item": ids["Latte"], "size": 0}]}).json()
    with db.tx() as conn:
        oid = conn.execute(select(db.cafe_orders.c.id)).scalar()
    biz = _biz()
    real_get = CF.get_order
    monkeypatch.setattr(CF, "get_order", lambda *a, **k: {**real_get(*a, **k), "paid": False})   # both taps read «not paid»
    CF.charge(biz, "t", oid)
    import pytest
    with pytest.raises(CF.Invalid):
        CF.charge(biz, "t", oid)
    with db.tx() as conn:
        sales = conn.execute(select(db.pos_sales).order_by(db.pos_sales.c.number)).mappings().all()
    assert [s["status"] for s in sales] == ["paid", "void"] and o["ok"]


def test_the_cafes_own_address_serves_its_admin_and_feed(client):
    """cafe02 (v0.76.1): at depinta.valai.mx the admin, the menu feed and orders must not be sent to the main address
    (v0.76.0 forgot /cafe and /c/ in the own-address list: /cafe there went to valeriaone.valai.mx)."""
    _cafe(client)
    _menu(client)
    from valeria_one.web import studio as STU
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(studio_host="cafe-t.example"))
    STU._hosts["at"] = 0
    h = {"host": "cafe-t.example"}
    r = client.get("/cafe", headers=h, follow_redirects=False)
    assert r.status_code == 200 and "Pedidos" in r.text, (r.status_code, r.headers.get("location"))
    assert client.get("/c/de-pinta-t/menu.json", headers=h).json()["categories"]
    r = client.get("/app/contacts", headers=h, follow_redirects=False)                  # the rest of the office: as before
    assert r.status_code in (200, 302, 303)
    r = client.get("/pricing", headers=h, follow_redirects=False)                       # not the café's: to the main address
    assert r.status_code == 302 and "cafe-t.example" not in r.headers["location"]
