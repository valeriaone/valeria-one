"""kkprep01 (Tad 2026-12-20 «usm go 1 2 3 5»): KOOL KIDZ's WhatsApp booking asks whose visit it is — the child's name is
kept under the parent and on the visit (same as the Agenda and the public booking page); a grown-up's service (corte papá,
adulto) doesn't ask; other businesses never ask. Her AI gives the business's own booking address."""
import pytest
from sqlalchemy import select, update

from _va import Net, customer, gw_in, refuse_network
from valeria_one import db
from valeria_one.services import ai as AI
from valeria_one.services import booking as BK
from valeria_one.services import salonkids as KS
from test_chatfix01 import flow_of, said, salon


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    refuse_network(monkeypatch)


def kidz(kids=True):
    biz, gw = salon()
    with db.tx() as conn:
        conn.execute(db.booking_services.update().where(db.booking_services.c.business_id == biz["id"]).values(active=False))
        for n in ("Cortes · Corte niño", "Cortes · Corte papá"):
            BK.add_service(conn, biz, "t", name=n, minutes=30, price_minor=20000)
        if kids:
            conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(features={"kids_salon": True}))
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == biz["id"])).mappings().one())
    return biz, gw


def visits(biz):
    with db.tx() as conn:
        aps = conn.execute(select(db.appointments).where(db.appointments.c.business_id == biz["id"])).mappings().all()
        return aps, KS.visit_kids(conn, biz["id"], [a["id"] for a in aps])


def test_whatsapp_booking_asks_the_childs_name_and_keeps_it():
    biz, gw = kidz()
    customer(biz, gw, "Laura", who="laura", phone="+529991234567")
    net = Net()
    gw_in(gw, "laura", "Quiero una cita para un corte niño mañana a las 11:00", net=net)
    if flow_of(biz) and flow_of(biz).get("step") == "service":
        gw_in(gw, "laura", "1", net=net)
    assert "nombre del niño o niña" in said(net) and flow_of(biz)["step"] == "kid"
    assert not visits(biz)[0]
    gw_in(gw, "laura", "Se llama Sofía, tiene 5 años", net=net)
    aps, vk = visits(biz)
    assert len(aps) == 1 and vk[aps[0]["id"]]["name"] == "Sofía"
    assert "para Sofía" in said(net)
    with db.tx() as conn:                                      # under the parent: the next visit finds the same child
        assert [k["name"] for k in KS.kids_of(conn, biz["id"], aps[0]["contact_id"])] == ["Sofía"]


def test_a_grown_ups_service_and_other_businesses_never_ask():
    biz, gw = kidz()
    customer(biz, gw, "Pepe", who="pepe", phone="+529991234568")
    net = Net()
    gw_in(gw, "pepe", "Quiero una cita para un corte papá mañana a las 11:00", net=net)
    if flow_of(biz) and flow_of(biz).get("step") == "service":
        gw_in(gw, "pepe", "2", net=net)
    assert "nombre del niño" not in said(net) and len(visits(biz)[0]) == 1
    biz2, gw2 = kidz(kids=False)
    customer(biz2, gw2, "Ana", who="ana", phone="+529991234569")
    net2 = Net()
    gw_in(gw2, "ana", "Quiero una cita para un corte niño mañana a las 11:00", net=net2)
    if flow_of(biz2) and flow_of(biz2).get("step") == "service":
        gw_in(gw2, "ana", "1", net=net2)
    assert "nombre del niño" not in said(net2) and len(visits(biz2)[0]) == 1


def test_no_name_in_the_answer_asks_again_and_books_nothing():
    biz, gw = kidz()
    customer(biz, gw, "Eva", who="eva", phone="+529991234570")
    net = Net()
    gw_in(gw, "eva", "Quiero una cita para un corte niño mañana a las 11:00", net=net)
    if flow_of(biz) and flow_of(biz).get("step") == "service":
        gw_in(gw, "eva", "1", net=net)
    gw_in(gw, "eva", "5 años", net=net)
    assert flow_of(biz)["step"] == "kid" and not visits(biz)[0]


def test_names_read_from_what_parents_write():
    for t, want in [("Se llama Sofía, tiene 5 años", "Sofía"), ("Es para mi hijo Emiliano", "Emiliano"),
                    ("mi hija se llama ana maría y tiene 3", "Ana María"), ("Hola, es para mi niña Valentina (4 años)", "Valentina"),
                    ("5 años", ""), ("?", "")]:
        assert KS.kid_from_text(t) == want, t


def test_ai_facts_give_the_businesss_own_booking_address():
    biz, gw = kidz()
    with db.tx() as conn:
        conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(studio_host="kk.example", booking_enabled=True))
        b = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == biz["id"])).mappings().one())
        assert f"https://kk.example/b/{b['slug']}" in AI._facts(conn, b)
