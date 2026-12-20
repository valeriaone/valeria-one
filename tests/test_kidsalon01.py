"""kidsalon01 (Tad 2026-12-20 «add the snip-its stuff to the office» → «usm go all 5»): a kids' salon (features.kids_salon) —
children under the parent (with what to watch for), the child of each visit (salon or public booking), the first-haircut
diploma, the Club Kool card (a stamp per paid visit, N = a free cut, checked by the server), the treasure-chest reminder.
Off for every other salon."""
import json
import re

from sqlalchemy import select, update

from test_salon70 import _at, _salon
from test_web import csrf
from valeria_one import db
from valeria_one.services import booking as BK
from valeria_one.services import salonkids as KS


def _kids(client, need=0):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with db.tx() as conn:
        feats = {"salon_admin": True, "kids_salon": True}
        if need:
            feats["kidcard_need"] = need
        conn.execute(update(db.businesses).values(name="KOOL KIDZ", features=feats))
        cut = BK.add_service(conn, {**biz, "features": feats}, "t", name="Cortes · Primer corte (con diploma)", minutes=30, price_minor=20000)
    return biz, cut, hair, ana


def _book(client, biz, svc, staff, kid, hm="10:00", name="Laura Pérez", phone="9991234567"):
    d = _at(biz, 0, 10).date().isoformat()
    tok = csrf(client, f"/salon/agenda?d={d}")
    client.post("/salon/agenda", data={"csrf": tok, "day": d, "hm": hm, "staff": str(staff["id"]), "service": str(svc["id"]),
                                       "name": name, "phone": phone, "kid": kid})
    with db.tx() as conn:
        return dict(conn.execute(select(db.appointments).order_by(db.appointments.c.created_at.desc())).mappings().first())


def _charge(client, ap, price, staff, **extra):
    tok = csrf(client, f"/salon/caja?cita={ap['id']}")
    pl = {"lines": [{"kind": "service", "name": ap["title"], "staff_id": str(staff["id"]), "qty": 1, "unit_minor": price}], "tips": [],
          "discount": extra.pop("discount", 0)}
    return client.post("/salon/caja", data={"csrf": tok, "cita": str(ap["id"]), "method": "cash", "payload": json.dumps(pl), **extra},
                       follow_redirects=False)


def test_off_for_other_salons(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    d = _at(biz, 0, 10).date().isoformat()
    assert 'name="kid"' not in client.get(f"/salon/agenda?d={d}").text
    ap = _book(client, biz, nails, ana, "Sofía")
    with db.tx() as conn:
        assert not conn.execute(select(db.salon_kids)).first() and not conn.execute(select(db.salon_visit_kids)).first()
    assert client.get(f"/salon/diploma/{ap['id']}").status_code == 404
    assert "Club Kool" not in client.get("/salon/ajustes").text


def test_children_under_the_parent_shown_on_the_day_with_what_to_watch(client):
    biz, cut, hair, ana = _kids(client)
    ap = _book(client, biz, cut, ana, "Sofía")
    with db.tx() as conn:
        kids = conn.execute(select(db.salon_kids)).mappings().all()
        assert [k["name"] for k in kids] == ["Sofía"] and kids[0]["contact_id"] == ap["contact_id"]
    cid = ap["contact_id"]
    tok = csrf(client, f"/salon/clienta/{cid}")
    client.post(f"/salon/clienta/{cid}", data={"csrf": tok, "do": "kid", "kid_id": str(kids[0]["id"]), "kid_name": "Sofía",
                                               "kid_birthday": "2022-03-01", "kid_likes": "Fleco recto", "kid_sens": "Miedo a la máquina",
                                               "kid_allergies": "Látex"})
    client.post(f"/salon/clienta/{cid}", data={"csrf": tok, "do": "kid", "kid_name": "Mateo"})
    page = client.get(f"/salon/clienta/{cid}").text
    assert "Sofía" in page and "Mateo" in page and "Miedo a la máquina" in page and 'id="ninos"' in page
    hoy = client.get("/salon").text
    assert "🧒" in hoy and "Sofía" in hoy and "Miedo a la máquina" in hoy and "Látex" in hoy and "Fleco recto" in hoy
    assert re.search(r"Sofía</b> · \d+ años", hoy)
    ap2 = _book(client, biz, hair, ana, "  sofía ", hm="11:00")                 # same child, any spelling of spaces/case
    with db.tx() as conn:
        assert conn.execute(select(db.salon_kids)).fetchall().__len__() == 2
        assert KS.visit_kids(conn, biz["id"], [ap2["id"]])[ap2["id"]]["name"] == "Sofía"
    hostile = _book(client, biz, hair, ana, "<script>x</script>", hm="12:00")
    assert "<script>x</script>" not in client.get("/salon").text                 # escaped
    # another family's child can't be put on this visit
    with db.tx() as conn:
        other = KS.save_kid(conn, biz, "t", _book(client, biz, hair, ana, "", hm="13:00", name="Otra", phone="9997654321")["contact_id"], name="Lalo")
        try:
            KS.set_visit_kid(conn, biz, ap["id"], other["id"])
            assert False
        except Exception as e:
            assert "kid" in str(e).lower()


def test_first_haircut_diploma_from_the_visit(client):
    biz, cut, hair, ana = _kids(client)
    ap = _book(client, biz, cut, ana, "Emiliano")
    hoy = client.get("/salon").text
    assert f"/salon/diploma/{ap['id']}" in hoy                                   # only on a «Primer corte» visit
    d = client.get(f"/salon/diploma/{ap['id']}")
    assert d.status_code == 200 and "Emiliano" in d.text and "Ana López" in d.text and "Diploma del primer corte" in d.text
    assert "@page{size:letter landscape" in d.text
    other = _book(client, biz, hair, ana, "Emiliano", hm="12:00")
    assert f"/salon/diploma/{other['id']}" not in client.get("/salon").text


def test_club_kool_card_stamps_free_cut_and_server_checks(client):
    biz, cut, hair, ana = _kids(client)
    tok = csrf(client, "/salon/ajustes")
    assert "Tarjeta Club Kool" in client.get("/salon/ajustes").text
    client.post("/salon/ajustes", data={"csrf": tok, "do": "kidcard", "need": "2"})
    with db.tx() as conn:
        b = dict(conn.execute(select(db.businesses)).mappings().one())
        assert KS.need(b) == 2
    a1 = _book(client, biz, hair, ana, "Sofía", hm="10:00")
    assert _charge(client, a1, 40000, ana).status_code == 303
    r = client.get("/salon/caja?venta=x")
    assert "cofre del tesoro" in r.text                                          # the prize reminder after a sale
    with db.tx() as conn:
        assert KS.stamps(conn, biz["id"], a1["contact_id"]) == 1
    a2 = _book(client, biz, hair, ana, "Sofía", hm="11:00")
    assert "1/2" in client.get(f"/salon/caja?cita={a2['id']}").text
    r = _charge(client, a2, 40000, ana, kidfree="1", discount=40000)            # not full yet: refused
    with db.tx() as conn:
        assert KS.stamps(conn, biz["id"], a1["contact_id"]) == 1 and not conn.execute(select(db.salon_checkouts).where(
            db.salon_checkouts.c.appointment_id == a2["id"])).first()
    _charge(client, a2, 40000, ana)
    a3 = _book(client, biz, hair, ana, "Sofía", hm="12:00")
    page = client.get(f"/salon/caja?cita={a3['id']}").text
    assert "2/2" in page and 'id="kfree"' in page
    r = _charge(client, a3, 40000, ana, kidfree="1", discount=99000)            # more than the service: refused
    with db.tx() as conn:
        assert KS.stamps(conn, biz["id"], a1["contact_id"]) == 2
    r = _charge(client, a3, 40000, ana, kidfree="1", discount=40000)
    assert r.status_code == 303
    with db.tx() as conn:
        assert KS.stamps(conn, biz["id"], a1["contact_id"]) == 0                 # −2, and the free visit earns nothing
        s = conn.execute(select(db.pos_sales).order_by(db.pos_sales.c.number.desc())).mappings().first()
        assert s["total_minor"] == 0
    client.post("/salon/ajustes", data={"csrf": tok, "do": "kidcard", "need": "99"})   # out of range: kept
    with db.tx() as conn:
        assert KS.need(dict(conn.execute(select(db.businesses)).mappings().one())) == 2


def test_the_public_booking_page_asks_the_child(client):
    biz, cut, hair, ana = _kids(client)
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    anon = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    page = anon.get(f"/b/vale-t/{cut['id']}")
    assert page.status_code == 200 and 'name="kid"' in page.text
    slot = _at(biz, 1, 10)
    tok = csrf(anon, f"/b/vale-t/{cut['id']}")
    r = anon.post(f"/b/vale-t/{cut['id']}", data={"csrf": tok, "starts_at": slot.isoformat(), "name": "Papá Juan", "phone": "9995551234",
                                                  "kid": "Lía"})
    assert r.status_code == 200, r.text[:300]
    with db.tx() as conn:
        k = conn.execute(select(db.salon_kids)).mappings().one()
        assert k["name"] == "Lía" and conn.execute(select(db.salon_visit_kids)).first()
