"""counterday01 (Tad 2026-12-21 «usm go build 1 2 3 4» → «just do all»): the counter's day — Mi día with her appointments
(child + notes + Cobrar), the parent's phone on a walk-in sale (stamp, receipt), the walk-in list (every child written down;
taken; charged from it or «se fue» with why), «pausa» (not a red flag), the photo of the finished cut, her stars,
«se acabó» to the owner."""
import io
import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update

from test_counter01 import _counter_on, _enter, _png, _tok
from test_payroll01 import _book
from valeria_one import db
from valeria_one.services import salon as SA
from valeria_one.services import salonmostrador as MO
from valeria_one.services import salonpayroll as PRL
from valeria_one.services import staff as SF


def _line(staff, price=20000, name="Cortes · Corte niño"):
    return [{"kind": "service", "name": name, "staff_id": str(staff["id"]), "qty": 1, "unit_minor": price}]


def test_walkin_list_taken_charged_from_it_with_stamp_and_receipt_or_left_with_why(client):
    biz, ana, luz, ipad = _counter_on(client)
    assert _enter(ipad, ana, "1234").headers["location"] == "/salon/turnos"
    t = ipad.get("/salon/espera").text
    assert "Sin cita" in t and 'href="/salon/espera"' in t
    tok = _tok(ipad, "/salon/espera")
    ipad.post("/salon/espera", data={"csrf": tok, "do": "add", "child": "Sofía", "phone": "9991230001"})
    ipad.post("/salon/espera", data={"csrf": tok, "do": "add", "child": "Leo", "phone": ""})
    ipad.post("/salon/espera", data={"csrf": tok, "do": "add", "child": "", "phone": ""})              # no name: refused
    with db.tx() as conn:
        ws = {w["child"]: w for w in MO.walkins(conn, biz)}
    assert set(ws) == {"Sofía", "Leo"} and ws["Sofía"]["contact_id"] and not ws["Leo"]["contact_id"]
    ipad.post("/salon/espera", data={"csrf": tok, "do": "take", "id": str(ws["Sofía"]["id"])})
    page = ipad.get(f"/salon/caja?espera={ws['Sofía']['id']}").text
    assert "Sofía" in page and 'name="espera"' in page
    ct = _tok(ipad, "/salon/caja")
    r = ipad.post("/salon/caja", data={"csrf": ct, "method": "cash", "espera": str(ws["Sofía"]["id"]),
                                       "payload": json.dumps({"lines": _line(ana), "tips": [], "discount": 0})}, follow_redirects=False)
    assert r.status_code == 303
    with db.tx() as conn:
        w = conn.execute(select(db.salon_walkins).where(db.salon_walkins.c.id == ws["Sofía"]["id"])).mappings().one()
        co = conn.execute(select(db.salon_checkouts)).mappings().one()
        rc = conn.execute(select(db.salon_receipts.c.status)).scalar()
    assert w["status"] == "done" and w["staff_id"] == ana["id"] and w["checkout_id"] == co["id"] and co["contact_id"] == ws["Sofía"]["contact_id"]
    assert rc == "pending"                                       # a receipt is queued for the parent
    ipad.post("/salon/espera", data={"csrf": tok, "do": "left", "id": str(ws["Leo"]["id"]), "why": ""})   # needs a reason
    ipad.post("/salon/espera", data={"csrf": tok, "do": "left", "id": str(ws["Leo"]["id"]), "why": "no quiso esperar"})
    with db.tx() as conn:
        wf = MO.walkin_flags(conn, biz)
        txt = PRL.summary_text(conn, biz, SA.today(biz), "es")
    assert wf["n"] == 2 and wf["done"] == 1 and [(w["child"], w["note"], w["by"]) for w in wf["left"]] == [("Leo", "no quiso esperar", "Ana López")]
    assert "Sin cita: 2 anotados · 1 cobrados · 1 se fueron" in txt and "Leo se fue: no quiso esperar (marcó: Ana López)" in txt
    assert "Sin cita: 2" in client.get("/salon").text


def test_walkin_taken_and_not_charged_for_an_hour_is_flagged(client):
    biz, ana, luz, ipad = _counter_on(client)
    with db.tx() as conn:
        w = MO.add_walkin(conn, biz, "t", "Mía")
        MO.take_walkin(conn, biz, "t", w["id"], luz["id"])
        conn.execute(update(db.salon_walkins).values(started_at=datetime.now(timezone.utc) - timedelta(minutes=70)))
        wf = MO.walkin_flags(conn, biz)
    assert [x["child"] for x in wf["stuck"]] == ["Mía"]
    assert "🚩 🧒 Mía" in client.get("/salon").text


def test_walkin_sale_with_the_parents_phone_keeps_the_family(client):
    biz, ana, luz, ipad = _counter_on(client)
    _enter(ipad, ana, "1234")
    assert 'name="cphone"' in ipad.get("/salon/caja").text
    ct = _tok(ipad, "/salon/caja")
    ipad.post("/salon/caja", data={"csrf": ct, "method": "cash", "cphone": "9991230002", "cname": "Laura",
                                   "payload": json.dumps({"lines": _line(ana), "tips": [], "discount": 0})})
    with db.tx() as conn:
        co = conn.execute(select(db.salon_checkouts)).mappings().one()
        c = conn.execute(select(db.contacts).where(db.contacts.c.id == co["contact_id"])).mappings().one()
    assert c["phone"].endswith("9991230002")


def test_mi_dia_shows_her_appointments_with_cobrar_and_her_stars(client):
    biz, ana, luz, ipad = _counter_on(client)
    with db.tx() as conn:
        svc = conn.execute(select(db.booking_services).order_by(db.booking_services.c.name)).mappings().first()
    _book(client, biz, svc, ana, hm="17:00", name="Paula Díaz", phone="9991230003")
    _book(client, biz, svc, luz, hm="18:00", name="Otra Clienta", phone="9991230004")
    _enter(ipad, ana, "1234")
    md = ipad.get("/salon/mi-dia").text
    assert "Mis citas de hoy" in md and "Paula Díaz" in md and "Otra Clienta" not in md and "/salon/caja?cita=" in md
    assert "Mis estrellas" in md and "¿Se acabó algo?" in md


def test_pausa_is_not_a_red_flag_and_clocking_out_ends_it(client):
    biz, ana, luz, ipad = _counter_on(client)
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=3)
    with db.tx() as conn:
        conn.execute(db.clock_entries.insert().values(business_id=biz["id"], staff_id=ana["id"], in_at=start, source="self"))
        conn.execute(db.salon_breaks.insert().values(business_id=biz["id"], staff_id=ana["id"], started_at=start + timedelta(minutes=50),
                                                     ended_at=start + timedelta(minutes=140)))
        conn.execute(db.clock_entries.insert().values(business_id=biz["id"], staff_id=luz["id"], in_at=start, source="self"))
        gaps = PRL.gap_flags(conn, biz, SA.today(biz), now=now)
        prod = {p["name"]: p for p in PRL.productivity(conn, biz, SA.today(biz), now=now)}
    assert [g["name"] for g in gaps] == ["Luz Pérez"]          # Ana: 50 min + break + 40 min = no stretch over 60
    assert prod["Ana López"]["clocked"] == 90 and prod["Luz Pérez"]["clocked"] == 180
    _enter(ipad, ana, "1234")
    t = _tok(ipad, "/salon/mi-dia")
    ipad.post("/salon/mi-dia/pausa", data={"csrf": t})
    with db.tx() as conn:
        assert MO.open_break(conn, biz["id"], ana["id"])
    assert "En pausa desde" in ipad.get("/salon/mi-dia").text
    ct = _tok(ipad, "/salon/turnos")
    ipad.post("/salon/turnos/clock", data={"csrf": ct}, files={"photo": ("me.png", _png(), "image/png")})   # clock out
    with db.tx() as conn:
        assert not MO.open_break(conn, biz["id"], ana["id"])


def test_photo_of_the_finished_cut_goes_on_the_record(client):
    biz, ana, luz, ipad = _counter_on(client)
    _enter(ipad, ana, "1234")
    ct = _tok(ipad, "/salon/caja")
    r = ipad.post("/salon/caja", data={"csrf": ct, "method": "cash", "cphone": "9991230005",
                                       "payload": json.dumps({"lines": _line(ana), "tips": [], "discount": 0})}, follow_redirects=False)
    page = ipad.get(r.headers["location"]).text
    assert "Foto del corte terminado" in page
    co = re.search(r'/salon/caja/foto/([0-9a-f-]+)', page).group(1)
    ft = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    ipad.post(f"/salon/caja/foto/{co}", data={"csrf": ft}, files={"photo": ("cut.png", _png(), "image/png")})
    with db.tx() as conn:
        ph = conn.execute(select(db.salon_photos)).mappings().one()
        cid = conn.execute(select(db.salon_checkouts.c.contact_id)).scalar()
    assert ph["contact_id"] == cid and ph["label"] == "despues"
    assert "Foto guardada" in ipad.get(f"/salon/caja?co={co}").text


def test_se_acabo_tells_the_owner(client):
    biz, ana, luz, ipad = _counter_on(client)
    _enter(ipad, ana, "1234")
    t = _tok(ipad, "/salon/mi-dia")
    ipad.post("/salon/mi-dia/seacabo", data={"csrf": t, "what": "shampoo de niños"})
    with db.tx() as conn:
        note = conn.execute(select(db.assistant_actions.c.summary).where(db.assistant_actions.c.kind == "notice")).scalar()
    assert "Se acabó: shampoo de niños" in note and "Ana López" in note


def test_english_counter_day_words(client):
    biz, ana, luz, ipad = _counter_on(client)
    _enter(ipad, ana, "1234")
    t = _tok(ipad, "/salon/mi-dia")
    ipad.post("/lang/en", data={"csrf": t})
    md = ipad.get("/salon/mi-dia").text
    assert "My appointments today" in md and "Did something run out?" in md and "Mis citas de hoy" not in md
    e = ipad.get("/salon/espera").text
    assert "Walk-ins" in e and "Llegó sin cita" not in e
