"""avbar01 (Tad 2026-12-12 «usm go hide the install bar too»): a business with its own look (templates/_house_<slug>.html)
never sees our «Install the app — Valeria One…» bar — not at its own address, not at Valeria One's. Every other business keeps it."""
from test_avfocus01 import _client, _sign_in, _studio


def test_no_install_bar_for_her_office_at_our_address(client):
    _studio(client)
    page = client.get("/app")                                 # signed in by signup, at Valeria One's address
    assert page.status_code == 200 and 'id="pw-bar"' not in page.text


def test_no_install_bar_for_her_office_at_her_address(client):
    _studio(client)
    st, _ = _sign_in()
    assert 'id="pw-bar"' not in st.get("/app").text


def test_a_business_without_its_own_look_keeps_the_install_bar(client):
    _studio(client, industry="salon", slug="salon-x")
    assert 'id="pw-bar"' in client.get("/app").text           # at our address
    st, _ = _sign_in()
    assert 'id="pw-bar"' in st.get("/app").text               # and at its own


def _lang_bits(html):
    body = html.split("</head>", 1)[1]
    return ('class="hlang"' in body, 'data-autosubmit aria-label="Language"' in body, 'class="vsw" data-mode' in body)


def test_her_office_shows_one_language_button_and_ltdk(client):
    """ltdk01 (12-28, was enes01's EN | ES + half circle): ONE language button naming the other language + LT/DK — no bulb,
    no 11-language list."""
    _studio(client)
    st, _ = _sign_in()
    for path in ("/app/projects", "/app", "/studio"):
        page = st.get(path)
        assert page.status_code == 200, path
        assert _lang_bits(page.text) == (True, False, True), path
        assert 'value="en"' in page.text and 'value="es"' not in page.text and 'value="fr"' not in page.text and "bulb" not in page.text, path
        assert ('<span class="lt">CL</span><span class="dk">OS</span>' if __import__("re").search(r'<html lang="es', page.text) else '<span class="lt">LT</span><span class="dk">DK</span>') in page.text, path   # ltdk05
    login = _client().get("/login").text
    assert _lang_bits(login) == (True, False, True) and "bulb" not in login


def test_the_language_button_switches_her_office_language(client):
    _studio(client)
    st, _ = _sign_in()
    tok = __import__("re").search(r'name="csrf" value="([^"]+)"', st.get("/app/projects").text).group(1)
    st.post("/lang", data={"csrf": tok, "code": "en"})
    page = st.get("/app/projects").text                                   # in English: the button offers Spanish
    assert 'lang="en"' in page and 'value="es"' in page and ">ES</button>" in page and 'value="en"' not in page
    st.post("/lang", data={"csrf": tok, "code": "es"})
    page = st.get("/app/projects").text                                   # back in Spanish: it offers English
    assert 'lang="es"' in page and 'value="en"' in page and ">EN</button>" in page


def test_every_business_gets_en_es_and_the_half_circle(client):
    _studio(client, industry="salon", slug="salon-x")
    st, _ = _sign_in()
    assert _lang_bits(st.get("/app").text) == (True, False, True)
    assert _lang_bits(client.get("/app").text) == (True, False, True)          # at our address too
