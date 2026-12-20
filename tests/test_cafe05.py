"""cafe05 (Tad 2026-12-19 «usm go build the expenses log and clock-in»): expenses are Books entries written from the café admin
(drawer cash comes off the day close; profit = sales − expenses), clock-in is staff.clock — both in the café's own screens."""
import io
import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, update

from test_cafe01 import _biz, _cafe, _menu
from test_web import csrf
from valeria_one import db
from valeria_one.services import cafe as CF


def _employee(client):
    t = csrf(client, "/cafe/equipo")
    client.post("/cafe/equipo", data={"csrf": t, "do": "add", "name": "Luz Pérez", "username": "luz", "password": "una-clave-de-luz"})
    with db.tx() as conn:
        email = conn.execute(select(db.users.c.email).where(db.users.c.email.like("luz@%"))).scalar()
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    s = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    st = re.search(r'name="csrf" value="([^"]+)"', s.get("/login").text).group(1)
    s.post("/login", data={"csrf": st, "email": email, "password": "una-clave-de-luz"})
    return s


def _tok(c, url):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).text).group(1)


def _png():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (20, 20), (9, 9, 200)).save(b, "PNG")
    return b.getvalue()


def test_expenses_drawer_cash_comes_off_the_close_and_profit_is_sales_minus_expenses(client):
    _cafe(client)
    tok, m, ids, oat, shot = _menu(client)
    luz = _employee(client)
    t = _tok(luz, "/cafe/gastos")
    r = luz.post("/cafe/gastos", data={"csrf": t, "category": "stock", "amount": "120", "description": "Leche 10 L", "pay": "efectivo",
                                       "drawer": "1"}, files={"receipt": ("r.png", _png(), "image/png")})
    assert r.status_code in (200, 303)
    luz.post("/cafe/gastos", data={"csrf": t, "category": "supplies", "amount": "80", "pay": "tarjeta", "drawer": "1"})   # card: not the drawer
    luz.post("/cafe/gastos", data={"csrf": t, "category": "nope", "amount": "5", "pay": "efectivo"})                    # refused
    with db.tx() as conn:
        rows = conn.execute(select(db.book_entries).order_by(db.book_entries.c.created_at)).mappings().all()
    assert [(r["category"], r["amount_minor"], r["from_drawer"]) for r in rows] == [("stock", 12000, True), ("supplies", 8000, False)]
    assert rows[0]["file_id"] and "Leche 10 L" in rows[0]["description"]
    assert luz.get(f"/cafe/gasto/{rows[0]['id']}/foto").headers["content-type"].startswith("image/")
    page = luz.get("/cafe/gastos").text
    assert "Leche 10 L" in page and "Utilidad" not in page and "/anular" not in page          # the employee: no profit, no void
    # a cash sale of 300, then the close: 500 float + 300 − 120 from the drawer = 680 expected
    ct = csrf(client, "/cafe/caja")
    client.post("/cafe/caja", data={"csrf": ct, "pay": "efectivo", "picks": json.dumps([{"item": ids["Latte"], "size": 1, "qty": 5}])})
    lt = _tok(luz, "/cafe/corte")
    luz.post("/cafe/corte", data={"csrf": lt, "float": "500", "counted": "680"})
    with db.tx() as conn:
        d = conn.execute(select(db.pos_days)).mappings().one()
        dm = CF.day_money(conn, _biz(), CF.today(_biz()))
    assert d["expected_minor"] == 68000 and d["counted_minor"] == 68000 and d["totals"]["drawer_out_minor"] == 12000
    assert dm == {"sales_minor": 30000, "expenses_minor": 20000, "profit_minor": 10000, "drawer_out_minor": 12000}
    o = client.get("/cafe/gastos").text
    assert "Utilidad" in o and "$100" in o.replace(",", "")
    assert "Utilidad" in client.get("/cafe/corte").text
    # only the owner voids, with a reason; the void is kept and no longer counted
    vt = _tok(luz, "/cafe/gastos")
    r = luz.post(f"/cafe/gastos/{rows[1]['id']}/anular", data={"csrf": vt, "why": "error"}, follow_redirects=False)
    assert r.headers["location"] == "/cafe"
    ot = csrf(client, "/cafe/gastos")
    client.post(f"/cafe/gastos/{rows[1]['id']}/anular", data={"csrf": ot, "why": "era de otro negocio"})
    with db.tx() as conn:
        v = conn.execute(select(db.book_entries).where(db.book_entries.c.id == rows[1]["id"])).mappings().one()
        assert v["voided_at"] and v["void_reason"] == "era de otro negocio"
        assert CF.day_money(conn, _biz(), CF.today(_biz()))["expenses_minor"] == 12000


def test_clock_in_out_and_the_owner_sees_and_fixes_hours(client):
    _cafe(client)
    luz = _employee(client)
    assert "Entrar al turno" in luz.get("/cafe/turnos").text
    luz.post("/cafe/turnos/clock", data={"csrf": _tok(luz, "/cafe/turnos")})
    assert "Salir del turno" in luz.get("/cafe/turnos").text
    with db.tx() as conn:
        e = conn.execute(select(db.clock_entries)).mappings().one()
        conn.execute(update(db.clock_entries).values(in_at=e["in_at"] - timedelta(hours=3)))    # 3 hours later…
    luz.post("/cafe/turnos/clock", data={"csrf": _tok(luz, "/cafe/turnos")})
    with db.tx() as conn:
        e = conn.execute(select(db.clock_entries)).mappings().one()
    assert e["out_at"] and 179 <= (e["out_at"] - e["in_at"]).total_seconds() / 60 <= 181
    o = client.get("/cafe/turnos").text
    assert "Luz Pérez" in o and "3:00" in o
    # the owner fixes it (reason required; the old times stay in the history)
    t = csrf(client, "/cafe/turnos")
    client.post("/cafe/turnos/fix", data={"csrf": t, "id": str(e["id"]), "in_at": "", "out_at": "", "note": ""})          # no reason: refused
    with db.tx() as conn:
        assert not conn.execute(select(db.clock_entries.c.history)).scalar()
    out = (e["out_at"] + timedelta(minutes=30)).astimezone(__import__("zoneinfo").ZoneInfo(_biz()["timezone"])).strftime("%Y-%m-%dT%H:%M")
    client.post("/cafe/turnos/fix", data={"csrf": t, "id": str(e["id"]), "out_at": out, "note": "salió más tarde"})
    with db.tx() as conn:
        e2 = conn.execute(select(db.clock_entries)).mappings().one()
    assert e2["history"] and e2["history"][0]["note"] == "salió más tarde" and e2["out_at"] > e["out_at"]
    # forgot to clock out: flagged for the owner
    luz.post("/cafe/turnos/clock", data={"csrf": _tok(luz, "/cafe/turnos")})
    with db.tx() as conn:
        conn.execute(update(db.clock_entries).where(db.clock_entries.c.out_at.is_(None))
                     .values(in_at=datetime.now(timezone.utc) - timedelta(hours=13)))
    assert "Olvidó salir" in client.get("/cafe/turnos").text
    # the employee can't fix or add hours
    r = luz.post("/cafe/turnos/add", data={"csrf": _tok(luz, "/cafe/turnos"), "staff": str(e["staff_id"]), "in_at": "x", "out_at": "y", "note": "z"},
                 follow_redirects=False)
    assert r.headers["location"] == "/cafe"


def test_the_new_tabs_are_in_the_menu(client):
    _cafe(client)
    t = client.get("/cafe").text
    assert 'href="/cafe/gastos"' in t and 'href="/cafe/turnos"' in t


def test_one_migration_head(client):
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    script = ScriptDirectory.from_config(Config("alembic.ini"))
    assert len(script.get_heads()) == 1 and script.get_revision("b4f1e8d3c7a2").down_revision == "f2d8b6c1a9e4"   # kidsalon01 sits on top
