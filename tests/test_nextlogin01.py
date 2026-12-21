"""nextlogin01 (Tad 2026-12-21 «fix the sign in so it goes back to the page»): opening an office page signed out, then signing
in, lands on THAT page (salon at its own address, and the general office) — our own paths only; a link to elsewhere never."""
import re

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from test_salon70 import _salon
from test_web import csrf
from valeria_one import db
from valeria_one.api import app
from valeria_one.web import studio as STU


def _anon():
    return TestClient(app, raise_server_exceptions=False, base_url="https://testserver")


def _sign_in(s, email, host=None):
    h = {"host": host} if host else {}
    tok = re.search(r'name="csrf" value="([^"]+)"', s.get("/login", headers=h).text).group(1)
    return s.post("/login", data={"csrf": tok, "email": email, "password": "una-clave-larga"}, headers=h, follow_redirects=False)


def test_salon_signs_in_back_to_the_page_asked(client):
    biz, *_ = _salon(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(slug="vale-t2", studio_host="kk-n.example"))
        email = conn.execute(select(db.users.c.email)).scalar()
    STU._hosts["at"] = 0
    h = {"host": "kk-n.example"}
    s = _anon()
    r = s.get("/salon/servicios?x=1", headers=h, follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"].endswith("/login")
    r = _sign_in(s, email, "kk-n.example")
    assert r.status_code == 303 and r.headers["location"] == "/salon/servicios?x=1"
    s2 = _anon()                                              # no page asked → home as before
    r = _sign_in(s2, email, "kk-n.example")
    assert r.headers["location"] == "/salon"


def test_the_general_office_goes_back_too_and_never_elsewhere(client):
    tok = csrf(client, "/signup")
    client.post("/signup", data={"csrf": tok, "business_name": "Taller", "country": "MX", "industry": "salon", "name": "Ana",
                                 "email": "ana-n@example.com", "password": "una-clave-larga"})
    s = _anon()
    s.get("/app/contacts", follow_redirects=False)
    assert _sign_in(s, "ana-n@example.com").headers["location"] == "/app/contacts"
    s = _anon()
    s.get("//evil.example/app", follow_redirects=False)
    s.get("/salon/redes", follow_redirects=False)               # not this business's area → its home
    assert _sign_in(s, "ana-n@example.com").headers["location"] == "/app"
    from valeria_one.web import _back_page
    for bad in ("//evil.example", "https://evil.example/x", "/\\\\evil.example", "/salonx", None, ""):
        assert _back_page(None, bad, "/salon") == "/salon", bad
    assert _back_page(None, "/salon/caja?cita=1", "/salon") == "/salon/caja?cita=1"
