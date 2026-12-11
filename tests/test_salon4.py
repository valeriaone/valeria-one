"""salon4 (Tad 2026-12-11 «usm go build the 4 anyway»): patch test, a domicilio, bridal/event trial, a day's waiting list."""
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select, update

from test_salon70 import _at, _salon
from test_web import csrf
from valeria_one import db
from valeria_one.services import booking as BK
from valeria_one.services import contracts as K
from valeria_one.services import salon as SA
from valeria_one.services import salonplus as SP4
from valeria_one.services import staff as SF


def _flags(client, svc, **flags):
    tok = csrf(client, "/salon/servicios")
    name = svc["name"].split(" · ")
    data = {"csrf": tok, "id": str(svc["id"]), "category": name[0], "name": name[-1], "minutes": str(svc["minutes"]),
            "price": "350", "active": "1", **{k: "1" for k, v in flags.items() if v}}
    assert client.post("/salon/servicios", data=data, follow_redirects=False).status_code == 303


def _sent(monkeypatch):
    out = []
    monkeypatch.setattr(K, "_deliver", lambda biz, actor, cid, body, **kw: (out.append((actor, cid, body)) or ("whatsapp", None)))
    return out


def _book(client, biz, svc, staff, when, name, **extra):
    tok = csrf(client, f"/salon/agenda?d={when.date().isoformat()}")
    return client.post("/salon/agenda", data={"csrf": tok, "day": when.date().isoformat(), "hm": when.strftime("%H:%M"),
                                              "staff": str(staff["id"]) if staff else "", "service": str(svc["id"]),
                                              "name": name, "phone": "9991234567", **extra}, follow_redirects=False)


def _appt(name):
    with db.tx() as conn:
        r = conn.execute(select(db.appointments).join(db.contacts, db.contacts.c.id == db.appointments.c.contact_id)
                         .where(db.contacts.c.name == name).order_by(db.appointments.c.created_at.desc())).mappings().first()
    return dict(r) if r else None


def test_patch_test_is_asked_once_shown_until_done_and_a_reaction_warns(client, monkeypatch):
    biz, nails, hair, ana, luz, oil = _salon(client)
    _flags(client, hair, patch_test=True)
    assert "Pide prueba de alergia 48 h antes" in client.get("/salon/servicios").text
    _book(client, biz, hair, ana, _at(biz, 4, 11), "Mariana Ruiz")
    ap = _appt("Mariana Ruiz")
    hoy = client.get("/salon").text
    assert "Pendientes" in hoy and "Falta la prueba de alergia (48 h antes)" in hoy and f"/salon/clienta/{ap['contact_id']}#pruebas" in hoy
    sent = _sent(monkeypatch)
    SP4.round_()
    SP4.round_()                                                # asked ONCE
    asks = [s for s in sent if s[0] == "patch_test"]
    assert len(asks) == 1 and "prueba de alergia al menos 48 horas antes" in asks[0][2] and "Hola Mariana" in asks[0][2]
    # nails don't need one — never asked, never shown
    _book(client, biz, nails, luz, _at(biz, 4, 11), "Sofía Paz")
    SP4.round_()
    assert len([s for s in sent if s[0] == "patch_test"]) == 1
    # the test done today, no reaction → covered (the visit is 4 days away)
    cid = ap["contact_id"]
    tok = csrf(client, f"/salon/clienta/{cid}")
    client.post(f"/salon/clienta/{cid}", data={"csrf": tok, "do": "patch", "done_on": SA.today(biz).isoformat(), "result": "ok",
                                               "product": "Tinte Igora 7.1"})
    rec = client.get(f"/salon/clienta/{cid}").text
    assert "Pruebas de alergia" in rec and "Tinte Igora 7.1" in rec and "Sin reacción" in rec
    assert "Falta la prueba de alergia" not in client.get("/salon").text
    with db.tx() as conn:
        assert SP4.patch_state(conn, biz, cid, ap["starts_at"]) == "ok"
        # done today does NOT cover a visit tomorrow (48 h)
        assert SP4.patch_state(conn, biz, cid, _at(biz, 1, 11)) == "too_late"
    # a test in the future or a made-up result is refused
    client.post(f"/salon/clienta/{cid}", data={"csrf": tok, "do": "patch", "done_on": (SA.today(biz) + timedelta(days=2)).isoformat(),
                                               "result": "ok"})
    client.post(f"/salon/clienta/{cid}", data={"csrf": tok, "do": "patch", "done_on": SA.today(biz).isoformat(), "result": "maybe"})
    with db.tx() as conn:
        assert len(SP4.patch_tests(conn, biz["id"], cid)) == 1
    # a reaction warns on her visit
    client.post(f"/salon/clienta/{cid}", data={"csrf": tok, "do": "patch", "done_on": SA.today(biz).isoformat(), "result": "reaccion",
                                               "product": "Adhesivo"})
    assert "Reaccionó a una prueba de alergia: revise antes de aplicar" in client.get("/salon").text
    d = ap["starts_at"].astimezone(SA.tz(biz)).date().isoformat()
    assert "⚠️" in client.get(f"/salon/agenda?d={d}").text


def test_patch_booked_too_late_says_so_and_is_not_asked(client, monkeypatch):
    biz, nails, hair, ana, luz, oil = _salon(client)
    _flags(client, hair, patch_test=True)
    _book(client, biz, hair, ana, _at(biz, 1, 11), "Lucía Mena")
    sent = _sent(monkeypatch)
    SP4.round_()
    assert not [s for s in sent if s[0] == "patch_test"]
    assert "Sin prueba de alergia y ya no da tiempo para 48 h" in client.get("/salon").text


def test_a_home_visit_keeps_the_address_blocks_the_travel_and_charges_it(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    _flags(client, hair, home=True)
    when = _at(biz, 2, 12)
    d = when.date().isoformat()
    page = client.get(f"/salon/agenda?d={d}").text
    assert "A domicilio" in page and str(hair["id"]) in page.split("var HOMES=")[1][:200]
    # no address → refused, nothing booked
    _book(client, biz, hair, ana, when, "Novia Uno", home="1", address="  ", travel="150", travel_minutes="30")
    assert not _appt("Novia Uno")
    _book(client, biz, hair, ana, when, "Novia Uno", home="1", address="Calle 60 #491, Centro, Mérida", travel="150", travel_minutes="30")
    ap = _appt("Novia Uno")
    assert ap and ap["location"] == "Calle 60 #491, Centro, Mérida"
    with db.tx() as conn:
        ex = SP4.extras(conn, [ap["id"]])[ap["id"]]
        offs = SF.time_off(conn, biz["id"], staff_id=ana["id"])
    assert ex["travel_minor"] == 15000 and ex["travel_minutes"] == 30 and len(ex["travel_blocks"]) == 2
    assert sorted((o["starts_at"], o["ends_at"]) for o in offs) == [(when - timedelta(minutes=30), when),
                                                                     (when + timedelta(minutes=60), when + timedelta(minutes=90))]
    # the booking page no longer offers Ana on the way there
    with db.tx() as conn:
        left, _ = BK.spots(conn, biz, hair["id"], when.date(), staff=ana["id"])
    assert when - timedelta(minutes=30) not in left and when + timedelta(minutes=60) not in left
    # Hoy (that day) shows it with a map link; the register adds «Traslado», with no stylist (no commission)
    hoy = client.get(f"/salon?d={d}").text
    assert "Calle 60 #491" in hoy and "google.com/maps" in hoy
    with db.tx() as conn:
        draft = SA.checkout_draft(conn, biz, ap["id"])
    assert draft["lines"][-1] == {"kind": "service", "name": "Traslado · Travel", "staff_id": "", "qty": 1, "unit_minor": 15000}
    # moved: the travel moves with it
    tok = csrf(client, f"/salon/agenda?d={d}")
    r = client.post("/salon/agenda/mover", data={"csrf": tok, "id": str(ap["id"]), "day": d, "hm": "15:00", "staff": str(ana["id"])})
    assert r.json()["ok"]
    with db.tx() as conn:
        offs = SF.time_off(conn, biz["id"], staff_id=ana["id"])
    w2 = when.replace(hour=15)
    assert sorted((o["starts_at"], o["ends_at"]) for o in offs) == [(w2 - timedelta(minutes=30), w2),
                                                                     (w2 + timedelta(minutes=60), w2 + timedelta(minutes=90))]
    # cancelled → the travel time is free again
    client.post(f"/salon/cita/{ap['id']}", data={"csrf": tok, "do": "cancel"})
    with db.tx() as conn:
        assert SF.time_off(conn, biz["id"], staff_id=ana["id"]) == []


def test_a_home_visit_is_refused_when_the_stylist_has_no_time_to_travel(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    _flags(client, hair, home=True)
    _book(client, biz, nails, ana, _at(biz, 2, 11), "Antes")              # Ana busy 11–12
    r = _book(client, biz, hair, ana, _at(biz, 2, 12), "Novia Dos", home="1", address="Montejo 300", travel="100", travel_minutes="30")
    assert r.status_code == 303 and not _appt("Novia Dos")
    with db.tx() as conn:
        assert SF.time_off(conn, biz["id"], staff_id=ana["id"]) == []


def test_travel_of_a_visit_cancelled_elsewhere_is_freed_by_the_job(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    _flags(client, hair, home=True)
    _book(client, biz, hair, ana, _at(biz, 3, 12), "Clienta WA", home="1", address="Altabrisa", travel="80", travel_minutes="20")
    ap = _appt("Clienta WA")
    with db.tx() as conn:                                      # she cancelled on WhatsApp (not through the salon screen)
        conn.execute(update(db.appointments).where(db.appointments.c.id == ap["id"]).values(status="cancelled"))
    assert SP4.round_()["travel_freed"] == 1
    with db.tx() as conn:
        assert SF.time_off(conn, biz["id"], staff_id=ana["id"]) == []


def test_an_event_service_asks_for_its_trial_until_one_is_booked_before_it(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with db.tx() as conn:
        bride = BK.add_service(conn, biz, "t", name="Maquillaje · Novia", minutes=90, price_minor=250000)
    _flags(client, bride, trial=True)
    _book(client, biz, bride, luz, _at(biz, 20, 9), "Andrea Novia")
    ev = _appt("Andrea Novia")
    hoy = client.get("/salon").text
    assert "Falta agendar la prueba antes del evento" in hoy and f"/salon/agenda?prueba={ev['id']}" in hoy
    page = client.get(f"/salon/agenda?prueba={ev['id']}&d={_at(biz, 10, 9).date().isoformat()}").text
    assert 'value="Andrea Novia"' in page and f'name="trial_of" id="f-trial" value="{ev["id"]}"' in page
    # a «trial» after the event is refused
    _book(client, biz, bride, luz, _at(biz, 21, 9), "", trial_of=str(ev["id"]))
    with db.tx() as conn:
        n = conn.execute(select(db.salon_visit_extras).where(db.salon_visit_extras.c.trial_of == ev["id"])).all()
    assert not n
    _book(client, biz, bride, luz, _at(biz, 10, 9), "", trial_of=str(ev["id"]))
    with db.tx() as conn:
        n = conn.execute(select(db.salon_visit_extras).where(db.salon_visit_extras.c.trial_of == ev["id"])).all()
        p = SP4.pending(conn, biz)
    assert len(n) == 1 and not p["trial"]
    assert "Falta agendar la prueba" not in client.get("/salon").text


def test_the_waiting_list_tells_the_first_one_when_her_day_opens(client, monkeypatch):
    biz, nails, hair, ana, luz, oil = _salon(client)
    day = _at(biz, 3, 9)
    with db.tx() as conn:                                      # Ana is off all that day
        off = SF.add_time_off(conn, biz, "t", ana["id"], day.replace(hour=0), day.replace(hour=23, minute=59), "Vacaciones")
    # from her own booking page
    page = client.get(f"/b/vale-t/{nails['id']}?p={ana['id']}").text
    assert "Le avisamos si se abre" in page
    tok = csrf(client, f"/b/vale-t/{nails['id']}")
    r = client.post(f"/b/vale-t/{nails['id']}/espera", data={"csrf": tok, "day": day.date().isoformat(), "staff": str(ana["id"]),
                                                              "part": "manana", "name": "Paola Díaz", "phone": "9997654321"})
    assert r.status_code == 200 and "está en la lista de espera" in r.text
    # from the salon, a second one, same day
    tok = csrf(client, f"/salon/agenda?d={day.date().isoformat()}")
    client.post("/salon/agenda", data={"csrf": tok, "do": "wait", "day": day.date().isoformat(), "service": str(nails["id"]),
                                       "staff": str(ana["id"]), "name": "Rosa Gil", "phone": "9991112233", "part": ""})
    ag = client.get(f"/salon/agenda?d={day.date().isoformat()}").text
    assert "Paola Díaz" in ag and "Rosa Gil" in ag and "Lista de espera" in ag
    assert "Paola Díaz" in client.get("/salon").text           # on Pendientes too
    sent = _sent(monkeypatch)
    SP4.round_()
    assert not [s for s in sent if s[0] == "waitlist"]          # still no room
    with db.tx() as conn:                                      # Ana comes back that day
        conn.execute(db.staff_time_off.delete().where(db.staff_time_off.c.id == off["id"]))
    SP4.round_()
    SP4.round_()
    told = [s for s in sent if s[0] == "waitlist"]
    assert len(told) == 1 and "Paola" in told[0][2] and f"/b/vale-t/{nails['id']}?d={day.date().isoformat()}&p={ana['id']}" in told[0][2]
    with db.tx() as conn:
        st = {r.client: r.status for r in conn.execute(select(db.salon_waitlist.c.status, db.contacts.c.name.label("client"))
                                                       .join(db.contacts, db.contacts.c.id == db.salon_waitlist.c.contact_id))}
    assert st == {"Paola Díaz": "told", "Rosa Gil": "waiting"}
    # 30 minutes later, still open → the next one
    SP4.round_(now=datetime.now(timezone.utc) + timedelta(minutes=31))
    assert len([s for s in sent if s[0] == "waitlist"]) == 2
    assert "Avisada" in client.get(f"/salon/agenda?d={day.date().isoformat()}").text


def test_waiting_list_without_a_channel_says_call_her_and_removing_works(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    d = _at(biz, 2, 10).date()
    with db.tx() as conn:
        e = SP4.join(conn, biz, "t", service_id=nails["id"], day=d, name="Sin Canal", phone="9990001122")
    SP4.round_()                                                # room, but no WhatsApp connected
    assert "No se pudo avisar — llámele" in client.get(f"/salon/agenda?d={d.isoformat()}").text
    tok = csrf(client, f"/salon/agenda?d={d.isoformat()}")
    client.post("/salon/agenda", data={"csrf": tok, "do": "wait_remove", "id": str(e["id"]), "day": d.isoformat()})
    assert "Sin Canal" not in client.get(f"/salon/agenda?d={d.isoformat()}").text
    with db.tx() as conn:                                      # a day in the past or a bad phone is refused
        for bad in ({"day": date(2020, 1, 1), "phone": "9990001122"}, {"day": d, "phone": "12"}):
            try:
                SP4.join(conn, biz, "t", service_id=nails["id"], name="X", **bad)
                raise AssertionError("accepted")
            except Exception as ex:                             # noqa: BLE001
                assert type(ex).__name__ == "Invalid"


def test_public_waiting_list_only_for_salons(client):
    biz, nails, hair, ana, luz, oil = _salon(client, on=False)
    assert "Le avisamos si se abre" not in client.get(f"/b/vale-t/{nails['id']}").text
    tok = csrf(client, f"/b/vale-t/{nails['id']}")
    r = client.post(f"/b/vale-t/{nails['id']}/espera", data={"csrf": tok, "day": _at(biz, 2, 9).date().isoformat(),
                                                              "name": "X", "phone": "9990001122"})
    assert r.status_code == 404
