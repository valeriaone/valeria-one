"""bookltdk01 / audit3 (Tad 2026-12-28 «go through all these 3 websites … all good to go»): a salon's booking pages wear the standard —
ONE language link naming the other (no «ES | EN»), CL/OS with a real dark salon look — and a share preview (og tags, the salon's own
website picture). Other businesses keep their booking page."""
from test_bookvale01 import _keep, _more
from test_salon70 import _salon


def test_salon_booking_has_one_language_link_clos_dark_look_and_share_preview(client):
    biz, *_ = _salon(client)
    _more(biz)
    client.cookies.clear()
    es = client.get("/b/vale-t?hl=es").text
    _keep("ltdk_es", es)
    assert "ES</a> | <a" not in es and 'href="?hl=en" lang="en"' in es and ">EN</a>" in es
    assert '<span class="lt">CL</span><span class="dk">OS</span>' in es and "data-mode" in es
    assert ':root[data-theme="dark"]' in es and "--cream:#1a1715" in es
    assert 'property="og:image" content="https://valebelleza.example/og.jpg"' in es and 'property="og:description"' in es
    en = client.get("/b/vale-t?hl=en").text
    _keep("ltdk_en", en)
    assert 'href="?hl=es" lang="es"' in en and ">ES</a>" in en and '<span class="lt">LT</span><span class="dk">DK</span>' in en
    assert "Book online: pick a service, day and time." in en
