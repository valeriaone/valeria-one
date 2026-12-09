"""salonpay01 (Tad 2026-12-09 «wireplumb it first»): the salon's own Mercado Pago through her admin — the deposit when
someone books on her page or by WhatsApp, Caja takes it off the bill, her iPhone taps read back for the Corte."""
import json
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
from sqlalchemy import select, update

from test_salon70 import _at, _salon
from test_web import csrf
from valeria_one import db
from valeria_one.services import Invalid
from valeria_one.services import payments as PM
from valeria_one.services import salon as SA
from valeria_one.services import salonpay as SP

TOKEN = "APP_USR-1234567890123456-120912-abcdefabcdefabcdefabcdefabcdef-99"


class FakeMP:
    def __init__(self):
        self.calls, self.results, self.one = [], [], {}

    def __call__(self, req: httpx.Request):
        self.calls.append(req)
        path, auth = req.url.path, req.headers.get("authorization", "")
        if path == "/users/me":
            return httpx.Response(200, json={"id": 99, "nickname": "VALEBELLEZA"}) if auth == f"Bearer {TOKEN}" else httpx.Response(401, json={})
        if path == "/checkout/preferences":
            return httpx.Response(201, json={"id": "pref_9", "init_point": "https://www.mercadopago.com.mx/checkout/v1/redirect?pref_id=pref_9"})
        if path == "/v1/payments/search":
            return httpx.Response(200, json={"results": self.results})
        if path.startswith("/v1/payments/"):
            return httpx.Response(200, json=self.one)
        return httpx.Response(404, json={})


@pytest.fixture
def mp(monkeypatch):
    f = FakeMP()
    c = httpx.Client(transport=httpx.MockTransport(f))
    monkeypatch.setattr(PM, "_http", lambda http=None: http or c)
    monkeypatch.setattr(SP, "_http", lambda http=None: http or c)
    return f


def test_she_connects_her_mercado_pago_and_sets_one_deposit(client, mp):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with pytest.raises(Invalid):
        SP.connect(biz, "t", "TEST-123")                                   # not a production token
    with pytest.raises(Invalid):
        SP.connect(biz, "t", "APP_USR-" + "x" * 40)                        # Mercado Pago says no
    with db.tx() as conn:
        assert SP.account(conn, biz["id"]) is None
    tok = csrf(client, "/salon/ajustes")
    assert "Cobros con Mercado Pago" in client.get("/salon/ajustes").text
    client.post("/salon/ajustes", data={"csrf": tok, "do": "mp", "token": TOKEN})
    t = client.get("/salon/ajustes").text
    assert "Conectado" in t and "VALEBELLEZA" in t and TOKEN not in t and "APP_USR-1234" not in t
    with db.tx() as conn:
        acc = conn.execute(select(db.payment_accounts)).mappings().one()
    assert acc["provider"] == "mercadopago" and acc["config"]["access_token"].startswith("enc:")   # sealed
    client.post("/salon/ajustes", data={"csrf": tok, "do": "deposit", "deposit": "200"})
    with db.tx() as conn:
        deps = {r.deposit_minor for r in conn.execute(select(db.booking_services.c.deposit_minor).where(
            db.booking_services.c.business_id == biz["id"]))}
        assert SP.deposit(conn, biz["id"]) == 20000
    assert deps == {20000} and "200.00" in client.get("/salon/ajustes").text
    client.post("/salon/ajustes", data={"csrf": tok, "do": "deposit", "deposit": "abc"})         # nonsense: refused, kept
    client.post("/salon/ajustes", data={"csrf": tok, "do": "deposit", "deposit": ""})            # blank = none
    with db.tx() as conn:
        assert SP.deposit(conn, biz["id"]) is None
    client.post("/salon/ajustes", data={"csrf": tok, "do": "nomp"})
    with db.tx() as conn:
        assert SP.account(conn, biz["id"]) is None


def test_caja_takes_a_paid_deposit_off_the_bill_and_the_stylist_keeps_full_credit(client, mp):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with db.tx() as conn:
        ap = SA.book(conn, biz, "t", service_id=nails["id"], start=_at(biz, 0, 9), staff_id=ana["id"], name="Mariana", phone="9991234567")
        conn.execute(update(db.appointments).where(db.appointments.c.id == ap["id"])
                     .values(deposit_minor=20000, deposit_paid_at=datetime.now(timezone.utc)))
    t = client.get(f"/salon/caja?cita={ap['id']}").text
    assert "Anticipo pagado en línea" in t and "PREPAID=20000" in t
    assert ">Tarjeta</label>" in t and ">Ficha</label>" not in t           # the card method (0.71 showed the client «Ficha» word)
    res = SA.charge(biz, "t", lines=[{"kind": "service", "name": "Uñas · Manicure en gel", "staff_id": str(ana["id"]), "qty": 1,
                                      "unit_minor": 35000}], tips=[], method="cash", appt_id=ap["id"])
    assert res["sale"]["total_minor"] == 15000 and "Anticipo" in res["sale"]["note"]
    with db.tx() as conn:
        me = [p for p in SA.earnings(conn, biz, SA.today(biz), SA.today(biz)) if p["id"] == ana["id"]][0]
    assert me["services_minor"] == 35000                                    # commission on the whole service


def test_whatsapp_booking_of_two_services_asks_one_deposit_on_her_own_mercado_pago(mp, monkeypatch):
    from test_wa69 import salon, said
    from _va import Net, customer, gw_in, with_ai
    biz, tg, gw = salon()
    biz = with_ai(biz)
    c = httpx.Client(transport=httpx.MockTransport(mp))
    monkeypatch.setattr(PM, "_http", lambda http=None: c)                  # the chat's fake network knows WhatsApp, not Mercado Pago
    SP.connect(biz, "t", TOKEN)
    with db.tx() as conn:
        SP.set_deposit(conn, biz, "t", 20000)
    customer(biz, gw, "Ana", who="ana-1", phone="+529991234567")
    d = datetime.now(timezone.utc).astimezone(ZoneInfo(biz["timezone"])).date() + timedelta(days=3)
    menu = {}

    def ai(prompt, j):
        s = json.dumps(j, ensure_ascii=False)
        if "MENU:" in s:
            for line in json.loads(s)["systemInstruction"]["parts"][0]["text"].split("MENU:")[1].strip().split("\n"):
                k, rest = line.split(". ", 1)
                menu[rest.split(" (")[0]] = int(k)
            return json.dumps({"services": [menu["Uñas · Manicure en gel"], menu["Pies · Pedicure spa"]], "date": d.isoformat(),
                               "time": "11:00", "name": "Ana"})
        return None
    net = Net(ai_text=ai)
    gw_in(gw, "ana-1", "manicure en gel y pedicure spa a las 11, soy Ana", net=net)
    gw_in(gw, "ana-1", "Sí, apártelo", net=net)
    out = said(net)
    assert "Listo, quedó apartado" in out and "pague el anticipo de" in out and "mercadopago.com.mx" in out
    with db.tx() as conn:
        aps = conn.execute(select(db.appointments).order_by(db.appointments.c.starts_at)).mappings().all()
    assert aps[0]["deposit_minor"] == 20000 and aps[0]["deposit_payment_id"] and aps[1]["deposit_minor"] is None   # one per visit
    assert sum(1 for c in mp.calls if c.url.path == "/checkout/preferences") == 1


def test_her_mercado_pago_is_read_back_links_paid_and_iphone_taps_listed(client, mp):
    biz, nails, hair, ana, luz, oil = _salon(client)
    SP.connect(biz, "t", TOKEN)
    pay = PM.create(biz, "t", amount_minor=20000, description="Anticipo")
    now = datetime.now(timezone.utc)
    mp.results = [
        {"id": 501, "status": "approved", "external_reference": str(pay["id"]), "transaction_amount": 200},
        {"id": 502, "status": "approved", "external_reference": None, "transaction_amount": 450.5, "payment_type_id": "credit_card",
         "card": {"last_four_digits": "1234"}, "date_approved": now.isoformat()},
        {"id": 503, "status": "refunded", "transaction_amount": 99, "payment_type_id": "debit_card", "date_approved": now.isoformat()},
        {"id": 504, "status": "approved", "transaction_amount": "nonsense"},
    ]
    r = SP.sync(biz, now=now)
    assert r["ours_paid"] == 1 and r["kept"] == 2
    SP.sync(biz, now=now)                                                   # twice: nothing counted twice
    d = SA.today(biz)
    with db.tx() as conn:
        assert conn.execute(select(db.payments.c.status).where(db.payments.c.id == pay["id"])).scalar() == "paid"
        assert len(conn.execute(select(db.salon_mp_payments)).all()) == 2
        got, online = SP.received(conn, biz, d, d), SP.online(conn, biz, d, d)
    assert got["minor"] == 45050 and online["minor"] == 20000           # the refunded one is not money in
    t = client.get("/salon/caja/corte").text
    assert "Llegó a su Mercado Pago" in t and "••1234" in t and "En línea" in t
    assert "Pagado hoy en Mercado Pago" in client.get("/salon/caja").text
    with db.tx() as conn:
        assert SA.report(conn, biz, d, d)["online_minor"] == 20000
    assert SP.sync_all(now=now.replace(minute=7))["skipped"]               # every 5 minutes only


def test_a_notice_without_her_webhook_secret_is_only_believed_from_mercado_pago(client, mp):
    biz, *_ = _salon(client)
    acc = SP.connect(biz, "t", TOKEN)
    pay = PM.create(biz, "t", amount_minor=20000, description="Anticipo")
    hook = acc["webhook_url"].split("/hooks/")[1]
    mp.one = {"id": 777, "status": "pending", "external_reference": str(pay["id"])}
    client.post(f"/hooks/{hook}", content=json.dumps({"data": {"id": "777"}}))
    client.post(f"/hooks/{hook}", content=json.dumps({"data": {"id": "../x"}}))
    with db.tx() as conn:
        assert conn.execute(select(db.payments.c.status).where(db.payments.c.id == pay["id"])).scalar() == "pending"
    mp.one = {"id": 777, "status": "approved", "external_reference": str(pay["id"])}
    assert client.post(f"/hooks/{hook}", content=json.dumps({"data": {"id": "777"}})).status_code == 200
    with db.tx() as conn:
        assert conn.execute(select(db.payments.c.status).where(db.payments.c.id == pay["id"])).scalar() == "paid"
