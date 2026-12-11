"""human02 (Tad 2026-12-11 «usm go fix it, she should always answer»): after Valeria handed Tad's chat to a person
(«Una persona le atenderá pronto»), «Ok» and «Como hago una reservation» got NO answer — needs_human silenced the booking
chat, the salon chat and the AI until the owner switched her back on by hand. Now the chat stays flagged for the owner,
but Valeria keeps answering; she steps back only while someone from the business is replying in that chat."""
import pytest
from sqlalchemy import update

from _va import Net, customer, gw_in, refuse_network
from test_chatfix01 import said, salon
from valeria_one import db


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    refuse_network(monkeypatch)


def test_a_handed_over_chat_still_gets_booking_answers():
    biz, gw = salon()
    customer(biz, gw, "Tad", who="tad")
    net = Net()
    gw_in(gw, "tad", "hola", net=net)
    with db.tx() as conn:                                      # the AI handed it to a person (as at 10:36)
        conn.execute(update(db.conversations).where(db.conversations.c.business_id == biz["id"]).values(needs_human=True))
    n = len(net.gw)
    gw_in(gw, "tad", "quiero una cita", net=net)
    assert len(net.gw) > n and "Cabello" in said(net)          # was: silence
