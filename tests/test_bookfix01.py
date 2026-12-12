"""bookfix01 (Tad 2026-12-11 voice test on Valé: «Quiero una cita para un facial el sábado a las 11:00» → picked the
Signature → she asked «¿Qué día?» again; «También puedes escribir» (tú); «6:50 p.m..»). Now the day/time said before
the day step is used; the booking chat's lines are in usted; never a double period."""
import re

import pytest
from sqlalchemy import select

from _va import Net, customer, gw_in, refuse_network
from valeria_one import db
from test_chatfix01 import flow_of, said, salon


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    refuse_network(monkeypatch)


def appts(biz):
    with db.tx() as conn:
        return conn.execute(select(db.appointments).where(db.appointments.c.business_id == biz["id"])).mappings().all()


def test_tads_voice_chat_the_time_said_first_is_booked():
    biz, gw = salon()
    customer(biz, gw, "Tad", who="tad", phone="+529991234567")
    net = Net()
    gw_in(gw, "tad", "Quiero una cita para un facial mañana a las 11:00 de la mañana.", net=net)
    assert "Facial Signature" in said(net) and "Facial Premium" in said(net)
    gw_in(gw, "tad", "el signature, por favor.", net=net)
    out = said(net)
    assert "¿Qué día?" not in out, out
    a = appts(biz)
    assert len(a) == 1 and a[0]["starts_at"].hour + 0 >= 0           # booked straight away
    from zoneinfo import ZoneInfo
    assert a[0]["starts_at"].astimezone(ZoneInfo(biz["timezone"])).strftime("%H:%M") == "11:00"


def test_only_a_day_said_first_offers_that_days_times():
    biz, gw = salon()
    customer(biz, gw, "Ana", who="ana", phone="+529991234568")
    net = Net()
    gw_in(gw, "ana", "quiero una cita para un facial mañana", net=net)
    gw_in(gw, "ana", "1", net=net)
    assert "¿Qué día?" not in said(net) and flow_of(biz)["step"] == "time" and not appts(biz)


def test_nothing_said_first_asks_the_day_in_usted_without_double_period():
    biz, gw = salon()
    customer(biz, gw, "Eva", who="eva", phone="+529991234569")
    net = Net()
    gw_in(gw, "eva", "quiero una cita para un facial", net=net)
    gw_in(gw, "eva", "1", net=net)
    out = said(net)
    assert "¿Qué día?" in out and "puede escribir" in out and "puedes" not in out
    assert not re.search(r"\.\.(\s|$)", out), out
    assert flow_of(biz)["said"] is None if "said" in (flow_of(biz) or {}) else True


def test_booking_lines_speak_usted():
    import json
    es = json.load(open("valeria_one/web/locales/es.json"))
    for k in ("sc_free", "sc_ampm", "sc_cancelled", "sc_change_hint", "sc_none", "sc_offer", "sc_offer_how"):
        assert not re.search(r"\b(puedes|elige|escríbeme|necesitas|dímelo|escribe|te|responde)\b", es[k], re.I), (k, es[k])
