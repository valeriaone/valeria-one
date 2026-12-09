"""salon70 (Tad 2026-12-09 «build it all — she has a team and sells products»): the salon's own admin, phase 1 — Hoy, Agenda, Caja."""
import json
import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, update

from _va import ALL_WEEK
from test_web import csrf, signup
from valeria_one import db
from valeria_one.services import booking as BK
from valeria_one.services import inventory as INV
from valeria_one.services import salon as SA
from valeria_one.services import staff as SF


def _salon(client, on=True):
    signup(client)
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
        conn.execute(update(db.businesses).values(name="Valé Belleza", features={"salon_admin": on}))
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
        biz = BK.save_settings(conn, biz, "t", enabled=True, slug="vale-t", hours=ALL_WEEK, notice_minutes=0, days_ahead=30)
        nails = BK.add_service(conn, biz, "t", name="Uñas · Manicure en gel", minutes=60, price_minor=35000)
        hair = BK.add_service(conn, biz, "t", name="Cabello · Corte de dama", minutes=60, price_minor=40000)
        ana = SF.add_member(conn, biz, "t", {"name": "Ana López"})
        SF.set_booking(conn, biz, "t", ana["id"], bookable=True)
        luz = SF.add_member(conn, biz, "t", {"name": "Luz Pérez"})
        SF.set_booking(conn, biz, "t", luz["id"], bookable=True)
        oil = INV.add(conn, biz, "t", {"name": "Aceite de cutícula", "price_minor": 12000, "stock": 5})
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
    return biz, nails, hair, ana, luz, oil


def _at(biz, days, hour, minute=0):
    tz = ZoneInfo(biz["timezone"])
    return datetime.combine(datetime.now(timezone.utc).astimezone(tz).date() + timedelta(days=days), time(hour, minute), tz)


def test_off_unless_switched_on(client):
    _salon(client, on=False)
    assert client.get("/salon").status_code == 404


def test_agenda_books_by_hand_and_refuses_a_taken_time_for_that_person(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    d = _at(biz, 1, 10).date().isoformat()
    tok = csrf(client, f"/salon/agenda?d={d}")
    r = client.get(f"/salon/agenda?d={d}")
    assert r.status_code == 200 and "Ana López" in r.text and "Luz Pérez" in r.text and "Valeria One" not in r.text
    client.post("/salon/agenda", data={"csrf": tok, "day": d, "hm": "10:00", "staff": str(ana["id"]), "service": str(nails["id"]),
                                       "name": "Mariana Ruiz", "phone": "9991234567"})
    client.post("/salon/agenda", data={"csrf": tok, "day": d, "hm": "10:30", "staff": str(ana["id"]), "service": str(hair["id"]),
                                       "name": "Otra", "phone": ""})                               # Ana is busy until 11
    client.post("/salon/agenda", data={"csrf": tok, "day": d, "hm": "10:30", "staff": str(luz["id"]), "service": str(hair["id"]),
                                       "name": "Sofía", "phone": ""})                              # Luz is free
    with db.tx() as conn:
        aps = conn.execute(select(db.appointments).order_by(db.appointments.c.starts_at)).mappings().all()
    assert [(a["title"], a["staff_id"]) for a in aps] == [("Uñas · Manicure en gel", ana["id"]), ("Cabello · Corte de dama", luz["id"])]
    page = client.get(f"/salon/agenda?d={d}").text
    assert "Mariana Ruiz" in page and "Sofía" in page and "c-Uñas" in page
    # drag Mariana to 12:00 with Luz
    r = client.post("/salon/agenda/mover", data={"csrf": tok, "id": str(aps[0]["id"]), "day": d, "hm": "12:00", "staff": str(luz["id"])})
    assert r.json() == {"ok": True}
    with db.tx() as conn:
        a = conn.execute(select(db.appointments).where(db.appointments.c.id == aps[0]["id"])).mappings().one()
    assert a["staff_id"] == luz["id"] and a["starts_at"].astimezone(ZoneInfo(biz["timezone"])).time() == time(12)
    r = client.post("/salon/agenda/mover", data={"csrf": tok, "id": str(aps[0]["id"]), "day": d, "hm": "10:30", "staff": str(luz["id"])})
    assert r.status_code == 400 and "ocupado" in r.json()["error"]                              # onto Sofía: refused
    assert client.get(f"/salon/agenda?d={d}&v=week&s={luz['id']}").status_code == 200


def test_hoy_and_the_checkout_with_stylists_products_and_tips(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with db.tx() as conn:
        ap = SA.book(conn, biz, "t", service_id=nails["id"], start=_at(biz, 0, 23, 0) - timedelta(hours=1), staff_id=ana["id"],
                     name="Mariana Ruiz", phone="9991234567")
        SA.set_pay(conn, biz, ana["id"], 4000, 1000)                           # 40 % on services, 10 % on products
        SA.set_pay(conn, biz, luz["id"], 3500, 1500)
    t = client.get("/salon").text
    assert "Mariana Ruiz" in t and "Manicure en gel" in t and "Ana López" in t and "Por llegar" in t
    tok = csrf(client, "/salon")
    client.post(f"/salon/cita/{ap['id']}", data={"csrf": tok, "do": "arrived"})
    assert "Llegó" in client.get("/salon").text
    page = client.get(f"/salon/caja?cita={ap['id']}")
    assert page.status_code == 200 and "Aceite de cutícula" in page.text
    tok = csrf(client, f"/salon/caja?cita={ap['id']}")
    payload = {"lines": [{"kind": "service", "name": "Uñas · Manicure en gel", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 35000},
                         {"kind": "product", "item_id": str(oil["id"]), "staff_id": str(luz["id"]), "qty": 1}],
               "tips": [{"staff_id": str(ana["id"]), "minor": 5000}], "discount": 0}
    r = client.post("/salon/caja", data={"csrf": tok, "cita": str(ap["id"]), "method": "cash", "payload": json.dumps(payload)},
                    follow_redirects=False)
    assert r.status_code == 303 and "/salon/caja?venta=" in r.headers["location"]
    with db.tx() as conn:
        sale = conn.execute(select(db.pos_sales)).mappings().one()
        co = conn.execute(select(db.salon_checkouts)).mappings().one()
        assert sale["total_minor"] == 35000 + 12000 + 5000
        assert INV.item(conn, biz["id"], oil["id"])["stock"] == 4                # the product left the shelf
        assert conn.execute(select(db.appointments.c.status)).scalar() == "done"
        close = SA.day_close(conn, biz, sale["day"])
    assert co["tips"] == [{"staff_id": str(ana["id"]), "minor": 5000}]
    who = {p["name"]: p for p in close["people"]}
    assert who["Ana López"]["services_minor"] == 35000 and who["Ana López"]["tips_minor"] == 5000
    assert who["Ana López"]["commission_minor"] == 14000                            # 40 % of 350
    assert who["Luz Pérez"]["products_minor"] == 12000 and who["Luz Pérez"]["commission_minor"] == 1800
    assert close["tips_minor"] == 5000 and close["register"]["net_minor"] == 52000
    # charging the same visit twice is refused
    r = client.post("/salon/caja", data={"csrf": tok, "cita": str(ap["id"]), "method": "cash", "payload": json.dumps(payload)},
                    follow_redirects=False)
    with db.tx() as conn:
        assert conn.execute(select(db.pos_sales.c.id)).all().__len__() == 1
    t = client.get("/salon/caja/corte").text
    assert "Ana López" in t and "Comisión" in t
    tok = csrf(client, "/salon/caja/corte")
    client.post("/salon/caja/corte", data={"csrf": tok, "float": "500", "counted": "1020"})
    with db.tx() as conn:
        c = conn.execute(select(db.pos_days)).mappings().one()
    assert c["expected_minor"] == 50000 + 52000 and c["counted_minor"] == 102000


def test_a_salon_at_its_own_address_signs_in_to_its_own_admin():
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    from valeria_one.services import site as SI
    from valeria_one.web import studio as WS
    c = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    biz, *_ = _salon(c)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(studio_host="salon.example.test"))
        SI.save(conn, dict(conn.execute(select(db.businesses)).mappings().one()), "t", enabled=True, brand="1")
    WS._hosts["at"] = 0
    own = TestClient(app, raise_server_exceptions=False, base_url="https://salon.example.test")
    t = own.get("/login").text
    tok = re.search(r'name="csrf" value="([^"]+)"', t).group(1)
    r = own.post("/login", data={"csrf": tok, "email": "lupita@example.com", "password": "una-clave-larga"}, follow_redirects=False)
    assert r.headers["location"] == "/salon"
    t = own.get("/salon").text
    assert "Valé Belleza" in t and "Valeria One" not in t and "Italiana" in t
