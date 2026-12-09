"""facial01 (Tad 2026-12-09 «usm go build it in VO»): the treatment engine — the spec's acceptance cases A–K.

Pure function, no database: answers + catalog + rules -> plan.
"""
from datetime import date

import pytest

from valeria_one.services import Invalid
from valeria_one.services import facial as F

SLOTS = ["eye_makeup_remover", "cleansing_oil_balm", "cleanser_gel_foam", "cleanser_gentle_gel", "cleanser_cream_milk",
         "cleanser_gentle_ff", "toner_balancing", "toner_hydrating", "toner_soothing", "exfoliant_enzyme",
         "exfoliant_aha_lactic", "exfoliant_bha", "pre_extraction_antiseptic", "tonic_antiseptic", "tonic_soothing",
         "soothing_gel", "massage_cream_light_nc", "massage_cream_rich", "massage_cream_ff", "mask_clay",
         "mask_clay_sulfur_soothing", "mask_hydrating", "mask_brightening", "mask_soothing", "serum_niacinamide",
         "serum_hyaluronic", "serum_vitamin_c", "serum_peptides", "serum_soothing", "eye_cream", "eye_pads",
         "moisturizer_gel_oilfree", "moisturizer_lotion_light", "moisturizer_cream_light", "moisturizer_cream_rich",
         "moisturizer_barrier_ff", "spf_matte_oilfree", "spf_standard", "spf_moisturizing", "spf_mineral",
         "spf_mineral_oilfree", "lip_balm", "body_lotion", "gloves_nitrile"]
TAGS = {"exfoliant_bha": ["contains_salicylic"], "massage_cream_rich": ["contains_nuts"],
        "massage_cream_ff": ["fragrance_free"], "cleanser_gentle_ff": ["fragrance_free"],
        "moisturizer_barrier_ff": ["fragrance_free"], "spf_mineral": ["mineral_spf"],
        "spf_mineral_oilfree": ["mineral_spf"]}
CATALOG = [{"id": i, "name": s.replace("_", " ").title(), "brand": "Marca", "slots": [s], "tags": TAGS.get(s, [])}
           for i, s in enumerate(SLOTS)]
NONE = {"skin_conditions": ["none"], "medications": ["none"], "recent_procedures": ["none"], "health": ["none"],
        "allergies": ["none"], "visible_redness": "no", "reacts_to_products": "never", "active_breakouts": "none"}


def plan(focus=None, upgrades=(), catalog=CATALOG, **answers):
    return F.build_plan({**NONE, **answers}, catalog, focus=focus, upgrades=upgrades)


def st(p, n):
    return next(s for s in p["steps"] if s["n"] == n)


def slots(p, n):
    return [r["slot"] for r in st(p, n)["slots"]]


def codes(p, n):
    return [d["code"] for d in st(p, n)["do"]]


def fcodes(p, level=None):
    return [f["code"] for f in p["flags"] if level is None or f["level"] == level]


def test_A_oily_blackheads():
    p = plan(skin_type_self="oily", concerns=["blackheads_pores"])
    assert p["track"] == "oily" and p["flags"] == [] and p["status"] == "ok"
    assert slots(p, 3) == ["exfoliant_bha"]
    assert st(p, 4)["minutes"] == "8" and "do.steam_ozone_on" in codes(p, 4)
    assert st(p, 5)["minutes"] == "15" and "do.extract.full" in codes(p, 5)
    assert codes(p, 6) == ["do.hf"]
    assert slots(p, 8)[0] == "mask_clay"
    assert slots(p, 9)[0] == "serum_niacinamide"
    assert "moisturizer_gel_oilfree" in slots(p, 9) and "spf_matte_oilfree" in slots(p, 9)


def test_B_not_sure_tight_fine_lines():
    p = plan(skin_type_self="not_sure", midday_feel="tight_flaky", concerns=["fine_lines", "dryness"])
    assert p["track"] == "dry"
    assert slots(p, 3) == ["exfoliant_aha_lactic"]
    assert st(p, 4)["minutes"] == "5" and "do.steam_ozone_off" in codes(p, 4)
    assert "do.extract.minimal" in codes(p, 5)
    assert slots(p, 7) == ["massage_cream_rich"]
    assert slots(p, 8)[0] == "mask_hydrating"
    assert slots(p, 9)[0] == "serum_peptides"
    assert p["suggest"] == {"upgrade": "ampoule", "slot": "serum_hyaluronic", "concern": "dryness"}
    assert "moisturizer_cream_rich" in slots(p, 9) and "spf_moisturizing" in slots(p, 9)


def test_C_combination_pregnant():
    p = plan(skin_type_self="combination", health=["pregnant_breastfeeding"], concerns=["blackheads_pores"],
             upgrades=["led", "radiofrequency", "ultrasonic", "ampoule"])
    assert p["track"] == "combination" and p["status"] == "ok"
    assert "flag.pregnant_breastfeeding" in fcodes(p, "change")
    assert codes(p, 6) == ["do.cool"]
    assert "exfoliant_bha" not in slots(p, 3)
    assert "spf_mineral" in slots(p, 9)
    assert {u["key"]: u["allowed"] for u in p["upgrades"]} == {"led": False, "radiofrequency": False,
                                                               "ultrasonic": False, "ampoule": True}
    assert "almohada" in next(f["es"] for f in p["flags"] if f["code"] == "flag.pregnant_breastfeeding").lower()


def test_D_acne_isotretinoin():
    p = plan(skin_type_self="oily", active_breakouts="many_inflamed", medications=["isotretinoin_6m"], concerns=["acne"])
    assert p["track"] == "acne"
    assert st(p, 3)["action"] == "skip" and st(p, 5)["action"] == "skip"
    assert st(p, 3)["skip"]["code"] == "skip.isotretinoin"
    assert st(p, 4)["minutes"] == "3" and "do.steam_far" in codes(p, 4)
    assert slots(p, 8)[0] in ("mask_hydrating", "mask_soothing")
    assert "flag.isotretinoin_6m" in fcodes(p) and "hidratante" in p["flags"][0]["es"]
    assert p["interval_weeks"] == 6


def test_E_cold_sore_blocks():
    p = plan(skin_type_self="normal", skin_conditions=["cold_sore_now"])
    assert p["status"] == "needs_review"
    assert fcodes(p, "block") == ["flag.cold_sore_now"]


def test_F_sensitive_rosacea_nuts():
    p = plan(skin_type_self="sensitive", skin_conditions=["rosacea"], allergies=["nuts"], concerns=["redness"])
    assert p["track"] == "sensitive"
    assert "do.steam_far" in codes(p, 4) and st(p, 4)["minutes"] == "3"
    assert slots(p, 3) == ["exfoliant_enzyme"] and st(p, 3)["minutes"] == "3"
    assert "do.extract.minimal" in codes(p, 5)
    assert codes(p, 6) == ["do.cool"]
    assert slots(p, 7) == ["massage_cream_ff"] and st(p, 7)["slots"][0]["problem"] is None
    assert "do.pressure.light" in codes(p, 7)
    assert slots(p, 8)[0] == "mask_soothing"
    assert slots(p, 9)[0] == "serum_soothing"
    assert "moisturizer_barrier_ff" in slots(p, 9) and "spf_mineral" in slots(p, 9)
    for r in p["tray"]:                                       # no nut product anywhere on the tray
        assert not (r["product"] and "contains_nuts" in TAGS.get(r["slot"], []))


def test_G_no_questionnaire():
    p = F.build_plan(None, CATALOG)
    assert p["no_questionnaire"] and p["track"] == "normal"
    assert "flag.no_form" in fcodes(p)
    assert codes(p, 1) == ["do.no_form"]
    assert slots(p, 3) == ["exfoliant_enzyme"] and codes(p, 6) == ["do.cool"]
    assert "do.extract.minimal" in codes(p, 5) and "do.pressure.light" in codes(p, 7)


def test_H_focus_does_not_fit():
    p = plan(focus="limpieza_profunda", skin_type_self="sensitive", reacts_to_products="often")
    assert p["track"] == "sensitive"
    assert "do.extract.minimal" in codes(p, 5)
    assert slots(p, 9)[0] == "serum_niacinamide"
    assert slots(p, 8)[0] == "mask_soothing"
    assert p["mismatch"]["suggest"] == "calmante" and "Limpieza Profunda" in p["mismatch"]["es"]


def test_I_next_visit():
    n = F.next_visit(date(2027, 1, 10), 3)
    assert n["date"] == date(2027, 1, 31) and n["remind_at"] == date(2027, 1, 26)
    assert n["last_call_at"] == date(2027, 2, 7)


def test_J_event_too_close():
    with pytest.raises(Invalid):
        F.check_event_date(date(2027, 3, 1), date(2027, 3, 4))
    F.check_event_date(date(2027, 3, 1), date(2027, 3, 8))     # 7 days: fine


def test_K_exclusion_empties_a_slot():
    cat = [p for p in CATALOG if not p["slots"][0].startswith("massage_cream")]
    cat.append({"id": 99, "name": "Crema de almendra", "brand": "X", "slots": ["massage_cream_rich"], "tags": ["contains_nuts"]})
    p = plan(catalog=cat, skin_type_self="dry", allergies=["nuts"])
    r = st(p, 7)["slots"][0]
    assert r["product"] is None and r["problem"] == "excluded"
    assert F.t("slot.excluded", "en") == "No suitable product in catalog: choose manually"


# -------- the three protocol decisions (Tad 2026-12-09)
def test_led_blocked_for_pacemaker_and_implants():
    for h in ("pacemaker", "metal_implants_face", "epilepsy", "pregnant_breastfeeding"):
        p = plan(skin_type_self="normal", health=[h], upgrades=["led"])
        assert p["upgrades"][0]["allowed"] is False, h


def test_retinoids_enzyme_only_three_minutes():
    p = plan(skin_type_self="oily", medications=["retinoid_acids_5d"])
    assert slots(p, 3) == ["exfoliant_enzyme"] and st(p, 3)["minutes"] == "3"


def test_aspirin_allergy_no_bha():
    p = plan(skin_type_self="oily", allergies=["aspirin"])
    assert slots(p, 3) == ["exfoliant_enzyme"]


def test_fragrance_needs_fragrance_free_everywhere():
    p = plan(skin_type_self="sensitive", allergies=["fragrance"])
    assert st(p, 7)["slots"][0]["problem"] is None                 # massage_cream_ff is tagged fragrance_free
    assert st(p, 2)["slots"][0]["problem"] == "excluded"           # the eye makeup remover is not


def test_latex_adds_nitrile_gloves():
    p = plan(skin_type_self="normal", allergies=["latex"])
    assert "gloves_nitrile" in [r["slot"] for r in p["tray"]] and "gloves" not in p["supplies"]


def test_unmapped_slot_says_so():
    p = F.build_plan({**NONE, "skin_type_self": "oily"}, [])
    assert st(p, 2)["slots"][0]["problem"] == "none_mapped"


# ================================================================ through the database and the pages
import re                                                   # noqa: E402
from datetime import datetime, time, timedelta, timezone    # noqa: E402
from zoneinfo import ZoneInfo                               # noqa: E402

from sqlalchemy import select, update                       # noqa: E402

from _va import ALL_WEEK                                    # noqa: E402
from test_web import csrf, signup                           # noqa: E402
from valeria_one import db                                  # noqa: E402
from valeria_one.services import booking as BK              # noqa: E402

OILY = {"skin_type_self": "oily", "concerns": ["blackheads_pores"], "active_breakouts": "none", "reacts_to_products": "never",
        "visible_redness": "no", "skin_conditions": ["none"], "medications": ["none"], "recent_procedures": ["none"],
        "health": ["none"], "allergies": ["none"], "pressure_pref": "medium", "massage_pref": "feet",
        "consent_health_data": "1", "consent_truthful": "1", "adult": "1"}


def _spa(client):
    signup(client)
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses)).mappings().one())
    tok = csrf(client, "/app/facial")
    r = client.post("/app/facial/switch", data={"csrf": tok, "on": "1"}, follow_redirects=False)
    assert r.status_code == 303
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == biz["id"])).mappings().one())
        assert F.enabled(biz)
        biz = BK.save_settings(conn, biz, "t", enabled=True, slug="spa-prueba", hours=ALL_WEEK, notice_minutes=0, days_ahead=30)
        svc = BK.add_service(conn, biz, "t", name="Facial Signature", minutes=80, price_minor=70000)
    return biz, svc


def _book(biz, svc, days=2, hour=10, phone="9991234567"):
    tz = ZoneInfo(biz["timezone"])
    d = datetime.now(timezone.utc).astimezone(tz).date() + timedelta(days=days)
    with db.tx() as conn:
        return BK.book(conn, biz, service_id=svc["id"], starts_at=datetime.combine(d, time(hour), tz), name="Mariana López", phone=phone)


def test_booking_makes_the_link_and_the_answers_make_the_plan(client):
    biz, svc = _spa(client)
    res = _book(biz, svc)
    tok = res["skin_token"]
    r = client.get(f"/piel/{tok}")
    assert r.status_code == 200 and "¿Cómo describiría su piel?" in r.text and r.headers["x-robots-tag"] == "noindex"
    assert "How would you describe your skin?" in client.get(f"/piel/{tok}?hl=en").text
    r = client.post(f"/piel/{tok}?hl=es", data=OILY)                 # ?hl=en above is remembered; the page's form keeps ?hl
    assert r.status_code == 200 and "Grasa" in r.text and "cada 4 semanas" in r.text, r.text[:400]
    with db.tx() as conn:
        pp = conn.execute(select(db.prep_plans)).mappings().one()
        sf = conn.execute(select(db.skin_forms)).mappings().one()
    assert pp["plan"].startswith("enc:") and sf["answers"].startswith("enc:")       # sealed at rest
    assert "blackheads" not in pp["plan"] and pp["status"] == "ok" and pp["track"] == "oily"
    assert client.post(f"/piel/{tok}", data=OILY).status_code == 400                # single use
    # the owner's side
    r = client.get("/app/facial")
    assert r.status_code == 200 and "Facial Signature" in r.text and "Lista" in r.text
    r = client.get(f"/app/facial/{res['appointment']['id']}")
    assert r.status_code == 200 and "Grasa" in r.text and "Bandeja" in r.text and "Sin producto asignado" in r.text
    with db.tx() as conn:
        assert conn.execute(select(db.health_access.c.what)).scalars().all() == ["submit", "view_card"]


def test_a_block_holds_the_booking_never_cancels(client):
    biz, svc = _spa(client)
    res = _book(biz, svc)
    r = client.post(f"/piel/{res['skin_token']}", data={**OILY, "skin_conditions": ["cold_sore_now"]})
    assert r.status_code == 200 and "Su cita sigue apartada" in r.text and "Herpes" not in r.text
    with db.tx() as conn:
        assert conn.execute(select(db.prep_plans.c.status)).scalar() == "needs_review"
        assert conn.execute(select(db.appointments.c.status)).scalar() == "booked"
    r = client.get("/app/facial")
    assert "Revisar" in r.text


def test_missing_consent_or_answers_is_refused(client):
    biz, svc = _spa(client)
    tok = _book(biz, svc)["skin_token"]
    assert client.post(f"/piel/{tok}", data={**OILY, "consent_health_data": ""}).status_code == 400
    assert client.post(f"/piel/{tok}", data={k: v for k, v in OILY.items() if k != "health"}).status_code == 400
    assert client.get("/piel/not-a-real-token").status_code == 404


def test_products_map_to_the_plan_and_completing_sets_the_next_visit(client):
    biz, svc = _spa(client)
    tok = csrf(client, "/app/facial/products")
    r = client.post("/app/facial/products", data={"csrf": tok, "name": "Gel Purificante", "brand": "Marca X",
                                                    "slots": ["cleanser_gel_foam"], "tags": ["non_comedogenic"]}, follow_redirects=False)
    assert r.status_code == 303
    res = _book(biz, svc)
    client.post(f"/piel/{res['skin_token']}", data=OILY)
    aid = res["appointment"]["id"]
    r = client.get(f"/app/facial/{aid}")
    assert "Gel Purificante" in r.text
    tok = csrf(client, f"/app/facial/{aid}")
    client.post(f"/app/facial/{aid}", data={"csrf": tok, "tick": "cleanser_gel_foam"})
    r = client.post(f"/app/facial/{aid}", data={"csrf": tok, "complete": "1", "notes": "Zona T congestionada", "weeks": ""},
                    follow_redirects=False)
    assert r.status_code == 303
    with db.tx() as conn:
        pp = conn.execute(select(db.prep_plans)).mappings().one()
        ap = conn.execute(select(db.appointments)).mappings().one()
    assert pp["tray_done"] == ["cleanser_gel_foam"] and pp["visit_notes"].startswith("enc:")
    assert pp["next_date"] == ap["starts_at"].date() + timedelta(weeks=4) and ap["status"] == "done"


def test_switched_off_no_link_and_signed_out_no_cards(client):
    biz, svc = _spa(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(features={}))
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == biz["id"])).mappings().one())
    assert "skin_token" not in _book(biz, svc)
    client.cookies.clear()
    assert client.get("/app/facial", follow_redirects=False).headers["location"] == "/login"


def test_web_booking_page_offers_the_questionnaire(client):
    biz, svc = _spa(client)
    tz = ZoneInfo(biz["timezone"])
    d = datetime.now(timezone.utc).astimezone(tz).date() + timedelta(days=3)
    ptok = csrf(client, f"/b/spa-prueba/{svc['id']}")
    r = client.post(f"/b/spa-prueba/{svc['id']}", data={"csrf": ptok, "starts_at": datetime.combine(d, time(11), tz).isoformat(),
                                                       "name": "Rosa", "phone": "9991234567"})
    assert r.status_code == 200 and "Contestar mi cuestionario de piel" in r.text, r.text[:600]
    tok = re.search(r'href="/piel/([A-Za-z0-9_-]+)', r.text).group(1)
    assert client.get(f"/piel/{tok}").status_code == 200


# ================================================================ facial01b: around the visit
def _set_feats(biz, **kw):
    with db.tx() as conn:
        b = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == biz["id"])).mappings().one())
        feats = {**(b["features"] or {}), **kw}
        conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(features=feats))
        return dict(conn.execute(select(db.businesses).where(db.businesses.c.id == biz["id"])).mappings().one())


def _actions():
    with db.tx() as conn:
        return conn.execute(select(db.assistant_actions.c.summary)).scalars().all()


def test_reminders_then_the_owner_hears_3_hours_before(client):
    biz, svc = _spa(client)
    res = _book(biz, svc, days=2)
    now = datetime.now(timezone.utc)
    with db.tx() as conn:
        conn.execute(update(db.skin_forms).values(created_at=now - timedelta(hours=25)))
    F.round_(now=now)
    with db.tx() as conn:
        assert conn.execute(select(db.skin_forms.c.reminded)).scalar() == 1        # first reminder claimed
    F.round_(now=now)
    with db.tx() as conn:
        assert conn.execute(select(db.skin_forms.c.reminded)).scalar() == 1        # never twice
    st = res["appointment"]["starts_at"]
    F.round_(now=st - timedelta(hours=23))
    with db.tx() as conn:
        assert conn.execute(select(db.skin_forms.c.reminded)).scalar() == 2        # 24 h before
    F.round_(now=st - timedelta(hours=2))
    assert any("no contestó el cuestionario" in s or "did not answer" in s for s in _actions())
    F.round_(now=st - timedelta(hours=1))
    assert sum("no contestó" in s or "did not answer" in s for s in _actions()) == 1


def test_evening_summary_says_no_health_words(client):
    biz, svc = _spa(client)
    _set_feats(biz, facial_summary_hour=0)
    res = _book(biz, svc, days=1)
    client.post(f"/piel/{res['skin_token']}?hl=es", data={**OILY, "health": ["pregnant_breastfeeding"]})
    tz = ZoneInfo(biz["timezone"])
    day_before = res["appointment"]["starts_at"].astimezone(tz).date() - timedelta(days=1)
    F.round_(now=datetime.combine(day_before, time(20), tz))
    s = [x for x in _actions() if "Mañana" in x or "Tomorrow" in x]
    assert len(s) == 1 and "Mariana" in s[0] and "Grasa" in s[0] and "mbarazo" not in s[0]
    F.round_(now=datetime.combine(day_before, time(21), tz))
    assert len([x for x in _actions() if "Mañana" in x or "Tomorrow" in x]) == 1


def test_aftercare_once_and_rebook_only_with_consent(client):
    biz, svc = _spa(client)
    res = _book(biz, svc)
    client.post(f"/piel/{res['skin_token']}?hl=es", data=OILY)
    aid = res["appointment"]["id"]
    with db.tx() as conn:
        F.complete(conn, biz, aid, notes="ok")
    F.round_()
    with db.tx() as conn:
        pp = conn.execute(select(db.prep_plans)).mappings().one()
    assert pp["aftercare_at"] is not None
    nd = pp["next_date"]
    F.round_(now=datetime.combine(nd - timedelta(days=5), time(12), timezone.utc))
    with db.tx() as conn:
        assert conn.execute(select(db.prep_plans.c.rebook_n)).scalar() == 2          # no marketing consent: stopped, nothing sent


def test_packages_use_one_session_per_visit(client):
    biz, svc = _spa(client)
    res = _book(biz, svc)
    aid = res["appointment"]["id"]
    tok = csrf(client, f"/app/facial/{aid}")
    client.post(f"/app/facial/{aid}", data={"csrf": tok, "sell": "1", "pname": "Paquete Mantenimiento", "sessions": "3"})
    with db.tx() as conn:
        pk = conn.execute(select(db.facial_packages)).mappings().one()
    r = client.get(f"/app/facial/{aid}")
    assert "quedan 3 de 3" in r.text
    for _ in range(2):                                        # saving the visit twice uses ONE session
        client.post(f"/app/facial/{aid}", data={"csrf": tok, "complete": "1", "notes": "", "weeks": "", "package": str(pk["id"])})
    with db.tx() as conn:
        assert conn.execute(select(db.facial_packages.c.sessions_used)).scalar() == 1
    assert "quedan 2 de 3" in client.get(f"/app/facial/{aid}").text


def test_arco_export_and_erase(client):
    biz, svc = _spa(client)
    res = _book(biz, svc)
    client.post(f"/piel/{res['skin_token']}?hl=es", data=OILY)
    cid = res["contact"]["id"]
    r = client.get(f"/app/facial/export/{cid}")
    assert r.status_code == 200 and r.json()["questionnaires"][0]["answers"]["skin_type_self"] == "oily"
    tok = csrf(client, f"/app/facial/{res['appointment']['id']}")
    client.post(f"/app/facial/{res['appointment']['id']}", data={"csrf": tok, "erase": "1"})
    with db.tx() as conn:
        assert conn.execute(select(db.skin_forms)).first() is None and conn.execute(select(db.prep_plans)).first() is None
        assert conn.execute(select(db.appointments)).first() is not None
        assert {"export", "erase"} <= set(conn.execute(select(db.health_access.c.what)).scalars())


def test_retention_erases_old_clients_only(client):
    biz, svc = _spa(client)
    old = _book(biz, svc, days=2)
    client.post(f"/piel/{old['skin_token']}?hl=es", data=OILY)
    biz = _set_feats(biz, facial_retention_years=1)
    F.round_(now=datetime.now(timezone.utc) + timedelta(days=200))
    with db.tx() as conn:
        assert conn.execute(select(db.skin_forms)).first() is not None                # within a year: kept
    F.round_(now=datetime.now(timezone.utc) + timedelta(days=400))
    with db.tx() as conn:
        assert conn.execute(select(db.skin_forms)).first() is None                    # no visit in a year: erased
        assert "retention" in set(conn.execute(select(db.health_access.c.what)).scalars())


def test_minor_needs_a_guardian_and_event_date_is_checked(client):
    biz, svc = _spa(client)
    with db.tx() as conn:
        ev = BK.add_service(conn, biz, "t", name="Facial Novias y Eventos", minutes=80, price_minor=70000)
    res = _book(biz, ev)
    no_adult = {k: v for k, v in OILY.items()}
    no_adult.pop("adult")
    assert client.post(f"/piel/{res['skin_token']}?hl=es", data=no_adult).status_code == 400
    appt_day = res["appointment"]["starts_at"].astimezone(ZoneInfo(biz["timezone"])).date()
    r = client.get(f"/piel/{res['skin_token']}?hl=es")
    assert "¿Cuándo es su evento?" in r.text and "¿Qué quiere que trabajemos?" in r.text
    r = client.post(f"/piel/{res['skin_token']}?hl=es", data={**no_adult, "guardian_name": "Rosa López", "guardian_phone": "9990001111",
                                                               "guardian_ok": "1", "event_date": (appt_day + timedelta(days=3)).isoformat(),
                                                               "focus": "luminosidad"})
    assert r.status_code == 200
    card = client.get(f"/app/facial/{res['appointment']['id']}").text
    assert "Menor de edad" in card and "Rosa López" in card and "a 3 días" in card


def test_returning_client_starts_from_her_last_answers(client):
    biz, svc = _spa(client)
    first = _book(biz, svc, days=2)
    client.post(f"/piel/{first['skin_token']}?hl=es", data=OILY)
    second = _book(biz, svc, days=5)
    r = client.get(f"/piel/{second['skin_token']}?hl=es")
    assert "Qué gusto verla de nuevo" in r.text and 'value="oily" checked' in r.text


def test_extras_take_their_time_in_the_calendar(client):
    biz, svc = _spa(client)
    res = _book(biz, svc, days=2, hour=10)
    end0 = res["appointment"]["ends_at"]
    r = client.post(f"/piel/{res['skin_token']}?hl=es", data={**OILY, "upgrades": ["ampoule", "long_massage"]})
    assert r.status_code == 200
    with db.tx() as conn:
        a = conn.execute(select(db.appointments).where(db.appointments.c.id == res["appointment"]["id"])).mappings().one()
    assert a["ends_at"] == end0 + timedelta(minutes=20) and a["sequence"] == res["appointment"]["sequence"] + 1
    assert "20 min más" in client.get(f"/app/facial/{a['id']}").text
    # a blocked extra takes no time; a taken next slot keeps the time and warns
    tz = ZoneInfo(biz["timezone"])
    d = datetime.now(timezone.utc).astimezone(tz).date() + timedelta(days=3)
    with db.tx() as conn:
        res2 = BK.book(conn, biz, service_id=svc["id"], starts_at=datetime.combine(d, time(10), tz), name="Ana", phone="9991112233")
        BK.book(conn, biz, service_id=svc["id"], starts_at=datetime.combine(d, time(11, 30), tz), name="Luz", phone="9994445566")
    end2 = res2["appointment"]["ends_at"]
    client.post(f"/piel/{res2['skin_token']}?hl=es", data={**OILY, "upgrades": ["radiofrequency"], "health": ["pacemaker"]})
    with db.tx() as conn:
        assert conn.execute(select(db.appointments.c.ends_at).where(db.appointments.c.id == res2["appointment"]["id"])).scalar() == end2
    res3 = _book(biz, svc, days=4, hour=10)
    with db.tx() as conn:
        BK.book(conn, biz, service_id=svc["id"], starts_at=datetime.combine(d + timedelta(days=1), time(11, 30), tz), name="Sol",
                phone="9997778899")
    client.post(f"/piel/{res3['skin_token']}?hl=es", data={**OILY, "upgrades": ["long_massage"]})
    with db.tx() as conn:
        assert conn.execute(select(db.appointments.c.ends_at).where(db.appointments.c.id == res3["appointment"]["id"])).scalar() \
            == res3["appointment"]["ends_at"]
    card = client.get(f"/app/facial/{res3['appointment']['id']}").text
    assert "la siguiente cita ya está ocupada" in card


def test_only_facials_get_the_questionnaire_in_a_full_salon(client):
    biz, svc = _spa(client)
    with db.tx() as conn:
        nails = BK.add_service(conn, biz, "t", name="Manicure en gel", minutes=60, price_minor=35000)
    res = _book(biz, nails, days=2, hour=12)
    assert "skin_token" not in res
    with db.tx() as conn:
        assert conn.execute(select(db.skin_forms)).first() is None
    assert "Manicure en gel" not in client.get("/app/facial").text
    assert "skin_token" in _book(biz, svc, days=3)                           # «Facial Signature» still does
    assert F.is_facial("Hydrafacial") and F.is_facial("Limpieza profunda") and not F.is_facial("Extensiones de pestañas")


def test_at_its_own_address_the_client_never_sees_ours(client):
    from valeria_one.web import studio as WS
    biz, svc = _spa(client)
    with db.tx() as conn:
        conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(studio_host="salon.example.test"))
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == biz["id"])).mappings().one())
    WS._hosts["at"] = 0
    assert F.base_url(biz) == "https://salon.example.test" and F._booking_link(biz).startswith("https://salon.example.test/b/")
    tok = _book(biz, svc)["skin_token"]
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    own = TestClient(app, raise_server_exceptions=False, base_url="https://salon.example.test")
    r = own.get(f"/piel/{tok}?hl=es", follow_redirects=False)
    assert r.status_code == 200 and "¿Cómo describiría su piel?" in r.text      # served on her address, not sent to ours
