"""avlook01 (Tad 2026-12-12 «studio.av-interiorismo.valai.mx/app doesnt match the website»): at AV Interiorismo's own address its
office, studio and sign-in wear her website's look (_house_av-interiorismo.html); every other business and address is unchanged."""
import os
import re
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import update

from test_web import signup
from valeria_one import db
from valeria_one.web import studio as WS

HOST = "studio.av.example.test"
SHOTS = os.environ.get("AVLOOK_SHOTS")                 # set = also write the rendered pages for screenshots


def _client():
    from valeria_one.api import app
    return TestClient(app, raise_server_exceptions=False, base_url=f"https://{HOST}")


def _save(name, html):
    if not SHOTS:
        return
    st = Path(__file__).resolve().parent.parent / "valeria_one/web/static"
    for css in ("app.css", "vo.css"):
        html = re.sub(r'<link rel="stylesheet" href="/static/' + css + r'\?v=[^"]*">', lambda m: "<style>" + (st / css).read_text() + "</style>", html)
    html = html.replace('src="/static/', 'src="file://' + str(st) + '/')
    Path(SHOTS).mkdir(parents=True, exist_ok=True)
    (Path(SHOTS) / f"{name}.html").write_text(html)


def _av(client, slug="av-interiorismo"):
    signup(client, industry="design", email="av@example.com")
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(slug=slug, name="AV Interiorismo", studio_host=HOST))
    WS._hosts["at"] = 0
    st = _client()
    tok = re.search(r'name="csrf" value="([^"]+)"', st.get("/login").text).group(1)
    r = st.post("/login", data={"csrf": tok, "email": "av@example.com", "password": "una-clave-larga"}, follow_redirects=False)
    assert r.headers["location"] in ("/app", "/studio")       # a design studio lands on its Studio (avfocus01)
    return st


def test_her_office_studio_and_sign_in_wear_her_website(client):
    login = _client().get("/login").text                # before the business exists at that address: nothing of hers
    assert "data-house" not in login
    st = _av(client)
    signin = _client().get("/login")
    _save("login", signin.text)
    assert signin.status_code == 200 and "setAttribute('data-house','av')" in signin.text and "Jost" in signin.text
    assert 'class="hmark lg"' in signin.text and "by Valeria Alvarado" in signin.text and 'class="branded"' in signin.text
    for path, name in (("/app", "app"), ("/app/contacts", "contacts"), ("/studio", "studio"), ("/app/projects", "projects")):
        r = st.get(path)
        _save(name, r.text)
        assert r.status_code == 200, path
        assert "setAttribute('data-house','av')" in r.text and "Cormorant+Garamond" in r.text, path
        assert 'class="hmark"' in r.text and "by Valeria Alvarado" in r.text, path
        assert "Valeria One</div>" not in r.text, path


def test_the_same_office_at_our_address_and_other_businesses_unchanged(client):
    _av(client)
    office = client.get("/app")                         # the same office at valeriaone's address: Valeria One's look
    assert office.status_code == 200 and "data-house" not in office.text and 'class="vo"' in office.text


def test_a_business_without_a_house_look_at_its_own_address_is_unchanged(client):
    st = _av(client, slug="otro-estudio")
    r = st.get("/app")
    assert r.status_code == 200 and "data-house" not in r.text and "hmark" not in r.text
    assert 'class="brand">AV Interiorismo</div>' in r.text   # its own name, as before


def test_house_name_never_reaches_a_template_path():
    from valeria_one.web import _house
    assert _house("av-interiorismo") == "av-interiorismo"
    for bad in ("../base", "av-interiorismo/../x", "", None, "nobody", "av interiorismo"):
        assert _house(bad) == ""
