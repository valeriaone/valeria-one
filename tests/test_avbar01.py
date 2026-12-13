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
