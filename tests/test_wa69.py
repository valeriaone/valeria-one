"""wa69 (Tad 2026-12-09 «usm go build all 5» + «the salon remembers what was done»): a salon's WhatsApp like maestros."""
import json
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from _va import Net, customer, gw_in, refuse_network, shop, with_ai
from valeria_one import channels, db
from valeria_one.services import booking as BK
from valeria_one.services import salonchat as SC
from valeria_one.services import servicenotes as SN

MENU = [("Uñas · Manicure en gel", 60), ("Uñas · Uñas acrílicas", 90), ("Pies · Pedicure spa", 70), ("Cabello · Corte de dama", 60),
        ("Cabello · Color de raíz", 120), ("Pestañas · Lifting de pestañas", 60), ("Cejas · Diseño de cejas", 30),
        ("Faciales · Facial Signature", 80), ("Faciales · Facial Premium", 120), ("Depilación · Cera: axilas", 15),
        ("Maquillaje · Maquillaje social", 60)]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    refuse_network(monkeypatch)


def salon():
    biz, tg, gw = shop(name="Valé Belleza")
    with db.tx() as conn:
        conn.execute(db.booking_services.update().where(db.booking_services.c.business_id == biz["id"]).values(active=False))
        for n, m in MENU:
            BK.add_service(conn, biz, "t", name=n, minutes=m, price_minor=None)
    return biz, tg, gw


def said(net):
    return net.gw[-1]["body"] if net.gw else ""


def test_a_long_menu_asks_the_category_first():
    biz, tg, gw = salon()
    customer(biz, gw, "Ana", who="ana-1")
    net = Net()
    gw_in(gw, "ana-1", "quiero una cita", net=net)
    first = said(net)
    assert "Uñas" in first and "Cabello" in first and "Pestañas" in first and "Manicure" not in first
    gw_in(gw, "ana-1", "Uñas", net=net)
    assert "Manicure en gel" in said(net) and "Uñas acrílicas" in said(net) and "Corte" not in said(net)


def test_the_skin_finder_in_the_chat():
    biz, tg, gw = salon()
    customer(biz, gw, "Ana", who="ana-1")
    net = Net()
    gw_in(gw, "ana-1", "¿qué me recomienda para mi piel?", net=net)
    assert "¿Cómo es su piel?" in said(net) and "Grasa" in said(net)
    gw_in(gw, "ana-1", "Grasa", net=net)
    assert "¿Qué le molesta" in said(net)
    gw_in(gw, "ana-1", "Acné o granitos", net=net)
    gw_in(gw, "ana-1", "Puntos negros", net=net)
    gw_in(gw, "ana-1", "Eso es todo", net=net)
    assert "granitos ahora" in said(net)
    gw_in(gw, "ana-1", "Muchos e inflamados", net=net)
    out = said(net)
    assert "Facial Signature · enfoque Anti-acné" in out and "cada 3 semanas" in out and "no hacemos extracción" in out
    with db.tx() as conn:
        assert conn.execute(select(db.conversations.c.flow)).scalar() is None
    r = SC.recommend("normal", ["acne"], "quistes")
    assert any("dermatólogo" in w for w in r["warnings"])


def test_one_message_books_two_services_back_to_back():
    biz, tg, gw = salon()
    biz = with_ai(biz)
    customer(biz, gw, "Ana", who="ana-1", phone="+529991234567")
    tz = ZoneInfo(biz["timezone"])
    d = datetime.now(timezone.utc).astimezone(tz).date() + timedelta(days=3)
    menu = {}

    def ai(prompt, j):
        sys_ = json.dumps(j, ensure_ascii=False)
        if "MENU:" in sys_:
            menu_txt = json.loads(sys_)["systemInstruction"]["parts"][0]["text"] if "systemInstruction" in j else ""
            for line in menu_txt.split("MENU:")[1].strip().split("\n"):
                k, rest = line.split(". ", 1)
                menu[rest.split(" (")[0]] = int(k)
            return json.dumps({"services": [menu["Uñas · Manicure en gel"], menu["Pies · Pedicure spa"]], "date": d.isoformat(),
                               "time": "11:00", "name": "Ana"})
        return None
    net = Net(ai_text=ai)
    gw_in(gw, "ana-1", "quiero manicure en gel y pedicure spa el día que le dije como a las 11, soy Ana", net=net)
    assert "¿Le aparto Manicure en gel + Pedicure spa" in said(net) and "11:00" in said(net)
    gw_in(gw, "ana-1", "Sí, apártelo", net=net)
    assert "Listo, quedó apartado" in said(net)
    with db.tx() as conn:
        aps = conn.execute(select(db.appointments).order_by(db.appointments.c.starts_at)).mappings().all()
    assert [a["title"] for a in aps] == ["Uñas · Manicure en gel", "Pies · Pedicure spa"]
    assert aps[0]["starts_at"].astimezone(tz).time() == time(11) and aps[1]["starts_at"] == aps[0]["ends_at"]


def test_unclear_messages_go_to_the_usual_booking():
    biz, tg, gw = salon()
    biz = with_ai(biz)
    customer(biz, gw, "Ana", who="ana-1")
    net = Net(ai_text=lambda p, j: json.dumps({"services": [], "date": None, "time": None}) if "MENU:" in json.dumps(j, ensure_ascii=False) else None)
    gw_in(gw, "ana-1", "quiero una cita para algo bonito", net=net)
    assert "¿Le aparto" not in said(net) and "Uñas" in said(net)                    # the usual menu


def test_the_contact_card():
    biz, tg, gw = salon()
    customer(biz, gw, "Ana", who="ana-1")
    with db.tx() as conn:
        conn.execute(db.businesses.update().where(db.businesses.c.id == biz["id"]).values(site={"whatsapp": "+529990001111"}))
    net = Net()
    gw_in(gw, "ana-1", "me pasa su contacto?", net=net)
    m = net.gw[-1]["media"][0]
    assert m["type"] == "contact" and m["phone"] == "+529990001111" and m["name"] == "Valé Belleza"


def test_her_voice_back_after_a_voice_note(monkeypatch):
    from valeria_one.services import leadvoice as LV
    biz, tg, gw = salon()
    biz = with_ai(biz)
    customer(biz, gw, "Ana", who="ana-1")
    monkeypatch.setattr(channels.adapter("webhook").__class__, "download", lambda self, cfg, m: (b"OggS-voice", "audio/ogg"))
    monkeypatch.setattr(LV, "speak", lambda biz, words, http=None: (b"RIFF0000WAVEfake", "audio/wav"))
    monkeypatch.setattr(SC, "to_whatsapp_audio", lambda raw, mime: (b"OggS-her-voice", "audio/ogg"))
    net = Net(audio_words="quiero una cita")
    gw_in(gw, "ana-1", "", media=[{"type": "audio", "mime": "audio/ogg", "url": "https://gw.example/media/1"}], net=net)
    kinds = [((g.get("media") or [{}])[0] or {}).get("type") for g in net.gw]
    assert kinds[-1] == "audio" and "Uñas" in net.gw[-2]["body"]              # the menu in words, then her voice
    n = len(net.gw)
    gw_in(gw, "ana-1", "Uñas", net=net)                                        # typed: no voice
    assert all(((g.get("media") or [{}])[0] or {}).get("type") != "audio" for g in net.gw[n:])


def test_photo_advice_with_the_business_own_ai(monkeypatch):
    biz, tg, gw = salon()
    biz = with_ai(biz)
    customer(biz, gw, "Ana", who="ana-1")
    monkeypatch.setattr(channels.adapter("webhook").__class__, "download", lambda self, cfg, m: (b"\xff\xd8jpeg", "image/jpeg"))

    class PhotoNet(Net):
        def __call__(self, req):
            if "generativelanguage" in str(req.url):
                j = json.loads(req.content)
                if any("inline_data" in p and p["inline_data"]["mime_type"].startswith("image") for p in j["contents"][-1]["parts"]):
                    return __import__("httpx").Response(200, json={"candidates": [{"content": {"parts": [
                        {"text": "Veo uñas cortas y quebradizas. Le ayudarían Uñas (manicure en gel)."}]}}]})
            return super().__call__(req)
    net = PhotoNet()
    gw_in(gw, "ana-1", "¿qué me recomiendan?", media=[{"type": "image", "mime": "image/jpeg", "url": "https://gw.example/media/2"}], net=net)
    assert "manicure en gel" in said(net) and "orientación" in said(net)


def test_the_salon_remembers_and_offers_the_same_again(client):
    biz, tg, gw = salon()
    c = customer(biz, gw, "Ana", who="ana-1")
    with db.tx() as conn:
        svc = conn.execute(select(db.booking_services).where(db.booking_services.c.name == "Uñas · Manicure en gel")).mappings().one()
        tz = ZoneInfo(biz["timezone"])
        start = datetime.combine(datetime.now(timezone.utc).astimezone(tz).date() - timedelta(days=25), time(10), tz)
        ap = conn.execute(db.appointments.insert().values(business_id=biz["id"], contact_id=c["id"], title=svc["name"],
                                                          starts_at=start, ends_at=start + timedelta(minutes=60), service_id=svc["id"],
                                                          status="booked").returning(db.appointments)).mappings().one()
        SN.save(conn, biz, ap["id"], fields={"Color y marca": "Nude 12 OPI", "Forma": "almendra", "Nope": "x"},
                notes="Le gustó corto", reaction="Irritación con el removedor de acetona", by="Vale")
        row = conn.execute(select(db.service_notes)).mappings().one()
        assert row["fields"] == {"Color y marca": "Nude 12 OPI", "Forma": "almendra"} and row["touch_up_days"] == 21
        assert conn.execute(select(db.appointments.c.status)).scalar() == "done"
        assert SN.reactions(conn, biz["id"], c["id"]) == ["Irritación con el removedor de acetona"]
    net = Net()
    gw_in(gw, "ana-1", "quiero una cita", net=net)
    assert "Lo de la vez pasada" in said(net)
    gw_in(gw, "ana-1", "lo mismo", net=net)
    assert "Manicure en gel" in said(net)
    # the touch-up: no consent → nothing; consent → once
    with db.tx() as conn:
        conn.execute(db.contacts.update().where(db.contacts.c.id == c["id"]).values(marketing_consent=False))
        conn.execute(db.conversations.update().values(flow=None))
    st = SN.round_(http=net.http)
    with db.tx() as conn:
        assert conn.execute(select(db.service_notes.c.touch_up_sent)).scalar() is True
    assert st["touch_ups"] == 0


def test_touch_up_goes_once_with_consent():
    biz, tg, gw = salon()
    c = customer(biz, gw, "Ana", who="ana-1")
    with db.tx() as conn:
        svc = conn.execute(select(db.booking_services).where(db.booking_services.c.name == "Pestañas · Lifting de pestañas")).mappings().one()
        start = datetime.now(timezone.utc) - timedelta(days=20)
        ap = conn.execute(db.appointments.insert().values(business_id=biz["id"], contact_id=c["id"], title=svc["name"], starts_at=start,
                                                          ends_at=start + timedelta(minutes=60), service_id=svc["id"], status="done")
                          .returning(db.appointments)).mappings().one()
        SN.save(conn, biz, ap["id"], fields={"Curva": "C"}, by="Vale")
    net = Net()
    assert SN.round_(http=net.http)["touch_ups"] == 1 and "ya le toca su lifting de pestañas" in said(net) and "curva: C" in said(net)
    assert SN.round_(http=net.http)["touch_ups"] == 0


def test_history_and_card_pages(client):
    from _va import owner_session
    biz, tg, gw = salon()
    c = customer(biz, gw, "Ana", who="ana-1")
    with db.tx() as conn:
        svc = conn.execute(select(db.booking_services).where(db.booking_services.c.name == "Cabello · Color de raíz")).mappings().one()
        start = datetime.now(timezone.utc) - timedelta(days=2)
        ap = conn.execute(db.appointments.insert().values(business_id=biz["id"], contact_id=c["id"], title=svc["name"], starts_at=start,
                                                          ends_at=start + timedelta(minutes=120), service_id=svc["id"])
                          .returning(db.appointments)).mappings().one()
    owner_session(client, biz)
    r = client.get(f"/app/servicio/{ap['id']}")
    assert r.status_code == 200 and "Fórmula de color" in r.text and "Oxidante" in r.text
    import re
    tok = re.search(r'name="csrf" value="([^"]+)"', r.text).group(1)
    r = client.post(f"/app/servicio/{ap['id']}", data={"csrf": tok, "f:Fórmula de color": "7.1 + 20 vol", "notes": "raíz 3 cm", "touch": "42"},
                    follow_redirects=False)
    assert r.status_code == 303
    h = client.get(f"/app/historial/{c['id']}").text
    assert "7.1 + 20 vol" in h and "Cabello" in h
    assert "Historial de servicios" in client.get(f"/app/contacts/{c['id']}").text


def test_the_finder_speaks_english_too():
    biz, tg, gw = salon()
    customer(biz, gw, "Kate", who="kate-1")
    net = Net()
    gw_in(gw, "kate-1", "what treatment do you recommend for my skin?", net=net)
    assert "What is your skin like?" in said(net) and "Oily" in said(net)
    gw_in(gw, "kate-1", "Dry", net=net)
    gw_in(gw, "kate-1", "Dryness", net=net)
    gw_in(gw, "kate-1", "That's all", net=net)
    assert "Hydration focus" in said(net) and "every 5 weeks" in said(net)
