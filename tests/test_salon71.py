"""salon71 (Tad 2026-12-09 «build it all»): phase 2 — Clientas (the whole record), photos, consents signed on her phone."""
import io
import re

from PIL import Image
from sqlalchemy import select, update

from test_salon70 import _at, _salon
from test_web import csrf
from valeria_one import db
from valeria_one.services import salon as SA
from valeria_one.services import salonclients as CL


def _jpg():
    b = io.BytesIO()
    Image.new("RGB", (40, 30), (200, 150, 140)).save(b, "PNG")
    return b.getvalue()


def test_the_client_record_photos_and_a_consent_signed_on_her_phone(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with db.tx() as conn:
        ap = SA.book(conn, biz, "t", service_id=nails["id"], start=_at(biz, 2, 11), staff_id=ana["id"], name="Mariana Ruiz",
                     phone="9991234567")
        cid = ap["contact_id"]
    t = client.get("/salon/clientas?q=mari").text
    assert "Mariana Ruiz" in t and "Valeria One" not in t
    assert "Mariana Ruiz" in client.get("/salon/clientas?q=1234567").text          # by phone
    assert "Mariana Ruiz" not in client.get("/salon/clientas?q=zzz").text
    page = client.get(f"/salon/clienta/{cid}")
    assert page.status_code == 200 and "Próximas citas" in page.text and "Manicure en gel" in page.text
    tok = csrf(client, f"/salon/clienta/{cid}")
    client.post(f"/salon/clienta/{cid}", data={"csrf": tok, "name": "Mariana Ruiz Díaz", "phone": "999 123 4567",
                                              "birthday": "1990-05-04", "notes": "Prefiere uñas cortas"})
    with db.tx() as conn:
        c = conn.execute(select(db.contacts).where(db.contacts.c.id == cid)).mappings().one()
    assert c["name"] == "Mariana Ruiz Díaz" and c["custom"]["salon_birthday"] == "1990-05-04" and c["notes"] == "Prefiere uñas cortas"
    # a photo: re-encoded, served only to her salon
    r = client.post(f"/salon/clienta/{cid}/foto", data={"csrf": tok, "label": "antes"},
                    files={"photo": ("a.png", _jpg(), "image/png")}, follow_redirects=False)
    assert r.status_code == 303
    with db.tx() as conn:
        p = conn.execute(select(db.salon_photos)).mappings().one()
    assert p["label"] == "antes" and p["mime"] == "image/jpeg" and p["data"][:2] == b"\xff\xd8"
    img = client.get(f"/salon/foto/{p['id']}")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    client.post(f"/salon/clienta/{cid}/foto", data={"csrf": tok}, files={"photo": ("x.png", b"<svg onload=1>", "image/png")})
    with db.tx() as conn:
        assert len(conn.execute(select(db.salon_photos.c.id)).all()) == 1                # not a picture: refused
    # a consent: link → she signs on her phone (no sign-in) → kept with the text she saw
    client.post(f"/salon/clienta/{cid}", data={"csrf": tok, "do": "consent", "kind": "pestanas"})
    with db.tx() as conn:
        cs = conn.execute(select(db.salon_consents)).mappings().one()
    assert "pestañas" in cs["title"].lower() and not cs["signed_at"]
    assert f"/salon/firma/{cs['token']}" in client.get(f"/salon/clienta/{cid}").text
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    phone = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    t = phone.get(f"/salon/firma/{cs['token']}").text
    assert "adhesivo" in t and "Valé Belleza" in t and "Valeria One" not in t
    ptok = re.search(r'name="csrf" value="([^"]+)"', t).group(1)
    phone.post(f"/salon/firma/{cs['token']}", data={"csrf": ptok, "name": "Ma", "agree": "1"})       # too short: not signed
    with db.tx() as conn:
        assert not conn.execute(select(db.salon_consents.c.signed_at)).scalar()
    phone.post(f"/salon/firma/{cs['token']}", data={"csrf": ptok, "name": "Mariana Ruiz Díaz", "agree": "1"})
    with db.tx() as conn:
        cs2 = conn.execute(select(db.salon_consents)).mappings().one()
    assert cs2["signed_name"] == "Mariana Ruiz Díaz" and cs2["signed_at"] and cs2["body"] == cs["body"]
    assert "Gracias" in phone.get(f"/salon/firma/{cs['token']}").text
    phone.post(f"/salon/firma/{cs['token']}", data={"csrf": ptok, "name": "Otra Persona", "agree": "1"})
    with db.tx() as conn:
        assert conn.execute(select(db.salon_consents.c.signed_name)).scalar() == "Mariana Ruiz Díaz"   # signed once
    assert phone.get("/salon/firma/nope").status_code == 404
    assert "Mariana Ruiz Díaz" in client.get(f"/salon/consentimiento/{cs['id']}").text
    # the record after a paid visit counts it
    with db.tx() as conn:
        conn.execute(update(db.appointments).values(starts_at=_at(biz, 0, 9), ends_at=_at(biz, 0, 10)))
    SA.charge(biz, "t", lines=[{"kind": "service", "name": "Uñas · Manicure en gel", "staff_id": str(ana["id"]), "qty": 1,
                                "unit_minor": 35000}], tips=[], method="card", appt_id=ap["id"])
    with db.tx() as conn:
        st = CL.stats(conn, biz["id"], cid)
    assert st["visits"] == 1 and st["spent_minor"] == 35000


def test_another_salon_sees_nothing(client):
    biz, nails, *_ = _salon(client)
    with db.tx() as conn:
        ap = SA.book(conn, biz, "t", service_id=nails["id"], start=_at(biz, 2, 11), staff_id=None, name="Mariana Ruiz", phone="")
        CL.add_photo(conn, biz, ap["contact_id"], _jpg(), "image/png", "antes")
        pid = conn.execute(select(db.salon_photos.c.id)).scalar()
    from fastapi.testclient import TestClient
    from test_web import signup
    from valeria_one.api import app
    other = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    signup(other, email="otra@example.com")
    with db.tx() as conn:
        conn.execute(update(db.businesses).where(db.businesses.c.id != biz["id"]).values(features={"salon_admin": True}))
    assert other.get(f"/salon/clienta/{ap['contact_id']}").status_code == 404
    assert other.get(f"/salon/foto/{pid}").status_code == 404
    assert "Mariana" not in other.get("/salon/clientas").text


def test_team_pay_services_and_products(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    tok = csrf(client, "/salon/equipo")
    client.post("/salon/equipo", data={"csrf": tok, "do": "add", "name": "Rosa Méndez", "phone": "", "color": "#c9a78f", "sv": "45", "pr": "12.5"})
    client.post("/salon/equipo", data={"csrf": tok, "do": "pay", "id": str(ana["id"]), "sv": "40", "pr": "10"})
    client.post("/salon/equipo", data={"csrf": tok, "do": "pay", "id": str(ana["id"]), "sv": "140", "pr": "0"})     # refused
    with db.tx() as conn:
        team = {p["name"]: p for p in SA.team(conn, biz["id"])}
    assert team["Rosa Méndez"]["service_bp"] == 4500 and team["Rosa Méndez"]["product_bp"] == 1250
    assert team["Ana López"]["service_bp"] == 4000
    with db.tx() as conn:
        ap = SA.book(conn, biz, "t", service_id=nails["id"], start=_at(biz, 0, 9), staff_id=ana["id"], name="Mariana", phone="")
    SA.charge(biz, "t", lines=[{"kind": "service", "name": "Uñas · Manicure en gel", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 35000}],
              tips=[{"staff_id": str(ana["id"]), "minor": 3000}], method="cash", appt_id=ap["id"])
    t = client.get("/salon/equipo").text
    assert "Ana López" in t and "Rosa Méndez" in t and "$170.00" in t and "Valeria One" not in t        # 140 commission + 30 tip
    client.post("/salon/equipo", data={"csrf": tok, "do": "remove", "id": str(team["Rosa Méndez"]["id"])})
    assert "Rosa Méndez" not in client.get("/salon/equipo").text
    # services: grouped by category, edit price/minutes/who, add one, switch one off
    t = client.get("/salon/servicios").text
    assert "Uñas" in t and "Manicure en gel" in t and "$350.00" in t
    tok = csrf(client, "/salon/servicios")
    client.post("/salon/servicios", data={"csrf": tok, "id": str(nails["id"]), "category": "Uñas", "name": "Manicure en gel",
                                          "minutes": "75", "price": "380", "active": "1", "staff": [str(ana["id"])]})
    client.post("/salon/servicios", data={"csrf": tok, "category": "Pestañas", "name": "Lifting", "minutes": "60", "price": ""})
    client.post("/salon/servicios", data={"csrf": tok, "id": str(hair["id"]), "category": "Cabello", "name": "Corte de dama",
                                          "minutes": "60", "price": "400", "active": "0"})
    from valeria_one.services import booking as BK
    with db.tx() as conn:
        s = {x["name"]: x for x in BK.services(conn, biz["id"])}
        assert BK.service_staff(conn, biz["id"], nails["id"]) == [ana["id"]]
    assert s["Uñas · Manicure en gel"]["minutes"] == 75 and s["Uñas · Manicure en gel"]["price_minor"] == 38000
    assert s["Pestañas · Lifting"]["price_minor"] is None and not s["Cabello · Corte de dama"]["active"]
    # products: add, sell-ready, receive stock, running-low warning
    tok = csrf(client, "/salon/productos")
    client.post("/salon/productos", data={"csrf": tok, "do": "add", "name": "Shampoo sin sal", "price": "290", "cost": "150",
                                          "stock": "3", "low_at": "2"})
    from valeria_one.services import inventory as INV
    with db.tx() as conn:
        sh = [i for i in INV.items(conn, biz["id"]) if i["name"] == "Shampoo sin sal"][0]
    assert sh["price_minor"] == 29000 and sh["stock"] == 3
    client.post("/salon/productos", data={"csrf": tok, "do": "stock", "id": str(sh["id"]), "reason": "count", "qty": "1"})
    t = client.get("/salon/productos").text
    assert "Por acabarse" in t and "Shampoo sin sal" in t
    client.post("/salon/productos", data={"csrf": tok, "do": "stock", "id": str(sh["id"]), "reason": "received", "qty": "6"})
    with db.tx() as conn:
        assert INV.item(conn, biz["id"], sh["id"])["stock"] == 7


def test_packages_gift_cards_at_caja_and_the_report(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with db.tx() as conn:
        SA.set_pay(conn, biz, ana["id"], 4000, 0)
    tok = csrf(client, "/salon/paquetes")
    client.post("/salon/paquetes", data={"csrf": tok, "do": "package", "name": "Mariana Ruiz", "phone": "9991234567",
                                         "package": "Manicure × 3", "sessions": "3", "price": "900", "method": "card"})
    client.post("/salon/paquetes", data={"csrf": tok, "do": "gift", "amount": "500", "recipient": "Sofía", "name": "Paola",
                                         "phone": "", "method": "cash"})
    t = client.get("/salon/paquetes").text
    assert "Manicure × 3" in t and "Sofía" in t and "$500.00" in t and "Valeria One" not in t
    with db.tx() as conn:
        sales = conn.execute(select(db.pos_sales.c.total_minor, db.pos_sales.c.method)).all()
        card = conn.execute(select(db.gift_cards)).mappings().one()
        cid = conn.execute(select(db.contacts.c.id).where(db.contacts.c.name == "Mariana Ruiz")).scalar()
    assert sorted(sales) == [(50000, "cash"), (90000, "card")]                      # both went through the register
    # Mariana comes in: her package pays the manicure (nothing at the register), Ana still earns on it
    with db.tx() as conn:
        ap = SA.book(conn, biz, "t", service_id=nails["id"], start=_at(biz, 0, 9), staff_id=ana["id"], contact_id=cid)
        pk = conn.execute(select(db.facial_packages.c.id)).scalar()
    assert "Usar sesión" in client.get(f"/salon/caja?cita={ap['id']}").text
    SA.charge(biz, "t", lines=[{"kind": "package", "package_id": str(pk), "staff_id": str(ana["id"])}], tips=[], method="cash", appt_id=ap["id"])
    with db.tx() as conn:
        assert conn.execute(select(db.facial_packages.c.sessions_used)).scalar() == 1
        assert len(conn.execute(select(db.pos_sales.c.id)).all()) == 2                 # no new sale
        assert conn.execute(select(db.appointments.c.status).where(db.appointments.c.id == ap["id"])).scalar() == "done"
        e = {p["name"]: p for p in SA.earnings(conn, biz, SA.today(biz), SA.today(biz))}
    assert e["Ana López"]["services_minor"] == 30000 and e["Ana López"]["commission_minor"] == 12000    # 900 / 3 a session
    # a used-up package can't be used again
    with db.tx() as conn:
        conn.execute(update(db.facial_packages).values(sessions_used=3))
        ap2 = SA.book(conn, biz, "t", service_id=nails["id"], start=_at(biz, 0, 11), staff_id=ana["id"], contact_id=cid)
    import pytest
    from valeria_one.services import Invalid
    with pytest.raises(Invalid):
        SA.charge(biz, "t", lines=[{"kind": "package", "package_id": str(pk), "staff_id": str(ana["id"])}], tips=[], method="cash", appt_id=ap2["id"])
    # a gift card pays part: card balance down, the register takes only the rest
    SA.charge(biz, "t", lines=[{"kind": "service", "name": "Uñas · Manicure en gel", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 35000}],
              tips=[], method="cash", appt_id=ap2["id"], gift_code=card["code"], gift_minor=20000)
    with db.tx() as conn:
        assert conn.execute(select(db.gift_cards.c.balance_minor)).scalar() == 30000
        last = conn.execute(select(db.pos_sales).order_by(db.pos_sales.c.created_at.desc()).limit(1)).mappings().one()
    assert last["total_minor"] == 15000
    with pytest.raises(Invalid):                                                    # more than the balance: refused, nothing sold
        with db.tx() as conn:
            ap3 = SA.book(conn, biz, "t", service_id=nails["id"], start=_at(biz, 0, 14), staff_id=ana["id"], contact_id=cid)
        SA.charge(biz, "t", lines=[{"kind": "service", "name": "Uñas · Manicure en gel", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 35000}],
                  tips=[], method="cash", appt_id=ap3["id"], gift_code=card["code"], gift_minor=31000)
    with db.tx() as conn:
        assert conn.execute(select(db.gift_cards.c.balance_minor)).scalar() == 30000 and len(conn.execute(select(db.pos_sales.c.id)).all()) == 3
    # the report
    t = client.get("/salon/reportes").text
    assert "Reportes" in t and "Uñas" in t and "Ana López" in t and "Manicure en gel" in t
    with db.tx() as conn:
        r = SA.report(conn, biz, SA.today(biz), SA.today(biz))
    assert r["total_minor"] == 50000 + 90000 + 15000 and r["visits"] == 2 and r["clients"] == 1 and r["new_clients"] == 1


def test_a_stylist_signs_in_and_sees_only_her_part(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    tok = csrf(client, "/salon/ajustes")
    client.post("/salon/ajustes", data={"csrf": tok, "do": "login", "id": str(ana["id"]), "username": "ana", "password": "corta"})
    with db.tx() as conn:
        assert not SA.logins(conn, biz["id"])                                        # short password: refused
    client.post("/salon/ajustes", data={"csrf": tok, "do": "login", "id": str(ana["id"]), "username": "ana", "password": "una-clave-de-ana"})
    with db.tx() as conn:
        assert SA.logins(conn, biz["id"]) == {ana["id"]: "ana"}
        email = conn.execute(select(db.users.c.email).where(db.users.c.email.like("ana@%"))).scalar()
    assert "ana" in client.get("/salon/ajustes").text
    # salon711: the OWNER's menu carries her own screens (v0.71.0 passed role only as ctx.role → owner menu was stylist-only)
    t = client.get("/salon").text
    for href in ("/salon/equipo", "/salon/servicios", "/salon/reportes", "/salon/mi-pagina", "/salon/ajustes"):
        assert f'href="{href}"' in t, href
    assert 'href="/salon/caja/corte"' in client.get("/salon/caja").text
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    s = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    t = s.get("/login").text
    stok = re.search(r'name="csrf" value="([^"]+)"', t).group(1)
    s.post("/login", data={"csrf": stok, "email": email, "password": "una-clave-de-ana"})
    t = s.get("/salon").text
    assert "Hoy" in t and "/salon/agenda" in t and "/salon/reportes" not in t and "/salon/equipo" not in t
    for page in ("/salon/reportes", "/salon/equipo", "/salon/servicios", "/salon/ajustes", "/salon/caja/corte", "/salon/mi-pagina"):
        r = s.get(page, follow_redirects=False)
        assert r.status_code in (302, 303) and r.headers["location"] == "/salon", page
    assert s.get("/salon/agenda").status_code == 200 and s.get("/salon/caja").status_code == 200
    assert 'href="/salon/caja/corte"' not in s.get("/salon/caja").text
    # the owner takes her access away: her session ends
    client.post("/salon/ajustes", data={"csrf": tok, "do": "nologin", "id": str(ana["id"])})
    assert s.get("/salon", follow_redirects=False).status_code in (302, 303, 404)
    with db.tx() as conn:
        assert not SA.logins(conn, biz["id"])


def test_hours_reviews_and_whatsapp_pages(client):
    biz, *_ = _salon(client)
    tok = csrf(client, "/salon/mi-pagina")
    t = client.get("/salon/mi-pagina").text
    assert "Horario" in t and "/b/vale-t" in t and "Valeria One" not in t
    data = {"csrf": tok}
    for d in ("mon", "tue", "wed", "thu", "fri", "sat"):
        data.update({f"{d}_on": "1", f"{d}_a": "10:00", f"{d}_b": "19:00"})
    client.post("/salon/mi-pagina", data=data)
    with db.tx() as conn:
        h = conn.execute(select(db.businesses.c.hours)).scalar()
    assert h["mon"] == [["10:00", "19:00"]] and "sun" not in h
    client.post("/salon/mi-pagina", data={"csrf": tok, "mon_on": "1", "mon_a": "19:00", "mon_b": "10:00"})   # backwards: refused
    with db.tx() as conn:
        assert conn.execute(select(db.businesses.c.hours)).scalar()["mon"] == [["10:00", "19:00"]]
    tok = csrf(client, "/salon/resenas")
    assert "Reseñas" in client.get("/salon/resenas").text
    client.post("/salon/resenas", data={"csrf": tok, "do": "link", "url": "https://g.page/r/vale/review"})
    with db.tx() as conn:
        assert conn.execute(select(db.businesses.c.review_url)).scalar() == "https://g.page/r/vale/review"
    t = client.get("/salon/whatsapp").text
    assert "WhatsApp" in t and "Todavía no hay conversaciones" in t
    for p in ("/salon/paquetes", "/salon/reportes", "/salon/equipo", "/salon/servicios", "/salon/productos", "/salon/clientas", "/salon/ajustes"):
        r = client.get(p)
        assert r.status_code == 200 and "Valeria One" not in r.text and "Valé Belleza" in r.text, p
    client.get("/salon")
    tok = csrf(client, "/salon")
    client.post("/lang/en", data={"csrf": tok})
    t = client.get("/salon/reportes").text
    assert "Reports" in t and "Collected" in t
