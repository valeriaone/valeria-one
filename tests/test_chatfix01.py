"""chatfix01 (Tad 2026-12-11 «usm go fix this shit i dont want this to happen to any messages»): the booking chat
answered «Perdón, no le entendí; responda con uno de los números» to «Cuantos» and to «Corte de cabello.» — over and
over. Now: words pick or narrow the list, questions go to her AI / answers, and the same line never comes twice."""
import pytest
from sqlalchemy import select

from _va import Net, customer, gw_in, refuse_network, shop
from valeria_one import db
from valeria_one.services import ai as AI
from valeria_one.services import booking as BK
from valeria_one.services import chatbook as CB

MENU = [("Uñas · Manicure en gel", 60), ("Uñas · Uñas acrílicas", 90), ("Pies · Pedicure spa", 70),
        ("Cabello · Corte de dama", 60), ("Cabello · Corte y peinado", 90), ("Cabello · Color de raíz", 120),
        ("Cabello · Corte de caballero", 30), ("Pestañas · Lifting de pestañas", 60), ("Cejas · Diseño de cejas", 30),
        ("Faciales · Facial Signature", 80), ("Faciales · Facial Premium", 120), ("Maquillaje · Maquillaje social", 60)]
OLD = "responda con uno de los números"


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    refuse_network(monkeypatch)


def salon(ai=False):
    biz, tg, gw = shop(name="Valé Belleza")
    with db.tx() as conn:
        conn.execute(db.booking_services.update().where(db.booking_services.c.business_id == biz["id"]).values(active=False))
        for n, m in MENU:
            BK.add_service(conn, biz, "t", name=n, minutes=m, price_minor=None)
        if ai:
            AI.save(conn, biz, "t", provider="gemini", api_key="AIza-own-key", mode="auto")
    return biz, gw


def said(net):
    return net.gw[-1]["body"] if net.gw else ""


def last_db_out(biz):
    with db.tx() as conn:
        return conn.execute(select(db.messages.c.body).where(db.messages.c.business_id == biz["id"], db.messages.c.direction == "out")
                            .order_by(db.messages.c.created_at.desc()).limit(1)).scalar()


def flow_of(biz):
    with db.tx() as conn:
        return conn.execute(select(db.conversations.c.flow).where(db.conversations.c.business_id == biz["id"])).scalar()


def test_tads_chat_no_ai():
    """The exact chat of 12-11 08:07, no AI on: «Cuantos» gets the hint once, «Corte de cabello.» shows the 3 haircuts."""
    biz, gw = salon()
    customer(biz, gw, "Tad", who="tad")
    net = Net()
    gw_in(gw, "tad", "quiero una cita", net=net)
    assert "Cabello" in said(net)
    n = len(net.gw)
    gw_in(gw, "tad", "Cuantos", net=net)
    assert len(net.gw) == n + 1 and OLD not in said(net) and "escriba lo que busca" in said(net)
    gw_in(gw, "tad", "Corte de cabello.", net=net)
    out = said(net)
    assert "Encontré estos" in out and "Corte de dama" in out and "Corte y peinado" in out and "Corte de caballero" in out
    assert "Color de raíz" not in out and "Manicure" not in out
    gw_in(gw, "tad", "Corte de dama.", net=net)                # its words → that service, on to the day
    assert "Corte de dama —" in said(net) and flow_of(biz)["step"] == "day"


def test_never_the_same_line_twice_and_never_silence():
    biz, gw = salon()
    customer(biz, gw, "Ana", who="ana")
    net = Net()
    gw_in(gw, "ana", "quiero una cita", net=net)
    gw_in(gw, "ana", "banana", net=net)
    first = said(net)
    assert "escriba lo que busca" in first
    n = len(net.gw)
    gw_in(gw, "ana", "zzz qwerty", net=net)                    # 2nd miss, no AI: the team takes it, the list closes
    assert len(net.gw) == n + 1 and said(net) != first and "Le paso su mensaje al equipo" in said(net)
    assert flow_of(biz) is None
    for t in ("1", "Cabello", "otra cosa"):
        assert OLD not in said(net)
        gw_in(gw, "ana", t, net=net)


def test_a_question_goes_to_her_ai_and_the_list_stays_open():
    biz, gw = salon(ai=True)
    customer(biz, gw, "Ana", who="ana")
    net = Net(ai_text="El corte de dama cuesta $350 y dura una hora.")
    gw_in(gw, "ana", "quiero una cita", net=net)
    assert "Cabello" in said(net)
    calls = len(net.ai_calls)
    _, r = gw_in(gw, "ana", "¿Cuánto cuesta el corte?", net=net)
    assert r == ["replied"] and len(net.ai_calls) > calls
    assert "cuesta $350" in last_db_out(biz) and OLD not in last_db_out(biz)    # her AI's answer (sent from the outbox)
    assert flow_of(biz)["step"] == "category"                  # still there: a number still works
    gw_in(gw, "ana", "Uñas", net=net)
    assert "Manicure en gel" in said(net)


def test_first_message_naming_the_service_goes_straight_on():
    biz, gw = salon()
    customer(biz, gw, "Ana", who="ana")
    net = Net()
    gw_in(gw, "ana", "Hola, quiero una cita para pedicure", net=net)
    assert "Pedicure spa —" in said(net)


def test_number_words_and_titles_without_accents():
    o = [{"id": "a", "title": "Uñas"}, {"id": "b", "title": "Cabello"}, {"id": "c", "title": "Pestañas"}]
    assert CB._choose("el 2", o)["id"] == "b" and CB._choose("opción 3", o)["id"] == "c" and CB._choose("#1", o)["id"] == "a"
    assert CB._choose("dos", o)["id"] == "b" and CB._choose("la tercera", o)["id"] == "c"
    assert CB._choose("unas", o)["id"] == "a" and CB._choose("PESTANAS!", o)["id"] == "c"
    assert CB._choose("una", o) is None and CB._choose("quiero una", o) is None     # «una» is not «1»
    assert CB._choose("banana", o) is None


def test_what_counts_as_a_question():
    for q in ("Cuantos", "¿precio?", "cuánto cuesta", "a qué hora abren?", "Donde estan", "how much is it", "Tienen lugar hoy"):
        assert CB.is_question(q), q
    for a in ("Corte de cabello.", "2", "Uñas", "mañana a las 10", "corte de dama"):
        assert not CB.is_question(a), a


def test_the_skin_finder_doesnt_loop_either():
    biz, gw = salon()
    customer(biz, gw, "Ana", who="ana")
    net = Net()
    gw_in(gw, "ana", "¿qué me recomienda para mi piel?", net=net)
    assert "¿Cómo es su piel?" in said(net)
    gw_in(gw, "ana", "banana", net=net)
    assert "Perdón, no le entendí" in said(net) and "salir" in said(net)
    n = len(net.gw)
    gw_in(gw, "ana", "banana", net=net)
    assert flow_of(biz) is None and (len(net.gw) == n or "Perdón, no le entendí" not in said(net))
