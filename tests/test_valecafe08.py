"""valecafe08 (Tad 2026-12-28 «valecafe.valai.mx/cafe looks like shit, doesnt match the whole website layout»): at Valé Café's own
address its café admin + sign-in wear the website (cream, ink, Valé green, Italiana + Jost, the script «Valé»); every café admin gets
the standard foot (one language button, the door; CL/OS where the café's look has both); other cafés keep their look."""
import os
import pathlib

from sqlalchemy import update

from test_cafe01 import _cafe
from valeria_one import db
from valeria_one.web import studio as STU

OUT = pathlib.Path(os.environ.get("VC08_OUT", "/tmp/vc08_html"))
PAGES = ("/cafe", "/cafe/caja", "/cafe/menu", "/cafe/clientes", "/cafe/gastos", "/cafe/turnos", "/cafe/corte")


def _own(client, slug):
    _cafe(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(slug=slug, studio_host="cafe-t.example"))
    STU._hosts["at"] = 0
    return {"host": "cafe-t.example"}


def test_vale_cafe_admin_wears_the_website(client):
    h = _own(client, "vale-cafe")
    OUT.mkdir(parents=True, exist_ok=True)
    for page in PAGES:
        r = client.get(page, headers=h)
        assert r.status_code == 200, page
        t = r.text
        assert t.count('class="vcmark') == 2, page                       # side menu + phone top
        assert "Italiana" in t and "Mrs+Saint+Delafield" in t and "#384443" in t, page
        assert 'class="dpmark' not in t, page
        assert t.count('action="/logout"') == 2 and "M9 21H5" in t and ">Salir<" not in t, page   # the door, side + phone
        assert ">CL<" in t and ">OS<" in t, page
        (OUT / (page.strip("/").replace("/", "_") + ".html")).write_text(t)
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    anon = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    t = anon.get("/login", headers=h).text
    assert "data-house','vc'" in t and "Italiana" in t
    (OUT / "login.html").write_text(t)


def test_other_cafe_keeps_its_look_with_the_standard_foot(client):
    h = _own(client, "otro-cafe")
    t = client.get("/cafe", headers=h).text
    assert 'class="vcmark' not in t and "_cafe_" not in t and "--bg:#1d1020" in t
    assert "M9 21H5" in t and ">Salir<" not in t                        # the door everywhere; no CL/OS without two looks (css hides it)
