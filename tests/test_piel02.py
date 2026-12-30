"""piel02 (Tad 2026-12-30 «build it in valebelleza»): skin cards in the salon office — the «Piel» page (today's facial clients with
their skin tag, a skin type × problem × safety picker that shows the steps and products from the facial01 rules, a walk-in
facial that ends on the questionnaire on the same iPad), her card in the salon's own look with «done», and the tag on «Hoy»."""
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, update

from test_salon70 import _salon
from test_web import csrf
from valeria_one import db
from valeria_one.services import booking as BK
from valeria_one.services import facial as FA
from valeria_one.services import salon as SA

OILY_ACNE = {"skin_type_self": "oily", "concerns": ["acne"], "active_breakouts": "few", "reacts_to_products": "never",
             "visible_redness": "no", "skin_conditions": ["none"], "medications": ["none"], "recent_procedures": ["none"],
             "health": ["none"], "allergies": ["aspirin"], "pressure_pref": "medium", "massage_pref": "feet",
             "consent_health_data": "1", "consent_truthful": "1", "adult": "1"}


def _main(t):
    return t[t.index("<main"):]


def _on(client, facial=True):
    biz, nails, hair, ana, luz, oil = _salon(client)
    with db.tx() as conn:
        f = dict(conn.execute(select(db.businesses.c.features)).scalar() or {})
        conn.execute(update(db.businesses).values(features={**f, "facial_prep": facial}))
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
        svc = BK.add_service(conn, biz, "t", name="Faciales · Facial Signature", minutes=60, price_minor=70000)
    return biz, svc, ana


def _visit_today(biz, svc, staff, name="Mariana López", hours=1):
    tz = ZoneInfo(biz["timezone"])
    start = (datetime.now(tz) + timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)
    if start.date() != datetime.now(tz).date():
        start = datetime.now(tz).replace(second=0, microsecond=0)
    with db.tx() as conn:
        return SA.book(conn, biz, "t", service_id=svc["id"], start=start, staff_id=staff["id"], name=name, phone="9991234567")


def _answer(client, biz, ap, answers=OILY_ACNE):
    with db.tx() as conn:
        tok = FA.form_for(conn, biz, ap)["token"]
    r = client.post(f"/piel/{tok}?hl=es", data=answers)
    assert r.status_code in (200, 303), r.text[:300]
    return tok


def test_off_when_skin_cards_off(client):
    _on(client, facial=False)
    assert client.get("/salon/piel").status_code == 404
    assert 'href="/salon/piel"' not in client.get("/salon").text


def test_picker_oily_acne_steps_and_products(client):
    biz, svc, ana = _on(client)
    t = client.get("/salon").text
    assert 'href="/salon/piel"' in t and ">◐</span> Piel<" in t                     # in the salon menu
    page = _main(client.get("/salon/piel?skin=oily&c=acne").text)
    plan = FA.build_plan({"skin_type_self": "oily", "concerns": ["acne"], "active_breakouts": "few", "reacts_to_products": "never",
                          "visible_redness": "no", "skin_conditions": ["none"], "medications": ["none"], "recent_procedures": ["none"],
                          "health": ["none"], "allergies": ["none"]}, [])
    from valeria_one.web.facial import SLOT_NAMES, _nm
    for s in plan["steps"]:                                                     # the same 10 steps as the facial01 plan
        assert s["name"]["es"] in page, s["name"]["es"]
    for slot in ("serum_niacinamide", "mask_clay_sulfur_soothing", "cleanser_gel_foam", "moisturizer_gel_oilfree"):
        assert _nm(SLOT_NAMES, slot, "es") in page, slot
    assert FA.t("track.acne", "es") in page and 'id="sk-oily" value="oily" checked' in page and 'id="co-acne" value="acne" checked' in page


def test_picker_aspirin_no_salicylic(client):
    _on(client)
    page = _main(client.get("/salon/piel?skin=oily&c=acne&s=aspirin").text)
    assert "aspirina" in page.lower() and "fl change" in page and 'id="sf-aspirin" value="aspirin" checked' in page


def test_picker_sunburn_no_facial(client):
    _on(client)
    page = _main(client.get("/salon/piel?skin=dry&c=pigmentation&s=sunburn").text)
    assert "Hoy no se hace facial" in page and "fl block" in page
    clean = _main(client.get("/salon/piel?skin=dry&c=pigmentation").text)
    assert "Hoy no se hace facial" not in clean


def test_hoy_shows_skin_tag_and_card_link(client):
    biz, svc, ana = _on(client)
    ap = _visit_today(biz, svc, ana)
    t = _main(client.get("/salon").text)
    assert f'href="/salon/piel/{ap["id"]}"' in t and "Sin cuestionario" in t       # booked, not answered yet
    _answer(client, biz, ap)
    t = _main(client.get("/salon").text)
    assert f'href="/salon/piel/{ap["id"]}"' in t and FA.t("track.acne", "es") in t
    assert "Acné · Acné o granitos" not in t                                     # the problem that repeats the track is dropped
    p = _main(client.get("/salon/piel").text)
    assert "Mariana López" in p and f'href="/salon/piel/{ap["id"]}"' in p and FA.t("track.acne", "es") in p
    nails = _main(client.get("/salon").text)                                     # a nails visit gets no skin tag
    assert nails.count('href="/salon/piel/') == 1


def test_card_salon_look_and_done_saves(client):
    biz, svc, ana = _on(client)
    ap = _visit_today(biz, svc, ana)
    _answer(client, biz, ap)
    r = client.get(f"/salon/piel/{ap['id']}")
    assert r.status_code == 200
    assert 'class="side"' in r.text and "Italiana" in r.text and "Mariana López" in r.text   # the salon's own shell
    assert "aspirina" in r.text.lower() and FA.t("track.acne", "es") in r.text
    tok = csrf(client, f"/salon/piel/{ap['id']}")
    r = client.post(f"/salon/piel/{ap['id']}", data={"csrf": tok, "complete": "1", "notes": "Piel reaccionó bien", "weeks": "4"}, follow_redirects=False)
    assert r.status_code == 303
    with db.tx() as conn:
        row = conn.execute(select(db.prep_plans).where(db.prep_plans.c.appointment_id == ap["id"])).mappings().one()
    assert row["completed_at"] is not None and row["interval_weeks"] == 4
    assert "Piel reaccionó bien" in client.get(f"/salon/piel/{ap['id']}").text


def test_walkin_creates_visit_and_questionnaire(client):
    biz, svc, ana = _on(client)
    tok = csrf(client, "/salon/piel")
    r = client.post("/salon/piel/sincita", data={"csrf": tok, "name": "Lucía Ramos", "phone": "9990001111", "service": str(svc["id"])},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/piel/")
    with db.tx() as conn:
        ap = conn.execute(select(db.appointments).where(db.appointments.c.title == svc["name"])).mappings().one()
        name = conn.execute(select(db.contacts.c.name).where(db.contacts.c.id == ap["contact_id"])).scalar()
        form = conn.execute(select(db.skin_forms).where(db.skin_forms.c.appointment_id == ap["id"])).mappings().one()
    assert name == "Lucía Ramos" and r.headers["location"].split("?")[0] == f"/piel/{form['token']}"
    q = client.get(r.headers["location"])
    assert q.status_code == 200 and "¿Cómo describiría su piel?" in q.text
    assert "Lucía Ramos" in _main(client.get("/salon/piel").text)                     # her card waits in «Faciales de hoy»
    bad = client.post("/salon/piel/sincita", data={"csrf": tok, "name": "", "service": str(svc["id"])}, follow_redirects=False)
    assert bad.status_code == 303 and bad.headers["location"].endswith("#sincita")


def test_staff_can_open(client):
    from test_counter01 import _counter_on, _enter
    biz, ana, luz, ipad = _counter_on(client)
    with db.tx() as conn:
        f = dict(conn.execute(select(db.businesses.c.features)).scalar() or {})
        conn.execute(update(db.businesses).values(features={**f, "facial_prep": True}))
    assert _enter(ipad, ana, "1234").status_code == 303
    r = ipad.get("/salon/piel", follow_redirects=False)
    assert r.status_code == 200 and "Fichas de piel" in r.text
    assert 'href="/salon/piel"' in ipad.get("/salon/turnos").text                   # in her menu too


def test_english_has_no_spanish(client):
    biz, svc, ana = _on(client)
    ap = _visit_today(biz, svc, ana)
    _answer(client, biz, ap)
    tok = csrf(client, "/salon/piel")
    client.post("/lang/en", data={"csrf": tok})
    for path in ("/salon/piel?skin=oily&c=acne&s=aspirin", f"/salon/piel/{ap['id']}"):
        en = _main(client.get(path).text)
        assert ("Skin cards" in en or "Today" in en or "Mariana" in en), path
        text = re.sub(r"<[^>]+>", " ", en).replace("Mariana López", "").replace("Faciales · Facial Signature", "").replace("Facial Signature", "")
        left = [w for w in ("Fichas de piel", "Faciales de hoy", "Tipo de piel", "Seguridad", "Pasos", "Abrir ficha", "Sin cita", "Contestar",
                            "Grasa", "Acné", "Alergia") if w in text]
        assert not left, (path, left)
        assert not re.search(r"[¿¡]|ción\b|ñ", text), (path, re.findall(r".{20}(?:[¿¡]|ción\b|ñ).{20}", text)[:3])
    assert "Show protocol" in _main(client.get("/salon/piel").text) and "Walk-in facial" in _main(client.get("/salon/piel").text)


def test_deep_painful_acne_means_dermatologist_first(client):
    a = {"skin_type_self": "oily", "concerns": ["acne"], "active_breakouts": "cysts", "reacts_to_products": "never", "visible_redness": "no",
         "skin_conditions": ["none"], "medications": ["none"], "recent_procedures": ["none"], "health": ["none"], "allergies": ["none"]}
    p = FA.build_plan(a, [])                                    # the questionnaire's answer itself blocks (the client's own form too)
    assert any(f["level"] == "block" and "dermatólogo" in f["es"] and "dermatologist" in f["en"] for f in p["flags"])
    assert not any(f["level"] == "block" for f in FA.build_plan({**a, "active_breakouts": "few"}, [])["flags"])
    _on(client)
    page = _main(client.get("/salon/piel?skin=oily&c=acne&s=cysts").text)
    assert "Hoy no se hace facial" in page and "dermatólogo" in page and 'id="sf-cysts" value="cysts" checked' in page
