"""avfocus01 (Tad 2026-12-12 «does it have what it needs, no bloat» → «usm go»): a design studio at its own address works from
its Studio — the address and sign-in open on /studio, the office menu keeps Studio, Clients, Proposals, Invoices, Calendar in view
(Inbox too once its WhatsApp is connected), Hoy loses the setup cards, and finished projects show on the Studio home.
The same office at Valeria One's address, and every other business, are unchanged."""
import os
import re
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from test_web import signup
from valeria_one import db
from valeria_one.services import projects as PR
from valeria_one.web import studio as WS

HOST = "studio.av.example.test"
SHOTS = os.environ.get("AVFOCUS_SHOTS")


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


def _studio(client, industry="design", slug="av-interiorismo"):
    signup(client, industry=industry, email="av@example.com")
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(slug=slug, name="AV Interiorismo", studio_host=HOST))
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
    WS._hosts["at"] = 0
    return biz


def _sign_in():
    st = _client()
    tok = re.search(r'name="csrf" value="([^"]+)"', st.get("/login").text).group(1)
    r = st.post("/login", data={"csrf": tok, "email": "av@example.com", "password": "una-clave-larga"}, follow_redirects=False)
    return st, r


def _menu(html):
    """(in view, under «More») — the office menu's tool links."""
    nav = html.split('<nav class="nav">', 1)[1].split("</nav>", 1)[0]
    top, _, more = nav.partition('<details class="nav-more"')
    hrefs = lambda s: re.findall(r'<a href="(/app(?:/[a-z_-]+)?|/studio)"', s)   # noqa: E731
    return hrefs(top), hrefs(more)


def test_her_address_and_sign_in_open_on_the_studio(client):
    _studio(client)
    assert _client().get("/", follow_redirects=False).headers["location"] == "/studio"
    st, r = _sign_in()
    assert r.headers["location"] == "/studio"


def test_a_short_menu_and_a_quiet_today(client):
    _studio(client)
    st, _ = _sign_in()
    page = st.get("/app")
    _save("app", page.text)
    assert page.status_code == 200
    top, more = _menu(page.text)
    assert set(top) == {"/app/studio", "/app/contacts", "/app/pipeline", "/app/invoices", "/app/calendar"}, top
    for h in ("/app", "/app/valeria", "/app/connect", "/app/inbox", "/app/website"):
        assert h in more and h not in top, h                  # one tap away, under «More»
    for card in ('id="trade"', 'id="ask"', 'id="onboard"', 'id="pw-bar"', 'href="/app/start" style'):
        assert card not in page.text, card


def test_inbox_back_in_view_once_her_whatsapp_is_connected(client):
    biz = _studio(client)
    with db.tx() as conn:
        conn.execute(insert(db.channel_accounts).values(business_id=biz["id"], channel="whatsapp", name="WA", hook_id="avfocus-hook-1"))
    st, _ = _sign_in()
    top, _ = _menu(st.get("/app").text)
    assert "/app/inbox" in top


def test_finished_projects_show_on_the_studio_home(client):
    biz = _studio(client)
    with db.tx() as conn:
        p = PR.create(conn, biz, "test", {"name": "Residencia Ópalo"})
        conn.execute(update(db.projects).where(db.projects.c.id == p["id"]).values(status="done"))
    st, _ = _sign_in()
    page = st.get("/studio")
    _save("studio", page.text)
    assert page.status_code == 200 and 'id="done"' in page.text and "Residencia Ópalo" in page.text
    assert "Terminados" in page.text or "Finished" in page.text


def test_the_same_office_at_our_address_is_unchanged(client):
    _studio(client)
    page = client.get("/app")                                # signed in by signup, at Valeria One's address
    top, _ = _menu(page.text)
    assert "/app" in top and "/app/inbox" in top           # full menu; the install bar is gone for her look too (avbar01)


def test_a_business_without_a_studio_at_its_own_address_is_unchanged(client):
    _studio(client, industry="salon", slug="salon-x")
    assert _client().get("/", follow_redirects=False).headers["location"] == "/app"
    st, r = _sign_in()
    assert r.headers["location"] == "/app"
    top, _ = _menu(st.get("/app").text)
    assert "/app" in top and "/app/inbox" in top
