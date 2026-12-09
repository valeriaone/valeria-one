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
