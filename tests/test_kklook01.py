"""kklook01 (Tad 2026-12-20 «usm go do the release»; rule: «by Valé» on EVERY Kool Kidz page): at KOOL KIDZ's own address its
sign-in and its salon admin wear its look — their colours + «KOOL KIDZ by Valé» with De Pinta's hand-written «Valé» and the winking lash.
Valé Belleza and every other salon unchanged."""
import re

from sqlalchemy import update

from test_salon70 import _salon
from valeria_one import db
from valeria_one.web import studio as STU


def _own(client, slug):
    _salon(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(slug=slug, studio_host="kk-t.example"))
    STU._hosts["at"] = 0
    return {"host": "kk-t.example"}


def test_kool_kidz_wears_its_look_and_mark_on_sign_in_and_salon_admin(client):
    h = _own(client, "kool-kidz")
    for page in ("/salon", "/salon/agenda", "/salon/caja", "/salon/clientas"):
        t = client.get(page, headers=h).text
        assert t.count('class="kkmark') == 2 and "<animate" in t and 'class="lash"' in t and "Great+Vibes" in t, page   # sidebar + phone bar
        assert "data-house','kk'" in t and "#E29E3B" in t, page
        assert len(set(re.findall(r'clipPath id="(kkc\d+)"', t))) == 2, page                                       # two marks, two clip ids
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    anon = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    t = anon.get("/login", headers=h).text
    assert 'class="kkmark lg"' in t and "data-house','kk'" in t and "<animate" in t and "KOOL KIDZ Plus by Valé" in t   # kkplus01 12-27: renamed
    assert re.search(r'Z</b><span class="kkpl"><span class="kks"></span><b[^>]*>P</b><b[^>]*>L</b><b[^>]*>U</b><b[^>]*>S</b>', t), "PLUS after KIDZ"


def test_vale_belleza_and_other_salons_unchanged(client):
    h = _own(client, "vale-belleza")
    t = client.get("/salon", headers=h).text
    assert 'kkmark' not in t and "data-house','kk'" not in t and "Valé Belleza" in t
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(slug="otro-salon"))
    STU._hosts["at"] = 0
    t = client.get("/salon", headers=h).text
    assert 'kkmark' not in t and 'data-house' not in t
