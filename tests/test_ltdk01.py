"""ltdk01 (Tad 2026-12-28 «default language ES, language selection shows opposite, LT DK, door icon … all sites, all pages»):
Spanish before anyone picks (never the browser), ONE language button naming the other, LT/DK naming the other look,
the thin door on the sign-in page (exit) and in the office (sign out)."""
import re

from valeria_one import config


def _switch(page):
    """The language control (a button form in the office, a link bar on public pages): what it offers."""
    m = re.search(r'class="hlang"[^>]*>(.*?)</(form|nav)>', page, re.S)
    return re.findall(r'(?:value="|\?hl=)([a-z]+)"', m.group(1)) if m else None


def test_the_shipped_default_is_spanish(monkeypatch):
    monkeypatch.delenv("VO_DEFAULT_LANG", raising=False)
    assert config.DEFAULT_LANG() == "es"


def test_sign_in_opens_spanish_for_an_english_browser_with_one_button_ltdk_and_a_door(client, monkeypatch):
    monkeypatch.setenv("VO_DEFAULT_LANG", "es")
    page = client.get("/login", headers={"Accept-Language": "en-US,en;q=0.9"}).text
    assert 'lang="es"' in page
    assert _switch(page) == ["en"] and "|" not in page.split('class="hlang"')[1].split("</")[0]
    assert '<span class="lt">CL</span><span class="dk">OS</span>' in page and 'class="half"' not in page   # ltdk05: Spanish = CL/OS
    assert 'class="door"' in page and "M9 21H5" in page and 'href="/"' in page.split('class="door"')[0][-120:]


def test_after_picking_english_the_button_offers_spanish(client, monkeypatch):
    monkeypatch.setenv("VO_DEFAULT_LANG", "es")
    from test_selfhost import csrf
    tok = csrf(client, "/login")
    client.post("/lang", data={"csrf": tok, "code": "en"}, follow_redirects=False)
    page = client.get("/login").text
    assert 'lang="en"' in page and _switch(page) == ["es"]
    assert '<span class="lt">LT</span><span class="dk">DK</span>' in page                                   # ltdk05: English = LT/DK


def test_the_name_on_a_business_sign_in_goes_back_to_its_website(client):
    """ltdk01b (Tad 12-28 «if i click on Valé Belleza should take me back to website … all logins»): on the business's own
    address the name/mark links to «/» (its website) and so does the door."""
    from test_avfocus01 import _client, _studio
    _studio(client)
    own = _client().get("/login").text
    m = re.search(r'<a href="/" class="brand-home"[^>]*>(.*?)</a>', own, re.S)
    assert m and "hkick" in m.group(1), own[:300]                                  # her mark + «Oficina» are the link
    assert re.search(r'<a href="/" class="door"', own)
