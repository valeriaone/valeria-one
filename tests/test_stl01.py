"""stl01 (v0.85.0): a business's own online store answers its chat — products, prices and orders come only from the
store's tools API; orders only to the phone that placed them; refunds/complaints go to a person; salon chats keep
working (booking, «¿tienen facial?») because the store step only answers what the store actually has. The store,
the gateway and Telegram are mocked: nothing leaves the machine."""
import json

import httpx
import pytest
from sqlalchemy import select

from _va import Net, actions, gw_in, link_owner, refuse_network, shop
from valeria_one import db
from valeria_one.services import Invalid
from valeria_one.services import storelink as SL

URL = "https://tienda.example"
KEY = "store-key-0123456789abcdefghijkl"
WHO = "+529991234567"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    refuse_network(monkeypatch)


RUBOR = {"slug": "rubor-en-polvo", "name": "Rubor Mármol Mineralizado", "brand": "Beauty Creations", "price_mxn": "185.00",
         "kind_label": "Sobre pedido", "delivery": "5-9 días hábiles", "available": True,
         "url": "https://belleza.valai.mx/p/rubor-en-polvo"}
MASCARA = {"slug": "mascara-volumen", "name": "Máscara de Pestañas Explosive Look", "brand": "Bissú", "price_mxn": "96.00",
           "kind_label": "Sobre pedido", "delivery": "5-9 días hábiles", "available": True,
           "url": "https://belleza.valai.mx/p/mascara-volumen"}


class StoreNet(Net):
    """Net + the store's tools API."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.store, self.down, self.links = [], False, []
        self.catalog = {"rubor": [RUBOR], "mascara": [MASCARA], "beauty": [RUBOR], "creations": [RUBOR]}

    def __call__(self, req: httpx.Request):
        if str(req.url).startswith(URL):
            assert req.headers["authorization"] == f"Bearer {KEY}"
            self.store.append((req.method, req.url.path, dict(req.url.params)))
            if self.down:
                return httpx.Response(500, json={"error": "down"})
            p = req.url.path
            if p == "/api/v1/products":
                words = req.url.params.get("q", "").split()
                hits = []
                for w in words:
                    for prod in self.catalog.get(w, []):
                        if prod not in hits:
                            hits.append(prod)
                if len(words) > 1 and not all(self.catalog.get(w) for w in words):
                    hits = []                                  # the store's search needs every word
                return httpx.Response(200, json={"products": hits})
            if p == "/api/v1/products/rubor-en-polvo":
                return httpx.Response(200, json={**RUBOR, "shades": [{"id": 11, "name": "Peach Flame", "available": True},
                                                                     {"id": 12, "name": "Pink Romance", "available": True}]})
            if p == "/api/v1/products/mascara-volumen":
                return httpx.Response(200, json={**MASCARA, "shades": [{"id": 21, "name": "Negro", "available": True}]})
            if p == "/api/v1/orders/K7MX2QP":
                if req.url.params.get("phone") != WHO:
                    return httpx.Response(404, json={"error": "not_found_or_not_verified"})
                return httpx.Response(200, json={"code": "K7MX2QP", "status": "shipped", "status_label": "En camino",
                                                 "items": [{"name": "Rubor Mármol Mineralizado · Peach Flame", "qty": 1}],
                                                 "delivery": "5-9 días hábiles", "carrier": "Estafeta", "tracking": "EST123",
                                                 "first_name": "Ana", "total_mxn": "284.00"})
            if p.startswith("/api/v1/orders/"):
                return httpx.Response(404, json={"error": "not_found_or_not_verified"})
            if p == "/api/v1/cart-link":
                self.links.append(json.loads(req.content))
                return httpx.Response(200, json={"url": "https://belleza.valai.mx/bolsa/link?t=signed", "problems": []})
            if p == "/api/v1/health":
                return httpx.Response(200, json={"ok": True, "payments_live": False})
            return httpx.Response(404, json={"error": "nope"})
        return super().__call__(req)

    def sent(self):
        return [m.get("body", "") for m in self.gw]


def setup(connect=True):
    biz, tg, gw = shop(name="Valé Belleza")
    net = StoreNet()
    owner = link_owner(biz, tg, net=net)
    net.tg.clear()
    if connect:
        with db.tx() as conn:
            SL.connect(conn, biz, "t", URL, KEY)
    return biz, gw, net


def say(gw, net, text, who=WHO):
    st, out = gw_in(gw, who, text, name="Ana", net=net)
    return out[0]


def test_not_connected_means_off_and_no_store_calls():
    biz, gw, net = setup(connect=False)
    say(gw, net, "¿cuánto cuesta el rubor?")
    assert net.store == []


def test_product_question_answers_with_the_stores_price_and_link():
    biz, gw, net = setup()
    r = say(gw, net, "Hola, ¿cuánto cuesta el rubor?")
    assert r == "store:answered"
    msg = net.sent()[-1]
    assert "$185" in msg and "Rubor Mármol Mineralizado (Beauty Creations)" in msg and RUBOR["url"] in msg
    assert "5-9 días hábiles" in msg


def test_price_is_whatever_the_store_says_now():
    biz, gw, net = setup()
    net.catalog["rubor"] = [{**RUBOR, "price_mxn": "150.00"}]
    say(gw, net, "precio del rubor")
    assert "$150" in net.sent()[-1] and "$185" not in net.sent()[-1]


def test_a_bare_product_name_is_found_too():
    biz, gw, net = setup()
    assert say(gw, net, "rubor beauty creations") == "store:answered"


def test_salon_questions_go_on_to_the_usual_steps():
    biz, gw, net = setup()
    r = say(gw, net, "¿tienen facial?")
    assert not r.startswith("store:")                       # nothing in the store → never «we don't have it»
    assert all("tenemos en la tienda" not in m for m in net.sent())


def test_booking_requests_are_not_taken_by_the_store():
    biz, gw, net = setup()
    r = say(gw, net, "quiero una cita para un corte mañana")
    assert r.startswith("booking:"), r


def test_i_want_it_asks_for_the_shade_when_there_are_several():
    biz, gw, net = setup()
    assert say(gw, net, "lo quiero, el rubor") == "store:answered"
    assert "Peach Flame" in net.sent()[-1] and "Pink Romance" in net.sent()[-1] and net.links == []


def test_i_want_it_with_a_shade_sends_a_ready_bag_link():
    biz, gw, net = setup()
    say(gw, net, "quiero comprar el rubor en peach flame")
    assert net.links == [{"items": [{"slug": "rubor-en-polvo", "qty": 1, "shade": "11"}]}]
    msg = net.sent()[-1]
    assert "https://belleza.valai.mx/bolsa/link?t=signed" in msg and "abren muy pronto" in msg


def test_single_shade_product_goes_straight_to_the_link():
    biz, gw, net = setup()
    say(gw, net, "me lo llevo, la mascara")
    assert net.links[0]["items"][0]["shade"] == "21"


def test_order_status_only_from_the_phone_that_ordered():
    biz, gw, net = setup()
    assert say(gw, net, "¿dónde está mi pedido K7MX2QP?") == "store:answered"
    msg = net.sent()[-1]
    assert "En camino" in msg and "EST123" in msg and "Hola Ana" in msg
    assert ("GET", "/api/v1/orders/K7MX2QP", {"phone": WHO}) in net.store


def test_order_from_another_phone_reveals_nothing():
    biz, gw, net = setup()
    r = say(gw, net, "mi pedido K7MX2QP", who="+525512345678")
    assert r == "store:not_verified"
    msg = net.sent()[-1]
    assert "mismo WhatsApp" in msg and "Rubor" not in msg and "EST123" not in msg


def test_order_question_without_a_code_asks_for_it():
    biz, gw, net = setup()
    assert say(gw, net, "¿ya llegó mi pedido?") == "store:asked_code"


def test_refund_or_complaint_goes_to_a_person_and_the_owner():
    biz, gw, net = setup()
    assert say(gw, net, "me llegó roto el rubor, quiero un reembolso") == "store:human"
    with db.tx() as conn:
        conv = conn.execute(select(db.conversations).where(db.conversations.c.business_id == biz["id"])).mappings().first()
    assert conv["needs_human"] is True
    asked = actions(biz, kind="reply")                      # the owner is asked on their chat (queued, ask01)
    assert asked and "reembolso" in json.dumps(asked[-1]["payload"], ensure_ascii=False)
    assert net.store == []                                   # no store call needed to hand over


def test_store_down_falls_through_to_the_usual_steps():
    biz, gw, net = setup()
    net.down = True
    r = say(gw, net, "precio del rubor")
    assert not r.startswith("store:")


def test_key_is_sealed_at_rest_and_bad_connections_refused():
    biz, gw, net = setup()
    with db.tx() as conn:
        row = conn.execute(select(db.app_links).where(db.app_links.c.business_id == biz["id"])).mappings().one()
        assert row["provider"] == "store" and row["tokens"]["access_token"].startswith("enc:") and KEY not in json.dumps(row["tokens"])
        assert SL.link(conn, biz["id"])["key"] == KEY
        with pytest.raises(Invalid):
            SL.connect(conn, biz, "t", "http://tienda.example", KEY)
        with pytest.raises(Invalid):
            SL.connect(conn, biz, "t", URL, "short")


def test_store_answers_are_capped_per_hour():
    biz, gw, net = setup()
    out = [say(gw, net, f"precio del rubor {i}") for i in range(8)]
    assert out.count("store:answered") == SL.MAX_PER_HOUR


class StoreMeta(StoreNet):
    """StoreNet + the Page's Messenger send API (same shape Instagram DMs use: _MessengerLike)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.fb = []

    def __call__(self, req: httpx.Request):
        if "graph.facebook.com" in str(req.url) and req.url.path.endswith("/me/messages"):
            self.fb.append(json.loads(req.content))
            return httpx.Response(200, json={"recipient_id": self.fb[-1]["recipient"]["id"], "message_id": f"m_out_{len(self.fb)}"})
        return super().__call__(req)


def test_messenger_customers_get_the_same_store_answers():
    """Phase 3: Instagram DMs and Messenger land in the same inbox and get the same store answers."""
    from test_mkt01 import APP_SECRET, fb_in
    from valeria_one.services import inbox as X
    biz, gw, net = setup()
    with db.tx() as conn:
        fb = X.connect(conn, biz, "t", channel="messenger", name="Valé Belleza",
                       cfg={"page_id": "PAGE1", "page_token": "page-token", "app_secret": APP_SECRET, "verify_token": "vt"})
    meta = StoreMeta()
    st, out = fb_in(fb, "PSID-77", "¿cuánto cuesta el rubor?", net=meta)
    assert out == ["store:answered"], out
    sent = [m["message"].get("text", "") for m in meta.fb if m["recipient"]["id"] == "PSID-77"]
    assert sent and "$185" in sent[-1] and RUBOR["url"] in sent[-1]
