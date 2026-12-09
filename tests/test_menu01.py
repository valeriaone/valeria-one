"""menu01 (Tad 2026-12-09: the salon's own website must be managed from her office): /b/<slug>/menu.json = the live menu."""
from sqlalchemy import update

from conftest import make_business
from _va import ALL_WEEK
from valeria_one import db
from valeria_one.services import booking as BK


def test_the_website_reads_services_prices_and_hours_from_the_office(client):
    biz, _ = make_business("MX", "salon", name="Valé Belleza")
    with db.tx() as conn:
        biz = BK.save_settings(conn, biz, "t", enabled=True, slug="vale-prueba", hours=ALL_WEEK, notice_minutes=0, days_ahead=30)
        BK.add_service(conn, biz, "t", name="Uñas · Manicure en gel", minutes=60, price_minor=35000)
        BK.add_service(conn, biz, "t", name="Cabello: Corte de dama", minutes=60, price_minor=None)
        BK.add_service(conn, biz, "t", name="Facial Signature", minutes=80, price_minor=70000)
    r = client.get("/b/vale-prueba/menu.json")
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "*"
    m = r.json()
    assert m["business"] == "Valé Belleza" and m["booking_url"].endswith("/b/vale-prueba") and m["hours"]
    by = {s["title"]: s for s in m["services"]}
    assert by["Manicure en gel"]["category"] == "Uñas" and by["Manicure en gel"]["price"].startswith("$350")
    assert by["Corte de dama"]["category"] == "Cabello" and by["Corte de dama"]["price"] == ""
    assert by["Facial Signature"]["category"] == "" and by["Facial Signature"]["minutes"] == 80
    assert by["Facial Signature"]["book_url"].endswith(by["Facial Signature"]["id"])
    # a price changed in the office is on the website at once
    with db.tx() as conn:
        conn.execute(update(db.booking_services).where(db.booking_services.c.name == "Facial Signature").values(price_minor=80000))
    assert {s["title"]: s for s in client.get("/b/vale-prueba/menu.json").json()["services"]}["Facial Signature"]["price"].startswith("$800")
    # booking off = no menu
    with db.tx() as conn:
        conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(booking_enabled=False))
    assert client.get("/b/vale-prueba/menu.json").status_code == 404
    assert client.get("/b/nobody/menu.json").status_code == 404


# ---------------------------------------------------------------- ownoffice01: the salon's admin at its own address, its own name
def test_a_salon_office_at_its_own_address_wears_its_name_not_ours():
    import re
    from fastapi.testclient import TestClient
    from sqlalchemy import select
    from test_web import signup
    from valeria_one.api import app
    from valeria_one.services import site as SI
    from valeria_one.web import studio as WS
    c = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    signup(c, industry="salon", email="vale@example.com")
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(name="Valé Belleza", studio_host="admin.vale.test"))
        b = dict(conn.execute(select(db.businesses)).mappings().one())
        SI.save(conn, b, "test", enabled=True, brand="1", color="#384443")
    WS._hosts["at"] = 0
    own = TestClient(app, raise_server_exceptions=False, base_url="https://admin.vale.test")
    r = own.get("/login")
    t = r.text
    assert r.status_code == 200 and "Valé Belleza" in t and "Studio" not in t
    assert "Valeria One" not in t                                              # not even a footer line
    assert "Valeria One" not in re.search(r"<title>(.*?)</title>", t, re.S).group(1)
    tok = re.search(r'name="csrf" value="([^"]+)"', t).group(1)
    r = own.post("/login", data={"csrf": tok, "email": "vale@example.com", "password": "una-clave-larga"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/app", r.headers.get("location")
    t = own.get("/app").text
    assert '<div class="brand">Valé Belleza</div>' in t and "/static/icon.svg" not in t
    assert "Valeria One" not in re.search(r"<title>(.*?)</title>", t, re.S).group(1)
    assert own.get("/", follow_redirects=False).headers["location"] == "/app"
    # the office at our own address is unchanged
    t = c.get("/app").text
    assert '<img src="/static/icon.svg" alt="">Valeria One' in t



def test_at_its_own_address_people_sign_in_with_a_username():
    import re
    from fastapi.testclient import TestClient
    from sqlalchemy import insert, select
    from test_web import signup
    from valeria_one.api import app
    from valeria_one.services import site as SI
    from valeria_one.services import users as US
    from valeria_one.web import studio as WS
    c = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    signup(c, industry="salon", email="dueña@example.com")
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(name="Valé Belleza", studio_host="admin.vale.test"))
        b = dict(conn.execute(select(db.businesses)).mappings().one())
        SI.save(conn, b, "test", enabled=True, brand="1")
        u = conn.execute(insert(db.users).values(email="valeria@admin.vale.test", name="Valeria",
                                                  password_hash=US._ph.hash("una-clave-larga")).returning(db.users)).mappings().one()
        US.add_member(conn, b["id"], u["id"], "owner")
    WS._hosts["at"] = 0
    own = TestClient(app, raise_server_exceptions=False, base_url="https://admin.vale.test")
    t = own.get("/login", headers={"Accept-Language": "es-MX"}).text
    assert 'autocomplete="username"' in t and 'type="email"' not in t.split('action="/login"')[1].split("</form>")[0]
    tok = re.search(r'name="csrf" value="([^"]+)"', t).group(1)
    r = own.post("/login", data={"csrf": tok, "email": "Valeria", "password": "una-clave-larga"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/app"
    # at our own address a bare username means nothing
    t = c.get("/login").text
    tok = re.search(r'name="csrf" value="([^"]+)"', t).group(1)
    c.cookies.clear()
    t = c.get("/login").text
    tok = re.search(r'name="csrf" value="([^"]+)"', t).group(1)
    assert c.post("/login", data={"csrf": tok, "email": "valeria", "password": "una-clave-larga"}, follow_redirects=False).headers["location"] == "/login"
