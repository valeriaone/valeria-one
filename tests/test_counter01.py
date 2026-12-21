"""counter01 (Tad 2026-12-21 «usm go build the counter screen»): a shared iPad at the salon's counter — the owner makes the
device the counter; each stylist taps her name + PIN; she sees only Turnos (clock in/out with a photo), Caja and Mi día,
plus what the owner switches on for her; 5 wrong PINs lock her name 15 minutes and the owner is told."""
import io
import re
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from test_payroll01 import _on
from test_web import csrf
from valeria_one import db
from valeria_one.api import app
from valeria_one.services import salonmostrador as MO
from valeria_one.web import studio as WS

HOST = "kk.counter.example.test"


def _png():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 90, 20)).save(b, "PNG")
    return b.getvalue()


def _counter_on(client, pins=True):
    biz, nails, hair, ana, luz, oil = _on(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(studio_host=HOST, features={"salon_admin": True, "salon_payroll": True, "salon_counter": True}))
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
        if pins:
            MO.set_pin(conn, biz, "t", ana["id"], "1234")
            MO.set_pin(conn, biz, "t", luz["id"], "5678")
        token = MO.new_device(conn, biz, "t", "iPad")
    WS._hosts["at"] = 0
    ipad = TestClient(app, raise_server_exceptions=False, base_url=f"https://{HOST}")
    ipad.cookies.set(MO.COOKIE, token)
    return biz, ana, luz, ipad


def _tok(c, url):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).text).group(1)


def _enter(ipad, staff, pin):
    t = _tok(ipad, f"/mostrador?p={staff['id']}")
    return ipad.post("/mostrador/entrar", data={"csrf": t, "staff": str(staff["id"]), "pin": pin}, follow_redirects=False)


def test_off_without_the_switch(client):
    _on(client)
    assert client.get("/mostrador").status_code == 404
    assert "Mi día" not in client.get("/salon/turnos").text


def test_stylist_enters_with_her_pin_sees_only_her_screens_and_clocks_with_a_photo(client):
    biz, ana, luz, ipad = _counter_on(client)
    page = ipad.get("/mostrador").text
    assert "¿Quién eres?" in page and "Ana López" in page and "Luz Pérez" in page
    r = _enter(ipad, ana, "9999")
    assert r.headers["location"].startswith("/mostrador?p=")
    r = _enter(ipad, ana, "1234")
    assert r.status_code == 303 and r.headers["location"] == "/salon/turnos"
    t = ipad.get("/salon/turnos").text
    assert "Ana López" in t and 'capture="user"' in t and "Listo" in t
    for href in ("/salon/caja", "/salon/turnos", "/salon/mi-dia"):
        assert f'href="{href}"' in t, href
    for href in ("/salon/agenda", "/salon/clientas", "/salon/nomina", "/salon/equipo", "/salon/ganancias"):
        assert f'href="{href}"' not in t, href
    for page_ in ("/salon/agenda", "/salon/clientas", "/salon/nomina", "/salon/ganancias", "/salon", "/salon/caja/corte"):
        r = ipad.get(page_, follow_redirects=False)
        assert r.status_code in (302, 303) and r.headers["location"] in ("/salon/turnos", "/salon"), page_
    assert ipad.get("/salon/caja").status_code == 200 and ipad.get("/salon/mi-dia").status_code == 200
    # clocking needs the photo
    ct = _tok(ipad, "/salon/turnos")
    ipad.post("/salon/turnos/clock", data={"csrf": ct})
    with db.tx() as conn:
        assert not conn.execute(select(db.clock_entries)).first()
    ipad.post("/salon/turnos/clock", data={"csrf": ct}, files={"photo": ("me.png", _png(), "image/png")})
    with db.tx() as conn:
        e = conn.execute(select(db.clock_entries)).mappings().one()
        ph = conn.execute(select(db.salon_clock_photos)).mappings().one()
    assert e["staff_id"] == ana["id"] and ph["entry_id"] == e["id"] and ph["kind"] == "in" and ph["data"][:2] == b"\xff\xd8"
    assert "En turno desde" in ipad.get("/salon/turnos").text
    assert ipad.get(f"/salon/turnos/foto/{ph['id']}", follow_redirects=False).status_code in (302, 303)   # not hers to see
    # «Listo»: back to the names, the device is still the counter
    ipad.get("/mostrador/salir")
    assert "¿Quién eres?" in ipad.get("/mostrador").text
    assert ipad.get("/salon/turnos", follow_redirects=False).status_code in (302, 303)
    # the owner sees the photo beside the shift
    o = client.get("/salon/turnos").text
    assert f"/salon/turnos/foto/{ph['id']}" in o
    assert client.get(f"/salon/turnos/foto/{ph['id']}").headers["content-type"] == "image/jpeg"


def test_five_wrong_pins_lock_her_name_and_tell_the_owner(client):
    biz, ana, luz, ipad = _counter_on(client)
    for _ in range(5):
        _enter(ipad, ana, "0000")
    r = _enter(ipad, ana, "1234")
    assert r.headers["location"] == "/mostrador"                # still locked
    with db.tx() as conn:
        n = conn.execute(select(func.count()).select_from(db.assistant_actions).where(db.assistant_actions.c.kind == "notice")).scalar()
        lock = conn.execute(select(db.salon_counter_staff.c.locked_until).where(db.salon_counter_staff.c.staff_id == ana["id"])).scalar()
    assert n == 1 and lock and lock > datetime.now(timezone.utc)
    assert _enter(ipad, luz, "5678").headers["location"] == "/salon/turnos"   # the others are not locked


def test_pin_works_only_on_a_counter_device(client):
    biz, ana, luz, ipad = _counter_on(client)
    other = TestClient(app, raise_server_exceptions=False, base_url=f"https://{HOST}")
    page = other.get("/mostrador").text
    assert "todavía no es el mostrador" in page and "Ana López" not in page
    t = _tok(other, "/login")
    assert other.post("/mostrador/entrar", data={"csrf": t, "staff": str(ana["id"]), "pin": "1234"}).status_code == 404


def test_owner_turns_a_device_into_the_counter(client):
    biz, ana, luz, ipad = _counter_on(client, pins=False)
    own = TestClient(app, raise_server_exceptions=False, base_url=f"https://{HOST}")      # the owner, on the iPad, at her own address
    lt = _tok(own, "/login")
    own.post("/login", data={"csrf": lt, "email": "lupita@example.com", "password": "una-clave-larga"})
    page = own.get("/mostrador").text
    assert "Usar este equipo como mostrador" in page
    t = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    r = own.post("/mostrador/equipo", data={"csrf": t, "name": "iPad 2"}, follow_redirects=False)
    assert r.status_code == 303 and MO.COOKIE in r.headers.get("set-cookie", "")
    with db.tx() as conn:
        assert len(MO.devices(conn, biz["id"])) == 2
    assert "Todavía nadie tiene PIN" in own.get("/mostrador").text
    assert own.get("/salon/nomina", follow_redirects=False).status_code in (302, 303)   # the owner stepped out of it


def test_owner_sets_pin_and_access_in_equipo_then_she_may_open_agenda_and_discount_up_to_her_cap(client):
    biz, ana, luz, ipad = _counter_on(client, pins=False)
    tok = csrf(client, "/salon/equipo")
    assert "Mostrador y accesos" in client.get("/salon/equipo").text
    client.post("/salon/equipo", data={"csrf": tok, "do": "pin", "id": str(ana["id"]), "pin": "12"})          # too short
    client.post("/salon/equipo", data={"csrf": tok, "do": "pin", "id": str(ana["id"]), "pin": "2468"})
    client.post("/salon/equipo", data={"csrf": tok, "do": "access", "id": str(ana["id"]), "perm": ["agenda", "descuentos", "nomina"], "disc": "10"})
    with db.tx() as conn:
        acc = MO.perms_of(conn, biz["id"], ana["id"])
        uid = conn.execute(select(db.staff_members.c.user_id).where(db.staff_members.c.id == ana["id"])).scalar()
    assert acc == {"perms": {"agenda", "descuentos"}, "discount_bp": 1000, "has_pin": True} and uid   # «nomina» is never a permission
    assert _enter(ipad, ana, "2468").headers["location"] == "/salon/turnos"
    t = ipad.get("/salon/turnos").text
    assert 'href="/salon/agenda"' in t and ipad.get("/salon/agenda").status_code == 200
    import json
    ct = _tok(ipad, "/salon/caja")
    line = [{"kind": "service", "name": "Cabello · Corte de dama", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}]
    ipad.post("/salon/caja", data={"csrf": ct, "method": "cash", "payload": json.dumps({"lines": line, "tips": [], "discount": 6000})})
    with db.tx() as conn:
        assert not conn.execute(select(db.pos_sales)).first()                 # 15 % > her 10 %
    ipad.post("/salon/caja", data={"csrf": ct, "method": "cash", "payload": json.dumps({"lines": line, "tips": [], "discount": 4000})})
    with db.tx() as conn:
        assert conn.execute(select(db.pos_sales.c.total_minor)).scalar() == 36000
    md = ipad.get("/salon/mi-dia").text
    assert "Mi día" in md and "Cabello · Corte de dama" in md


def test_old_clock_photos_are_erased(client):
    biz, ana, luz, ipad = _counter_on(client)
    with db.tx() as conn:
        e = conn.execute(db.clock_entries.insert().values(business_id=biz["id"], staff_id=ana["id"], in_at=datetime.now(timezone.utc) - timedelta(days=70),
                                                          source="self").returning(db.clock_entries.c.id)).scalar()
        MO.save_photo(conn, biz, e, "in", _png())
        conn.execute(update(db.salon_clock_photos).values(created_at=datetime.now(timezone.utc) - timedelta(days=61)))
    assert MO.round_()["photos_erased"] == 1


def test_english_counter_words(client):
    biz, ana, luz, ipad = _counter_on(client)
    tok = csrf(client, "/salon")
    client.post("/lang/en", data={"csrf": tok})
    t = client.get("/salon/equipo").text
    assert "Counter and access" in t and "Mostrador y accesos" not in t and "Can also open" in t
    t2 = _tok(ipad, "/mostrador")
    ipad.post("/lang/en", data={"csrf": t2})
    p = ipad.get("/mostrador").text
    assert "Who are you?" in p and "¿Quién eres?" not in p


def test_owner_turns_the_device_on_with_her_username_and_password_right_on_the_counter_page(client):
    biz, ana, luz, ipad = _counter_on(client)
    with db.tx() as conn:
        MO.set_pin(conn, biz, "t", ana["id"], "1234")
    dev = TestClient(app, raise_server_exceptions=False, base_url=f"https://{HOST}")     # her phone, not signed in
    page = dev.get("/mostrador").text
    assert "Tu usuario de dueña (valeria)" in page and "Paso 1" in page and "Usar este equipo como mostrador" in page
    t = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    dev.post("/mostrador/equipo", data={"csrf": t, "username": "lupita@example.com", "password": "mal"})     # wrong password
    with db.tx() as conn:
        assert len(MO.devices(conn, biz["id"])) == 1
    t = _tok(dev, "/mostrador")
    r = dev.post("/mostrador/equipo", data={"csrf": t, "username": "lupita@example.com", "password": "una-clave-larga"}, follow_redirects=False)
    assert r.status_code == 303 and MO.COOKIE in r.headers.get("set-cookie", "")
    p2 = dev.get("/mostrador").text
    assert "¿Quién eres?" in p2 and "Ana López" in p2
    assert _enter(dev, ana, "1234").headers["location"] == "/salon/turnos"
    # a stylist's own username + password never turns a device on
    st = TestClient(app, raise_server_exceptions=False, base_url=f"https://{HOST}")
    t = _tok(st, "/mostrador")
    with db.tx() as conn:
        email = conn.execute(select(db.users.c.email).where(db.users.c.id == conn.execute(select(db.staff_members.c.user_id).where(
            db.staff_members.c.id == ana["id"])).scalar())).scalar()
    st.post("/mostrador/equipo", data={"csrf": t, "username": email, "password": "x"})
    with db.tx() as conn:
        assert len(MO.devices(conn, biz["id"])) == 2
