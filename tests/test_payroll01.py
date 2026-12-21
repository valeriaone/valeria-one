"""payroll01 (Tad 2026-12-21 «usm go build all 8, services only»): a salon's payroll and the checks around its money
(features.salon_payroll) — weekly pay sheet from clock-ins + commission on services charged, advances, visits not charged,
no-shows and who marked them, the card terminal vs «Tarjeta», the client's receipt, walk-in turn order, profit, the nightly note."""
import json
import re
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update

from test_salon70 import _at, _salon
from test_web import csrf
from valeria_one import db
from valeria_one.services import salon as SA
from valeria_one.services import salonpayroll as PRL
from valeria_one.services import staff as SF


def _on(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(features={"salon_admin": True, "salon_payroll": True}))
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
        for m in (ana, luz):
            SA.set_pay(conn, biz, m["id"], 2000, 0)              # 20 % on services, nothing on products
            PRL.set_daily(conn, biz, "t", m["id"], 45000)        # $450 a day
    return biz, nails, hair, ana, luz, oil


def _clock_days(biz, staff, days):
    """Clock-ins on the given days back from today (ending 8 h later), inside the current week only."""
    with db.tx() as conn:
        for back in days:
            t = _at(biz, -back, 10)
            conn.execute(db.clock_entries.insert().values(business_id=biz["id"], staff_id=staff["id"], in_at=t, out_at=t + timedelta(hours=8),
                                                          source="self"))


def _book(client, biz, svc, staff, hm="10:00", name="Laura Pérez", phone="9991234567", days=0):
    d = _at(biz, days, 10).date().isoformat()
    tok = csrf(client, f"/salon/agenda?d={d}")
    client.post("/salon/agenda", data={"csrf": tok, "day": d, "hm": hm, "staff": str(staff["id"]), "service": str(svc["id"]),
                                       "name": name, "phone": phone})
    with db.tx() as conn:
        return dict(conn.execute(select(db.appointments).order_by(db.appointments.c.created_at.desc())).mappings().first())


def _charge(client, lines, tips=(), method="cash", cita=None):
    tok = csrf(client, "/salon/caja" + (f"?cita={cita}" if cita else ""))
    data = {"csrf": tok, "method": method, "payload": json.dumps({"lines": list(lines), "tips": list(tips), "discount": 0})}
    if cita:
        data["cita"] = str(cita)
    return client.post("/salon/caja", data=data, follow_redirects=False)


def test_off_for_other_salons(client):
    _salon(client)
    for page in ("/salon/nomina", "/salon/turnos", "/salon/gastos", "/salon/ganancias"):
        assert client.get(page).status_code == 404, page
    t = client.get("/salon").text
    assert 'href="/salon/nomina"' not in t and "Siguiente sin cita" not in t
    assert "Terminal (Clip)" not in client.get("/salon/caja/corte").text


def test_pay_sheet_is_clocked_days_plus_commission_on_services_only_tips_minus_advances_frozen_then_paid(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    t0 = SA.today(biz)
    back = [i for i in range(t0.weekday() + 1)][:3]               # up to 3 days of this week (today included)
    _clock_days(biz, ana, back)
    ap = _book(client, biz, hair, ana)
    r = _charge(client, [{"kind": "service", "name": ap["title"], "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000},
                         {"kind": "product", "item_id": str(oil["id"]), "staff_id": str(ana["id"]), "qty": 1}],
                tips=[{"staff_id": str(ana["id"]), "minor": 5000}], cita=ap["id"])
    assert r.status_code == 303
    tok = csrf(client, "/salon/nomina")
    client.post("/salon/nomina", data={"csrf": tok, "do": "advance", "staff": str(ana["id"]), "amount": "100", "note": "pasaje", "drawer": "1"})
    with db.tx() as conn:
        row = next(r for r in PRL.sheet(conn, biz, t0) if r["staff_id"] == ana["id"])
    n = len(back)
    assert row["days"] == n and row["daily_minor"] == 45000 and row["services_minor"] == 40000
    assert row["commission_minor"] == 8000                       # 20 % of the $400 service — the $120 oil earns nothing
    assert row["tips_minor"] == 5000 and row["advances_minor"] == 10000
    assert row["gross_minor"] == n * 45000 + 8000 + 5000 and row["net_minor"] == row["gross_minor"] - 10000 and row["status"] == "draft"
    page = client.get("/salon/nomina").text
    assert "Ana López" in page and "Por aprobar" in page and "pasaje" in page
    # changing the days needs a reason
    client.post("/salon/nomina", data={"csrf": tok, "do": "approve", "staff": str(ana["id"]), "semana": t0.isoformat(), "days": str(n + 1), "reason": ""})
    with db.tx() as conn:
        assert not conn.execute(select(db.salon_payroll)).first()
    client.post("/salon/nomina", data={"csrf": tok, "do": "approve", "staff": str(ana["id"]), "semana": t0.isoformat(), "days": str(n)})
    with db.tx() as conn:
        p = dict(conn.execute(select(db.salon_payroll)).mappings().one())
        adv = conn.execute(select(db.salon_advances)).mappings().one()
    assert p["net_minor"] == row["net_minor"] and adv["payroll_id"] == p["id"]
    # a sale after approval doesn't move the approved sheet
    _charge(client, [{"kind": "service", "name": "Cabello · Corte de dama", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}])
    with db.tx() as conn:
        again = next(r for r in PRL.sheet(conn, biz, t0) if r["staff_id"] == ana["id"])
    assert again["status"] == "approved" and again["net_minor"] == p["net_minor"]
    # the advance can't be voided once it's on a sheet
    client.post("/salon/nomina", data={"csrf": tok, "do": "void_advance", "id": str(adv["id"]), "why": "error"})
    with db.tx() as conn:
        assert conn.execute(select(db.salon_advances.c.voided_at)).scalar() is None
    # paid: the wage goes into Books (staff), from the drawer; then it can't be reopened
    client.post("/salon/nomina", data={"csrf": tok, "do": "paid", "id": str(p["id"]), "how": "cash", "drawer": "1", "semana": t0.isoformat()})
    client.post("/salon/nomina", data={"csrf": tok, "do": "reopen", "id": str(p["id"]), "semana": t0.isoformat()})
    with db.tx() as conn:
        p = dict(conn.execute(select(db.salon_payroll)).mappings().one())
        es = conn.execute(select(db.book_entries).order_by(db.book_entries.c.created_at)).mappings().all()
    assert p["paid_at"] and p["paid_how"] == "cash"
    assert [(e["category"], e["amount_minor"], e["from_drawer"]) for e in es] == [("staff", 10000, True), ("staff", p["net_minor"], True)]
    assert "Pagada" in client.get(f"/salon/nomina?semana={t0.isoformat()}").text


def test_reopen_unpaid_frees_its_advances_and_future_weeks_cant_be_approved(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    t0 = SA.today(biz)
    tok = csrf(client, "/salon/nomina")
    client.post("/salon/nomina", data={"csrf": tok, "do": "advance", "staff": str(luz["id"]), "amount": "50"})
    client.post("/salon/nomina", data={"csrf": tok, "do": "approve", "staff": str(luz["id"]), "semana": t0.isoformat()})
    with db.tx() as conn:
        pid = conn.execute(select(db.salon_payroll.c.id)).scalar()
    client.post("/salon/nomina", data={"csrf": tok, "do": "reopen", "id": str(pid), "semana": t0.isoformat()})
    with db.tx() as conn:
        assert not conn.execute(select(db.salon_payroll)).first()
        assert conn.execute(select(db.salon_advances.c.payroll_id)).scalar() is None
    nxt = (t0 + timedelta(days=7)).isoformat()
    client.post("/salon/nomina", data={"csrf": tok, "do": "approve", "staff": str(luz["id"]), "semana": nxt})
    with db.tx() as conn:
        assert not conn.execute(select(db.salon_payroll)).first()
    # a void with a reason: the Books entry is voided too
    client.post("/salon/nomina", data={"csrf": tok, "do": "void_advance", "id": str(conn_adv_id()), "why": "me equivoqué"})
    with db.tx() as conn:
        a = conn.execute(select(db.salon_advances)).mappings().one()
        e = conn.execute(select(db.book_entries).where(db.book_entries.c.id == a["book_entry_id"])).mappings().one()
    assert a["voided_at"] and e["voided_at"] and e["void_reason"] == "me equivoqué"


def conn_adv_id():
    with db.tx() as conn:
        return conn.execute(select(db.salon_advances.c.id)).scalar()


def test_visits_not_charged_and_no_shows_with_who_marked_them(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    early = _book(client, biz, nails, ana, hm="08:00", name="Llegó y no pagó", phone="9991110001")
    done = _book(client, biz, hair, luz, hm="08:00", name="Terminada sin cobrar", phone="9991110002")
    paid = _book(client, biz, hair, ana, hm="12:00", name="Sí pagó", phone="9991110003")
    gone = _book(client, biz, nails, luz, hm="15:00", name="No vino", phone="9991110004")
    assert len({early["id"], done["id"], paid["id"], gone["id"]}) == 4
    with db.tx() as conn:
        SA.arrived(conn, biz, early["id"])
        conn.execute(update(db.appointments).where(db.appointments.c.id == done["id"]).values(status="done"))
        for a in (early, done):                                   # both ended well over an hour ago
            conn.execute(update(db.appointments).where(db.appointments.c.id == a["id"]).values(
                starts_at=func.now() - timedelta(hours=3), ends_at=func.now() - timedelta(hours=2)))
    _charge(client, [{"kind": "service", "name": paid["title"], "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}], cita=paid["id"])
    tok = csrf(client, "/salon")
    client.post(f"/salon/cita/{gone['id']}", data={"csrf": tok, "do": "no_show"})
    with db.tx() as conn:
        un = PRL.uncharged(conn, biz, SA.today(biz))
        off = PRL.marked_off(conn, biz, SA.today(biz))
    assert sorted((u["client"], u["why"]) for u in un) == [("Llegó y no pagó", "here"), ("Terminada sin cobrar", "done")]
    assert [(o["client"], o["status"]) for o in off] == [("No vino", "no_show")] and off[0]["by"]
    page = client.get("/salon").text
    assert "Citas sin cobrar (2)" in page and "Llegó y no pagó" in page and "Marcadas «no vino»" in page


def test_terminal_total_against_card_and_close_takes_drawer_cash_out(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    _charge(client, [{"kind": "service", "name": "Cabello · Corte de dama", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 30000}], method="card")
    _charge(client, [{"kind": "service", "name": "Uñas · Manicure en gel", "staff_id": str(luz["id"]), "qty": 1, "unit_minor": 35000}], method="cash")
    d = SA.today(biz).isoformat()
    tok = csrf(client, f"/salon/caja/corte?d={d}")
    client.post("/salon/caja/terminal", data={"csrf": tok, "d": d, "terminal": "250"})
    with db.tx() as conn:
        cc = PRL.card_check(conn, biz, SA.today(biz))
    assert cc == {"register_minor": 30000, "terminal_minor": 25000, "gap_minor": -5000, "note": ""}
    assert "Terminal (Clip)" in client.get(f"/salon/caja/corte?d={d}").text
    # $100 advance from the drawer: the close expects 500 float + 350 cash − 100 = 750
    nt = csrf(client, "/salon/nomina")
    client.post("/salon/nomina", data={"csrf": nt, "do": "advance", "staff": str(ana["id"]), "amount": "100", "drawer": "1"})
    client.post("/salon/caja/corte", data={"csrf": tok, "d": d, "float": "500", "counted": "750"})
    with db.tx() as conn:
        pd = conn.execute(select(db.pos_days)).mappings().one()
    assert pd["expected_minor"] == 75000 and pd["counted_minor"] == 75000


def test_receipt_queued_for_the_client_and_whatsapp_tap_when_no_channel(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    ap = _book(client, biz, hair, ana, phone="9991234567")
    r = _charge(client, [{"kind": "service", "name": ap["title"], "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}], cita=ap["id"])
    assert "&co=" in r.headers["location"]
    _charge(client, [{"kind": "service", "name": "Uñas · Manicure en gel", "staff_id": str(luz["id"]), "qty": 1, "unit_minor": 35000}])
    with db.tx() as conn:
        rows = {r["status"] for r in conn.execute(select(db.salon_receipts)).mappings()}
    assert rows == {"pending", "none"}                         # the walk-in had no client: no receipt
    page = client.get(r.headers["location"]).text
    assert "Mandar recibo por WhatsApp" in page and "wa.me/52" in page
    sent = PRL.send_receipts(biz)
    with db.tx() as conn:
        st = [(x["status"], x["why"]) for x in conn.execute(select(db.salon_receipts).where(db.salon_receipts.c.contact_id.isnot(None))).mappings()]
        rc = PRL.receipts_day(conn, biz, SA.today(biz))
    assert sent == 0 and st[0][0] == "none" and st[0][1]
    assert rc == {"total": 2, "sent": 0, "not_sent": 2, "pending": 0}
    with db.tx() as conn:
        co = conn.execute(select(db.salon_checkouts).where(db.salon_checkouts.c.appointment_id == ap["id"])).mappings().one()
        sale = conn.execute(select(db.pos_sales).where(db.pos_sales.c.id == co["sale_id"])).mappings().one()
        txt = PRL.receipt_text(conn, biz, dict(co), dict(sale), "es")
    assert "Total: $400" in txt and "Ana" in txt and "/receipt/" in txt


def test_walkin_turn_order_goes_to_whoever_has_had_fewer(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    with db.tx() as conn:
        SF.clock(conn, biz, "t", ana["id"])
        SF.clock(conn, biz, "t", luz["id"])
        first = PRL.walkin_order(conn, biz)
    assert [w["name"] for w in first] == ["Ana López", "Luz Pérez"]
    _charge(client, [{"kind": "service", "name": "Cabello · Corte de dama", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 30000}])
    with db.tx() as conn:
        order = PRL.walkin_order(conn, biz)
    assert order[0]["name"] == "Luz Pérez" and order[1]["walkins"] == 1
    assert "Siguiente sin cita" in client.get("/salon/caja").text and "Luz Pérez" in client.get("/salon").text


def test_profit_is_sales_minus_every_expense_and_the_nightly_note_goes_once(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    _charge(client, [{"kind": "service", "name": "Cabello · Corte de dama", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 100000}])
    tok = csrf(client, "/salon/gastos")
    client.post("/salon/gastos", data={"csrf": tok, "category": "rent", "amount": "300", "description": "Renta local 25", "pay": "transferencia"})
    client.post("/salon/gastos", data={"csrf": tok, "category": "stock", "amount": "50", "pay": "efectivo", "drawer": "1"})
    nt = csrf(client, "/salon/nomina")
    client.post("/salon/nomina", data={"csrf": nt, "do": "advance", "staff": str(luz["id"]), "amount": "100"})
    t0 = SA.today(biz)
    with db.tx() as conn:
        p = PRL.profit(conn, biz, t0, t0)
    assert p["sales_minor"] == 100000 and p["expenses_minor"] == 45000 and p["profit_minor"] == 55000
    assert dict(p["by_cat"]) == {"rent": 30000, "stock": 5000, "staff": 10000}
    page = client.get("/salon/ganancias").text
    assert "Ganancia" in page and "Renta" in page
    # an advance's Books line can't be voided from Gastos (it belongs to Payroll)
    with db.tx() as conn:
        eid = conn.execute(select(db.salon_advances.c.book_entry_id)).scalar()
    client.post(f"/salon/gastos/{eid}/anular", data={"csrf": tok, "why": "x"})
    with db.tx() as conn:
        assert conn.execute(select(db.book_entries.c.voided_at).where(db.book_entries.c.id == eid)).scalar() is None
    with db.tx() as conn:
        txt = PRL.summary_text(conn, biz, t0, "es")
    assert "Ventas: $1,000" in txt and "Ana López" in txt and "falta anotar el total de la terminal" not in txt and "Caja: sin corte" in txt
    late = datetime.combine(t0, datetime.min.time(), SA.tz(biz)).replace(hour=21).astimezone(timezone.utc)
    s1 = PRL.round_(now=late)
    s2 = PRL.round_(now=late + timedelta(minutes=5))
    assert s1["summary"] == 1 and s2["summary"] == 0
    with db.tx() as conn:
        n = conn.execute(select(func.count()).select_from(db.assistant_actions).where(db.assistant_actions.c.kind == "notice")).scalar()
    assert n == 1


def test_stylist_clocks_in_writes_expenses_but_never_sees_pay_or_profit(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    tok = csrf(client, "/salon/ajustes")
    client.post("/salon/ajustes", data={"csrf": tok, "do": "login", "id": str(ana["id"]), "username": "ana", "password": "una-clave-de-ana"})
    with db.tx() as conn:
        email = conn.execute(select(db.users.c.email).where(db.users.c.email.like("ana@%"))).scalar()
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    s = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    st = re.search(r'name="csrf" value="([^"]+)"', s.get("/login").text).group(1)
    s.post("/login", data={"csrf": st, "email": email, "password": "una-clave-de-ana"})
    t = s.get("/salon").text
    assert 'href="/salon/turnos"' in t and 'href="/salon/gastos"' in t and 'href="/salon/nomina"' not in t and 'href="/salon/ganancias"' not in t
    tt = re.search(r'name="csrf" value="([^"]+)"', s.get("/salon/turnos").text).group(1)
    s.post("/salon/turnos/clock", data={"csrf": tt})
    with db.tx() as conn:
        e = conn.execute(select(db.clock_entries)).mappings().one()
    assert e["staff_id"] == ana["id"] and e["out_at"] is None
    assert "En turno desde" in s.get("/salon/turnos").text
    for page in ("/salon/nomina", "/salon/ganancias"):
        r = s.get(page, follow_redirects=False)
        assert r.status_code in (302, 303) and r.headers["location"] == "/salon", page
    gt = re.search(r'name="csrf" value="([^"]+)"', s.get("/salon/gastos").text).group(1)
    s.post("/salon/gastos", data={"csrf": gt, "category": "supplies", "amount": "80", "description": "Capas", "pay": "efectivo"})
    with db.tx() as conn:
        assert conn.execute(select(db.book_entries.c.amount_minor)).scalar() == 8000
    r = s.post("/salon/nomina", data={"csrf": gt, "do": "advance", "staff": str(ana["id"]), "amount": "999"}, follow_redirects=False)
    with db.tx() as conn:
        assert not conn.execute(select(db.salon_advances)).first()


def test_owner_sets_daily_pay_in_equipo(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    tok = csrf(client, "/salon/equipo")
    client.post("/salon/equipo", data={"csrf": tok, "do": "pay", "id": str(ana["id"]), "sv": "20", "pr": "0", "daily": "500"})
    with db.tx() as conn:
        assert PRL.daily_of(conn, biz["id"])[ana["id"]] == 50000
    assert "Sueldo por día" in client.get("/salon/equipo").text


def test_english_screens_have_no_spanish_labels(client):
    _on(client)
    tok = csrf(client, "/salon")
    client.post("/lang/en", data={"csrf": tok})
    for page, words in (("/salon/nomina", ("Payroll", "To pay")), ("/salon/turnos", ("Shifts",)), ("/salon/gastos", ("Expenses", "Add expense")),
                        ("/salon/ganancias", ("Profit",))):
        t = client.get(page).text
        for w in words:
            assert w in t, (page, w)
        for es in ("Nómina", "Gastos de hoy", "Ganancia ", "Anotar gasto", "Por aprobar", "Turnos"):
            assert es not in t, (page, es)


def test_a_shift_left_open_last_week_stays_flagged_on_turnos(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    with db.tx() as conn:
        conn.execute(db.clock_entries.insert().values(business_id=biz["id"], staff_id=ana["id"], source="self",
                                                      in_at=datetime.combine(PRL.monday(SA.today(biz)) - timedelta(days=1), datetime.min.time(),
                                                                             SA.tz(biz)).replace(hour=18)))
    t = client.get("/salon/turnos").text
    assert "Olvidó salir" in t and "Ana López" in t


def test_star_rating_link_on_the_receipt_once_per_visit_low_score_tells_the_owner_google_for_everyone(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    ap = _book(client, biz, hair, ana, phone="9991110009", name="Laura Pérez")
    _charge(client, [{"kind": "service", "name": ap["title"], "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000},
                     {"kind": "product", "item_id": str(oil["id"]), "staff_id": str(luz["id"]), "qty": 1}], cita=ap["id"])
    with db.tx() as conn:
        rt = dict(conn.execute(select(db.salon_ratings)).mappings().one())
        co = dict(conn.execute(select(db.salon_checkouts)).mappings().one())
        sale = dict(conn.execute(select(db.pos_sales)).mappings().one())
        txt = PRL.receipt_text(conn, biz, co, sale, "es")
    assert rt["staff_ids"] == [str(ana["id"])]                 # the product seller isn't rated for the visit
    assert f"/calificar/{rt['token']}" in txt and "¿Cómo nos fue?" in txt
    assert client.get("/calificar/nope").status_code == 404
    page = client.get(f"/calificar/{rt['token']}").text
    assert "¿Cómo nos fue?" in page and "Ana López" in page and "Google" not in page          # no review link saved yet
    tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    client.post(f"/calificar/{rt['token']}", data={"csrf": tok, "stars": "2", "comment": "Tardaron mucho"})
    client.post(f"/calificar/{rt['token']}", data={"csrf": tok, "stars": "5"})                 # once only
    with db.tx() as conn:
        r = dict(conn.execute(select(db.salon_ratings)).mappings().one())
    assert r["stars"] == 2 and r["comment"] == "Tardaron mucho" and r["rated_at"]
    assert PRL.alert_low(biz) == 1 and PRL.alert_low(biz) == 0
    with db.tx() as conn:
        note = conn.execute(select(db.assistant_actions.c.summary).where(db.assistant_actions.c.kind == "notice")).scalar()
    assert "⭐⭐ " in note and "Laura Pérez" in note and "Ana López" in note and "Tardaron mucho" in note
    # Google: shown to every rater once the salon has its link (never only to happy ones)
    with db.tx() as conn:
        conn.execute(update(db.businesses).values(review_url="https://search.google.com/local/writereview?placeid=X"))
    page = client.get(f"/calificar/{rt['token']}").text
    assert "Déjenos una reseña en Google" in page and "★★" in page
    g = client.get(f"/calificar/{rt['token']}/google", follow_redirects=False)
    assert g.status_code == 302 and g.headers["location"].startswith("https://search.google.com/")
    with db.tx() as conn:
        assert conn.execute(select(db.salon_ratings.c.google_at)).scalar()
        rs = PRL.ratings(conn, biz, SA.today(biz), SA.today(biz))
        txt = PRL.summary_text(conn, biz, SA.today(biz), "es")
    assert rs["avg"] == 2.0 and rs["people"][0]["name"] == "Ana López" and rs["google"] == 1
    assert "Calificaciones: 2.0 ⭐ (1) · ⚠️ 1 baja(s)" in txt
    rp = client.get("/salon/resenas").text
    assert "Calificaciones de clientes" in rp and "Tardaron mucho" in rp


def test_rating_page_is_off_where_payroll_is_off(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    ap = _book(client, biz, hair, ana, phone="9991110010")
    _charge(client, [{"kind": "service", "name": ap["title"], "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}], cita=ap["id"])
    with db.tx() as conn:
        t = conn.execute(select(db.salon_ratings.c.token)).scalar()
        conn.execute(update(db.businesses).values(features={"salon_admin": True}))
    assert client.get(f"/calificar/{t}").status_code == 404


from test_salonpay01 import TOKEN, mp  # noqa: E402,F401  (the fake Mercado Pago)


def test_pay_by_phone_waits_counts_nothing_until_paid_then_receipt_and_commission(client, mp):
    from valeria_one.services import salonpay as SP
    biz, nails, hair, ana, luz, oil = _on(client)
    assert "Pago con el celular" not in client.get("/salon/caja").text            # no Mercado Pago connected: not offered
    SP.connect(biz, "t", TOKEN)
    assert "Pago con el celular" in client.get("/salon/caja").text
    ap = _book(client, biz, hair, ana, phone="9991110011", name="Laura Pérez")
    r = _charge(client, [{"kind": "service", "name": ap["title"], "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}],
                method="link", cita=ap["id"])
    assert r.status_code == 303 and "&co=" in r.headers["location"]
    with db.tx() as conn:
        sale = dict(conn.execute(select(db.pos_sales)).mappings().one())
        co = dict(conn.execute(select(db.salon_checkouts)).mappings().one())
    assert sale["method"] == "link" and sale["status"] == "pending" and sale["payment_id"]
    page = client.get(r.headers["location"]).text
    assert "Esperando el pago del cliente" in page and "<svg" in page and "wa.me/52" in page and "mercadopago" in page
    assert "built-in method" not in page and ">Copiar<" in page
    assert client.get(f"/salon/caja/pago/{co['id']}").json() == {"status": "pending"}
    with db.tx() as conn:                                                          # waiting: no commission, no receipt, flagged
        e = next(p for p in SA.earnings(conn, biz, SA.today(biz), SA.today(biz)) if p["id"] == ana["id"])
        assert e["services_minor"] == 0
        assert [u["client"] for u in PRL.unpaid_phone(conn, biz)] == ["Laura Pérez"]
        assert "Cobros por celular sin pagar: 1" in PRL.summary_text(conn, biz, SA.today(biz), "es")
        assert PRL.uncharged(conn, biz, SA.today(biz)) == []                       # it was charged — just not paid yet
    PRL.send_receipts(biz)
    with db.tx() as conn:
        assert conn.execute(select(db.salon_receipts.c.status)).scalar() == "pending"
    assert "Cobros por celular sin pagar" in client.get("/salon").text
    # Mercado Pago says paid (the job reads it back): the sale is paid, she earns her commission, the receipt can go
    mp.results = [{"id": 900, "status": "approved", "external_reference": str(sale["payment_id"]), "transaction_amount": 400}]
    SP.sync(biz)
    assert client.get(f"/salon/caja/pago/{co['id']}").json() == {"status": "paid"}
    with db.tx() as conn:
        assert conn.execute(select(db.pos_sales.c.status)).scalar() == "paid"
        e = next(p for p in SA.earnings(conn, biz, SA.today(biz), SA.today(biz)) if p["id"] == ana["id"])
        assert e["services_minor"] == 40000 and PRL.unpaid_phone(conn, biz) == []
    PRL.send_receipts(biz)
    with db.tx() as conn:
        assert conn.execute(select(db.salon_receipts.c.status)).scalar() == "none"     # no channel in tests: counted as not sent
    assert "Pago con el celular" in client.get(f"/salon/caja/corte?d={SA.today(biz).isoformat()}").text


def test_owner_cancels_a_phone_payment_that_never_came_and_the_visit_can_be_charged_again(client, mp):
    from valeria_one.services import salonpay as SP
    biz, nails, hair, ana, luz, oil = _on(client)
    SP.connect(biz, "t", TOKEN)
    ap = _book(client, biz, hair, ana, phone="9991110012")
    _charge(client, [{"kind": "service", "name": ap["title"], "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}], method="link", cita=ap["id"])
    with db.tx() as conn:
        co = conn.execute(select(db.salon_checkouts.c.id)).scalar()
    tok = csrf(client, "/salon")
    client.post(f"/salon/caja/pago/{co}/cancelar", data={"csrf": tok, "why": ""})              # a reason is required
    with db.tx() as conn:
        assert conn.execute(select(db.pos_sales.c.status)).scalar() == "pending"
    client.post(f"/salon/caja/pago/{co}/cancelar", data={"csrf": tok, "why": "pagó en efectivo"})
    with db.tx() as conn:
        s = dict(conn.execute(select(db.pos_sales)).mappings().one())
        assert s["status"] == "void" and s["undo_reason"] == "pagó en efectivo"
        assert not conn.execute(select(db.salon_checkouts)).first()
    r = _charge(client, [{"kind": "service", "name": ap["title"], "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}], cita=ap["id"])
    with db.tx() as conn:
        assert [x["status"] for x in conn.execute(select(db.pos_sales).order_by(db.pos_sales.c.number)).mappings()] == ["void", "paid"]


def test_pay_by_phone_refused_where_payroll_is_off(client, mp):
    from valeria_one.services import salonpay as SP
    biz, nails, hair, ana, luz, oil = _salon(client)
    SP.connect(biz, "t", TOKEN)
    r = _charge(client, [{"kind": "service", "name": "Cabello · Corte de dama", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}], method="link")
    with db.tx() as conn:
        assert not conn.execute(select(db.pos_sales)).first()
    assert "Pago con el celular" not in client.get("/salon/caja").text


def test_red_flags_long_gap_with_no_sale_while_clocked_in_and_busy_percent(client):
    biz, nails, hair, ana, luz, oil = _on(client)
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=4)
    with db.tx() as conn:
        for m in (ana, luz):
            conn.execute(db.clock_entries.insert().values(business_id=biz["id"], staff_id=m["id"], in_at=start, source="self"))
    for i in range(4):                                         # Ana rings every hour; Luz rings nothing
        _charge(client, [{"kind": "service", "name": "Cabello · Corte de dama", "staff_id": str(ana["id"]), "qty": 1, "unit_minor": 40000}])
    with db.tx() as conn:
        ids = [r[0] for r in conn.execute(select(db.salon_checkouts.c.id).order_by(db.salon_checkouts.c.created_at))]
        for i, cid in enumerate(ids):
            conn.execute(update(db.salon_checkouts).where(db.salon_checkouts.c.id == cid).values(created_at=start + timedelta(minutes=30 + 60 * i)))
        gaps = PRL.gap_flags(conn, biz, SA.today(biz), now=now)
        prod = {p["name"]: p for p in PRL.productivity(conn, biz, SA.today(biz), now=now)}
        txt = PRL.summary_text(conn, biz, SA.today(biz), "es")
    assert [(g["name"], g["others"], g["open"]) for g in gaps] == [("Luz Pérez", 4, True)] and g_minutes(gaps[0]) >= 239
    assert prod["Ana López"]["n"] == 4 and prod["Ana López"]["busy"] == 100 and not prod["Ana López"]["flag"]     # 4 × 60 min in 4 h
    assert prod["Luz Pérez"]["n"] == 0 and prod["Luz Pérez"]["flag"]
    assert "🚩 Luz Pérez: 4 h" in txt and "el resto del equipo cobró 4" in txt and "ocupada 100 %" in txt
    page = client.get("/salon").text
    assert "Banderas rojas" in page and "Turno contra cobros" in page


def g_minutes(g):
    return g["minutes"]
