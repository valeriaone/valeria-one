"""cafe06 (v0.79.0): real web orders + WhatsApp — the café's WhatsApp setting, the customer's «send it to the café» link,
the order's public status, transfer only once the café has an account, card = the café's own terminal."""
from sqlalchemy import select

from test_cafe01 import _cafe, _menu
from test_web import csrf
from valeria_one import db
from valeria_one.services import cafe as CF


def _orders(client, tok, **kw):
    data = {"csrf": tok, "pickup": "1", "sala": "1", "delivery": "1", "zone_name_0": "Campus", "zone_fee_0": "10", "zone_min_0": "0"}
    data.update(kw)
    return client.post("/cafe/menu/orders", data=data)


def test_web_order_gives_status_and_a_whatsapp_link_to_the_cafe(client):
    biz = _cafe(client)
    tok, m, ids, oat, shot = _menu(client)
    _orders(client, tok, wa="999 111 2233", transfer="Banco X · Café SA · CLABE de ejemplo")
    feed = client.get("/c/de-pinta-t/menu.json").json()
    assert feed["orders"]["wa"] == "529991112233" and feed["orders"]["transfer"] is True
    assert "CLABE" not in str(feed)                                  # the account itself is never in the public feed
    body = {"name": "Ana López", "phone": "9991234567", "mode": "entrega", "zone": "z0", "pay": "tarjeta", "detail": "Biblioteca",
            "lang": "es", "lines": [{"item": ids["Latte"], "size": 1, "temp": "cold", "extras": [oat], "qty": 2},
                                    {"item": ids["Galleta chocochip"], "size": 0, "qty": 1},
                                    {"item": ids["Americano"], "size": 0, "qty": 1}]}
    j = client.post("/c/de-pinta-t/pedido", json=body).json()
    assert j["ok"] and j["number"] == 1 and j["total_minor"] == 2 * 7000 + 3000 + 1000   # americano free with the cookie
    assert j["wa"].startswith("https://wa.me/529991112233?text=") and "pedido%20%231" in j["wa"] and "Biblioteca" in j["wa"].replace("%20", " ")
    st = client.get(f"/c/de-pinta-t/pedido/{j['id']}")
    assert st.status_code == 200 and st.json() == {"number": 1, "status": "nuevo", "paid": False, "mode": "entrega", "pay": "tarjeta"}
    assert "Ana" not in st.text and "999" not in st.text
    # the café moves it forward; the customer's page sees it
    tok2 = csrf(client, "/cafe")
    client.post(f"/cafe/pedido/{j['id']}", data={"csrf": tok2, "act": "listo"})
    assert client.get(f"/c/de-pinta-t/pedido/{j['id']}").json()["status"] == "listo"
    page = client.get("/cafe").text
    assert "terminal" in page.replace("%20", " ")                       # staff WhatsApp text: card on our terminal
    # an unknown order id or another café: 404
    assert client.get("/c/de-pinta-t/pedido/00000000-0000-0000-0000-000000000000").status_code == 404
    assert client.get(f"/c/otro/pedido/{j['id']}").status_code == 404


def test_transfer_only_once_the_cafe_has_an_account_and_wa_is_optional(client):
    _cafe(client)
    tok, m, ids, oat, shot = _menu(client)
    _orders(client, tok)                                                # no account, no WhatsApp
    feed = client.get("/c/de-pinta-t/menu.json").json()
    assert feed["orders"]["transfer"] is False and feed["orders"]["wa"] == ""
    body = {"name": "Ana", "phone": "9991234567", "mode": "llevar", "pay": "transferencia",
            "lines": [{"item": ids["Americano"], "size": 0, "qty": 1}]}
    r = client.post("/c/de-pinta-t/pedido", json=body)
    assert r.status_code == 400 and "transfer" in r.json()["error"]
    j = client.post("/c/de-pinta-t/pedido", json={**body, "pay": "efectivo"}).json()
    assert j["ok"] and j["wa"] == ""
    assert _orders(client, tok, wa="12").status_code in (200, 303)       # a bad number is refused, nothing saved
    with db.tx() as conn:
        b = conn.execute(select(db.businesses)).mappings().one()
        assert CF.menu(conn, b["id"])["orders"]["wa"] == ""
