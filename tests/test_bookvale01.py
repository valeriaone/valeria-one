"""bookvale01 (Tad 2026-12-11 «valeriaone.valai.mx/b/vale-belleza doesnt look like the website colors and template make it
same»): a salon with its own admin books in the look of its own website; every other business keeps its booking page."""
import os
import re

from sqlalchemy import select, update

from test_salon70 import _salon
from valeria_one import db
from valeria_one.services import booking as BK

SHOTS = os.environ.get("BOOKVALE_SHOTS")                      # a folder: save each page's HTML there for screenshots


def _keep(name, html):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        html = html.replace("<head>", '<head><base href="https://valeriaone.valai.mx/">', 1)
        open(os.path.join(SHOTS, name + ".html"), "w").write(html)


def _more(biz):
    with db.tx() as conn:
        conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(studio_host="valebelleza.example"))
        row = conn.execute(select(db.businesses.c.site).where(db.businesses.c.id == biz["id"])).scalar() or {}
        conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(
            site={**row, "brand": "1", "color": "#384443"}))      # live Valé: brand "1" (not a colour) — footfix01
        for n, m in (("Uñas · Uñas acrílicas", 90), ("Cabello · Corte y peinado", 90), ("Pestañas · Lifting de pestañas", 60),
                     ("Faciales · Facial Signature", 80)):
            BK.add_service(conn, dict(conn.execute(select(db.businesses).where(db.businesses.c.id == biz["id"])).mappings().one()),
                           "t", name=n, minutes=m, price_minor=None)


def test_her_booking_pages_wear_her_website(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    _more(biz)
    client.cookies.clear()
    r = client.get("/b/vale-t?hl=es")
    page = r.text
    _keep("es_service", page)
    assert r.status_code == 200
    assert 'class="branded sb"' in page or re.search(r'<body class="[^"]*\bsb\b', page)
    assert "Italiana" in page and "Jost" in page and "sb-top" in page and 'class="sb-mono"' in page and ">VB<" in page
    assert "Nuestros servicios" in page and "Reserve su cita" in page
    assert "--green:#384443}" in page and "--green:1}" not in page        # her footer green, never site.brand
    tabs = re.findall(r'class="sb-tab"[^>]*>([^<]+)<', page)
    assert tabs == ["Uñas", "Cabello", "Pestañas", "Faciales"]
    assert ">Manicure en gel<" in page and ">Corte de dama<" in page and "Reservar →" in page
    assert page.count(" hidden>") >= 3                         # only the first category shows until a tab is tapped
    assert "https://valebelleza.example/" in page and "← Volver a la página" in page
    assert "Valeria One" not in page.split("<body", 1)[1]       # nothing of ours
    assert "Salon, spa" not in page and "Salón, spa" not in page
    t = client.get(f"/b/vale-t/{hair['id']}?hl=es").text
    _keep("es_time", t)
    assert "sb-top" in t and "Corte de dama" in t and 'name="starts_at"' in t
    assert "Elija día y hora" in t and "Sus datos" in t                          # usted, like the rest of her page
    for tu in ("Elige", "Tus datos", "tienes cita", "escríbenos", "únete", "Estás"):
        assert tu not in t, tu
    e = client.get("/b/vale-t?hl=en").text
    _keep("en_service", e)
    assert "Our services" in e and "Book your visit" in e and "Book →" in e


def test_other_businesses_keep_their_booking_page(client):
    biz, *_ = _salon(client, on=False)
    client.cookies.clear()
    page = client.get("/b/vale-t?hl=es").text
    assert "sb-top" not in page and "Italiana" not in page and not re.search(r'<body class="[^"]*\bsb\b', page)
