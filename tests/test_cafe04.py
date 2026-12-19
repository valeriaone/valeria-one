"""cafe04 (Tad 2026-12-19 «i want vale on all pages to be animated with the eyelashes winking on all even admin portal»): at De Pinta's
own address its sign-in and its café admin wear its mark — «DE PINTA» + «Valé» writing itself + the winking lash; other cafés unchanged."""
from sqlalchemy import update

from test_cafe01 import _cafe
from valeria_one import db
from valeria_one.web import studio as STU


def _own(client, slug):
    _cafe(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(slug=slug, studio_host="cafe-t.example"))
    STU._hosts["at"] = 0
    return {"host": "cafe-t.example"}


def test_de_pinta_wears_its_animated_mark_on_sign_in_and_admin(client):
    h = _own(client, "de-pinta")
    for page in ("/cafe", "/cafe/caja", "/cafe/clientes"):
        t = client.get(page, headers=h).text
        assert t.count('class="dpmark') == 2 and "<animate" in t and 'class="lash"' in t and "Great+Vibes" in t, page   # sidebar + phone top
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    anon = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    t = anon.get("/login", headers=h).text
    assert 'class="dpmark lg"' in t and 'data-house\',\'dp\'' in t and "<animate" in t
    ids = __import__("re").findall(r'clipPath id="(dpc\d+)"', client.get("/cafe", headers=h).text)
    assert len(ids) == 2                                                   # two marks on one page, two clip ids


def test_another_cafe_keeps_its_plain_name(client):
    h = _own(client, "otro-cafe")
    t = client.get("/cafe", headers=h).text
    assert 'class="dpmark' not in t and "De Pinta" in t
