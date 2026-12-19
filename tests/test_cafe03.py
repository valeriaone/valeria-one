"""cafe03 (Tad 2026-12-19 «usm go build the passes and loyalty»): monthly passes sold at the register (phone + photo) and
loyalty stamps by phone — every amount the server's, a pass's perks frozen at sale, stamps a ledger."""
import io
import json
import re
from datetime import timedelta

from sqlalchemy import select, update

from test_cafe01 import _biz, _cafe, _menu
from test_web import csrf
from valeria_one import db
from valeria_one.services import cafe as CF

TEL = "9991234567"


def _setup(client, need=3):
    _cafe(client)
    tok, m, ids, oat, shot = _menu(client)
    t = csrf(client, "/cafe/clientes")
    client.post("/cafe/clientes/plan", data={"csrf": t, "name": "Pase Café", "price": "199", "days": "30", "free": "1", "discount": "0",
                                              "cooldown": "45", "on": "1"})
    client.post("/cafe/clientes/plan", data={"csrf": t, "name": "Pase Plus", "price": "399", "days": "30", "free": "1", "discount": "15",
                                              "cooldown": "45", "on": "1"})
    client.post("/cafe/clientes/loyalty", data={"csrf": t, "on": "1", "need": str(need)})
    with db.tx() as conn:
        pls = CF.plans(CF.menu(conn, _biz()["id"]))
    return t, ids, oat, {p["name"]: p["id"] for p in pls}


def _png():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (30, 30), (10, 200, 90)).save(b, "PNG")
    return b.getvalue()


def _ring(client, picks, **kw):
    t = csrf(client, "/cafe/caja")
    return client.post("/cafe/caja", data={"csrf": t, "pay": kw.pop("pay", "efectivo"), "picks": json.dumps(picks), **kw})


def _last_sale():
    with db.tx() as conn:
        return conn.execute(select(db.pos_sales).order_by(db.pos_sales.c.number.desc())).mappings().first()


def test_plans_and_loyalty_are_set_on_screen_and_shown_on_the_website(client):
    t, ids, oat, P = _setup(client)
    assert set(P) == {"Pase Café", "Pase Plus"}
    j = client.get("/c/de-pinta-t/menu.json").json()
    assert [p["name"] for p in j["passes"]] == ["Pase Café", "Pase Plus"] and j["passes"][1]["discount_pct"] == 15
    assert j["loyalty"] == {"on": True, "need": 3}
    client.post("/cafe/clientes/plan", data={"csrf": t, "id": P["Pase Plus"], "name": "Pase Plus", "price": "399", "days": "30", "free": "1",
                                              "discount": "150", "cooldown": "45"})                    # 150 %: refused
    with db.tx() as conn:
        assert next(p for p in CF.plans(CF.menu(conn, _biz()["id"])) if p["name"] == "Pase Plus")["discount_bp"] == 1500


def test_selling_a_pass_with_photo_and_a_renewal_that_stacks(client):
    t, ids, oat, P = _setup(client)
    t = csrf(client, "/cafe/caja")
    r = client.post("/cafe/pase", data={"csrf": t, "plan": P["Pase Café"], "name": "Ana López", "phone": TEL, "pay": "efectivo", "cash": "200"},
                    files={"photo": ("a.png", _png(), "image/png")})
    assert r.status_code == 200 and r.json()["ok"], r.text
    s = _last_sale()
    assert s["total_minor"] == 19900 and s["change_minor"] == 100 and "Pase Café (30 días)" in json.dumps(s["lines"], ensure_ascii=False)
    with db.tx() as conn:
        p1 = conn.execute(select(db.cafe_passes)).mappings().one()
    today = CF.today(_biz())
    assert p1["starts_on"] == today and p1["ends_on"] == today + timedelta(days=29) and p1["photo"][:2] == b"\xff\xd8" and p1["free"]
    client.post("/cafe/pase", data={"csrf": t, "plan": P["Pase Café"], "name": "Ana López", "phone": TEL, "pay": "tarjeta"})   # renew early
    with db.tx() as conn:
        rows = conn.execute(select(db.cafe_passes).order_by(db.cafe_passes.c.starts_on)).mappings().all()
    assert len(rows) == 2 and rows[1]["starts_on"] == p1["ends_on"] + timedelta(days=1) and rows[1]["photo"] == p1["photo"]
    assert client.get(f"/cafe/pase/{p1['id']}/foto").headers["content-type"] == "image/jpeg"
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    anon = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    assert anon.get(f"/cafe/pase/{p1['id']}/foto", follow_redirects=False).status_code in (302, 303)   # staff only
    assert client.post("/cafe/pase", data={"csrf": t, "plan": "nope", "name": "X", "phone": TEL, "pay": "efectivo"}).status_code == 400


def test_the_pass_americano_smallest_size_once_per_cooldown_and_plus_percent(client):
    t, ids, oat, P = _setup(client)
    t = csrf(client, "/cafe/caja")
    client.post("/cafe/pase", data={"csrf": t, "plan": P["Pase Café"], "name": "Ana", "phone": TEL, "pay": "efectivo"})
    r = _ring(client, [{"item": ids["Americano"], "size": 1}], phone=TEL, use_pass="1")        # grande 45: pass covers chico 35
    assert r.status_code == 200, r.text
    assert _last_sale()["total_minor"] == 1000 and r.json()["cafe"]["pass_free"] == 3500
    r = _ring(client, [{"item": ids["Americano"], "size": 0}], phone=TEL, use_pass="1")        # again right away: waits 45 min
    assert _last_sale()["total_minor"] == 3500 and r.json()["cafe"]["pass_free"] == 0
    with db.tx() as conn:
        conn.execute(update(db.cafe_pass_uses).values(used_at=db.cafe_pass_uses.c.used_at - timedelta(minutes=46)))
        c = CF.customer(conn, _biz(), TEL)
    assert c["pass"]["wait_min"] == 0 and c["pass"]["free"]
    _ring(client, [{"item": ids["Americano"], "size": 0}], phone=TEL, use_pass="1")
    assert _last_sale()["total_minor"] == 0
    # Plus: 15 % off what is still paid
    client.post("/cafe/pase", data={"csrf": t, "plan": P["Pase Plus"], "name": "Beto", "phone": "9997654321", "pay": "efectivo"})
    _ring(client, [{"item": ids["Latte"], "size": 1, "temp": "hot"}, {"item": ids["Galleta chocochip"]}], phone="9997654321", use_pass="1")
    assert _last_sale()["total_minor"] == (6000 + 3000) - 1350                                  # 15 % of 90
    assert _ring(client, [{"item": ids["Latte"]}], phone="9990000000", use_pass="1").status_code == 400   # no pass


def test_stamps_one_per_paid_drink_and_the_dearest_drink_free(client):
    t, ids, oat, P = _setup(client, need=3)
    _ring(client, [{"item": ids["Latte"], "size": 1, "qty": 2}, {"item": ids["Galleta chocochip"]}, {"item": ids["Americano"]}], phone=TEL)
    with db.tx() as conn:
        assert CF.stamps(conn, _biz()["id"], CF.norm_phone(_biz(), TEL)) == 2   # 2 lattes; the cookie and its free Americano don't count
    assert _ring(client, [{"item": ids["Latte"]}], phone=TEL, redeem="1").status_code == 400      # 2 < 3
    _ring(client, [{"item": ids["Americano"]}], phone=TEL)
    r = _ring(client, [{"item": ids["Americano"], "size": 0}, {"item": ids["Latte"], "size": 1, "extras": [oat], "temp": "cold"}], phone=TEL, redeem="1")
    assert r.status_code == 200, r.text
    assert _last_sale()["total_minor"] == 3500 and r.json()["cafe"]["loyal_free"] == 7000      # the dearest drink (latte+oat) free
    with db.tx() as conn:
        assert CF.stamps(conn, _biz()["id"], CF.norm_phone(_biz(), TEL)) == 1   # 3 − 3 + 1 (the Americano paid)
    j = client.get(f"/c/de-pinta-t/sellos?tel={TEL}").json()
    assert j == {"on": True, "stamps": 1, "need": 3}
    assert client.get("/c/de-pinta-t/sellos?tel=12").status_code == 400


def test_a_web_order_charged_earns_its_stamps(client):
    t, ids, oat, P = _setup(client)
    tok = csrf(client, "/cafe/menu")
    client.post("/cafe/menu/orders", data={"csrf": tok, "pickup": "1"})
    o = client.post("/c/de-pinta-t/pedido", json={"name": "Ana", "phone": TEL, "mode": "llevar", "pay": "tarjeta",
                                                   "lines": [{"item": ids["Latte"], "qty": 2}, {"item": ids["Galleta chocochip"]}]})
    assert o.status_code == 200, o.text
    with db.tx() as conn:
        oid = conn.execute(select(db.cafe_orders.c.id)).scalar()
    CF.charge(_biz(), "t", oid)
    with db.tx() as conn:
        assert CF.stamps(conn, _biz()["id"], CF.norm_phone(_biz(), TEL)) == 2


def test_the_employee_sees_customers_but_not_the_settings(client):
    t, ids, oat, P = _setup(client)
    t2 = csrf(client, "/cafe/equipo")
    client.post("/cafe/equipo", data={"csrf": t2, "do": "add", "name": "Luz", "username": "luz", "password": "una-clave-de-luz"})
    with db.tx() as conn:
        email = conn.execute(select(db.users.c.email).where(db.users.c.email.like("luz@%"))).scalar()
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    s = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    st = re.search(r'name="csrf" value="([^"]+)"', s.get("/login").text).group(1)
    s.post("/login", data={"csrf": st, "email": email, "password": "una-clave-de-luz"})
    page = s.get("/cafe/clientes").text
    assert "Vencen pronto" in page and "/cafe/clientes/plan" not in page
    st = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    r = s.post("/cafe/clientes/loyalty", data={"csrf": st, "on": "", "need": "5"}, follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"] == "/cafe"
    with db.tx() as conn:
        assert CF.loyalty(CF.menu(conn, _biz()["id"])) == {"on": True, "need": 3}
    assert "Vender pase" in s.get("/cafe/caja").text                    # she sells passes at the register


def test_one_migration_head(client):
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    assert len(script.get_heads()) == 1 and script.get_revision("f2d8b6c1a9e4").down_revision == "e1c4a7b9d2f6"   # cafe05 on top
