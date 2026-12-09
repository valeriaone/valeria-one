"""Facial prep (facial01, v0.68): skin questionnaire -> treatment plan for the Signature facial protocol.

A facial spa's client answers a short skin questionnaire before the visit. `build_plan` turns the answers into:
* a skin profile — the treatment track (oily, combination, normal, dry, sensitive, acne) and the main concerns;
* health flags — BLOCK (don't treat as booked: the booking waits for the owner, never auto-cancelled), CHANGE (steps
  changed or skipped, applied automatically) and INFO (shown on the prep card);
* the 10 protocol steps with the product the owner stocks for each step;
* the tray: every product and supply to set out before the client walks in.

It is a pure function: answers + the owner's product catalog + the rules (packs/facial/rules.json, versioned) in,
a plan out. Nothing here touches the database, so every rule is tested on its own (tests/test_facial01.py, the
spec's cases A–K). Flags are applied AFTER the track table, so health always wins over the skin type and the focus.

Products carry tags: fragrance_free, contains_nuts, contains_salicylic, non_comedogenic, mineral_spf, pregnancy_safe.
An exclusion that leaves a step with no product says so ("No suitable product: choose manually") — it never falls
back to an excluded product.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

from . import Invalid

RULES_FILE = Path(__file__).resolve().parent.parent / "packs" / "facial" / "rules.json"
TRACKS = ("oily", "combination", "normal", "dry", "sensitive", "acne")
CONCERNS = ("blackheads_pores", "acne", "dryness", "dullness", "pigmentation", "fine_lines", "redness")
BLOCKS = ("cold_sore_now", "infection_wound", "sunburn", "peel_laser_microneedling")
ELECTRIC = ("pregnant_breastfeeding", "pacemaker", "metal_implants_face", "epilepsy")

# What the prep card says, ES + EN (other languages fall back to English).
T = {
    "track.oily": ("Grasa", "Oily"), "track.combination": ("Mixta", "Combination"), "track.normal": ("Normal", "Normal"),
    "track.dry": ("Seca", "Dry"), "track.sensitive": ("Sensible", "Sensitive"), "track.acne": ("Acné", "Acne"),
    "step.1": ("Bienvenida y consulta", "Welcome and consultation"), "step.2": ("Doble limpieza", "Double cleanse"),
    "step.3": ("Exfoliación", "Exfoliation"), "step.4": ("Vapor", "Steam"), "step.5": ("Extracción", "Extractions"),
    "step.6": ("Calmar y desinfectar", "Calm and disinfect"), "step.7": ("Masaje", "Massage"),
    "step.8": ("Mascarilla", "Mask"), "step.9": ("Sérum, contorno, hidratante y SPF", "Serum, eye cream, moisturizer, SPF"),
    "step.10": ("Cierre y próxima cita", "Close and rebook"),
    "do.consult": ("Confirmar la ficha: «¿algo cambió?». Revisar con lupa.", "Confirm the card: «anything changed?». Check under the lamp."),
    "do.no_form": ("Sin cuestionario: consulta completa en persona (alergias, condiciones, embarazo, medicamentos).",
                   "No questionnaire: full in-person consultation (allergies, conditions, pregnancy, medications)."),
    "do.steam_ozone_on": ("{m} min con ozono", "{m} min with ozone"),
    "do.steam_ozone_tzone": ("{m} min, ozono solo en zona T si se puede", "{m} min, ozone on the T-zone only if possible"),
    "do.steam_ozone_off": ("{m} min, sin ozono", "{m} min, no ozone"),
    "do.steam_far": ("Máximo 3 min a 40+ cm, sin ozono (o saltar)", "3 min max at 40+ cm, no ozone (or skip)"),
    "do.steam_massage_hands_arms": ("Mientras: masaje de manos y antebrazos", "Meanwhile: hand and forearm massage"),
    "do.steam_massage_feet": ("Mientras: masaje de escote", "Meanwhile: décolleté massage"),
    "do.extract.full": ("Completa", "Full"), "do.extract.tzone": ("Enfoque en zona T", "T-zone focus"),
    "do.extract.as_needed": ("Según se necesite", "As needed"), "do.extract.minimal": ("Mínima", "Minimal"),
    "do.extract.ready_only": ("Solo puntos negros y blancos listos; nunca lo inflamado", "Only ready blackheads and whiteheads; never inflamed lesions"),
    "do.hf": ("Alta frecuencia {m} min", "High frequency {m} min"),
    "do.hf_optional": ("Alta frecuencia opcional", "High frequency optional"),
    "do.hf_optional_m": ("Alta frecuencia {m} min opcional", "High frequency {m} min optional"),
    "do.cool": ("Compresa fría 2 min (sin alta frecuencia)", "Cool compress 2 min (no high frequency)"),
    "do.pressure.light": ("Presión ligera", "Light pressure"), "do.pressure.medium": ("Presión media", "Medium pressure"),
    "do.pressure.firm": ("Presión firme (hombros)", "Firm pressure (shoulders)"),
    "do.acne_massage": ("Evitar zonas inflamadas; más cuello y hombros", "Avoid inflamed areas; more neck and shoulders"),
    "do.mask_massage_hands_arms": ("Mientras actúa: masaje de manos y brazos", "While it sets: hand and arm massage"),
    "do.mask_massage_feet": ("Mientras actúa: masaje de pies", "While it sets: foot massage"),
    "do.combo_mask": ("Arcilla en zona T + hidratante en mejillas", "Clay on the T-zone + hydrating on cheeks"),
    "do.rebook": ("Próximo facial en {w} semanas", "Next facial in {w} weeks"),
    "skip.isotretinoin": ("Saltar: isotretinoína en los últimos 6 meses", "Skip: isotretinoin in the last 6 months"),
    "flag.cold_sore_now": ("Herpes labial activo: no tratar. Reprogramar cuando sane.", "Active cold sore: don't treat. Reschedule after it heals."),
    "flag.infection_wound": ("Infección o herida en la cara: no tratar. Reprogramar cuando sane.", "Infection or open wound: don't treat. Reschedule after it heals."),
    "flag.sunburn": ("Quemadura de sol: no tratar. Reprogramar en ~1 semana.", "Sunburn: don't treat. Reschedule in about a week."),
    "flag.peel_laser_microneedling": ("Peeling, láser o microagujas reciente: reprogramar a 2+ semanas del procedimiento.", "Recent peel, laser or microneedling: reschedule to 2+ weeks after it."),
    "flag.isotretinoin_6m": ("Isotretinoína (6 meses): sin exfoliación ni extracción, vapor 3 min sin ozono, mascarilla hidratante o calmante. Piel frágil: considerar un facial suave e hidratante.",
                             "Isotretinoin (6 months): no exfoliation or extractions, steam 3 min no ozone, hydrating or soothing mask. Fragile skin: consider a gentle hydrating facial."),
    "flag.retinoid_acids_5d": ("Retinol o ácidos (5 días): solo enzima, máximo 3 min.", "Retinol or acids (5 days): enzyme only, 3 min max."),
    "flag.pregnant_breastfeeding": ("Embarazo o lactancia: sin alta frecuencia ni aparatos (LED, ultrasonido, radiofrecuencia), sin ácido salicílico, protector mineral. Almohada bajo las rodillas, cabecera arriba.",
                                    "Pregnant or breastfeeding: no high frequency or devices (LED, ultrasonic, radiofrequency), no salicylic acid, mineral sunscreen. Pillow under knees, head of the bed raised."),
    "flag.electric": ("Marcapasos, implantes metálicos o epilepsia: sin alta frecuencia ni aparatos (LED, ultrasonido, radiofrecuencia). Compresa fría.",
                      "Pacemaker, metal implants or epilepsy: no high frequency or devices (LED, ultrasonic, radiofrequency). Cool compress."),
    "flag.botox_fillers": ("Bótox o rellenos (2 semanas): sin presión en zonas tratadas, masaje facial sin presión (más cuello, hombros y cuero cabelludo), sin radiofrecuencia.",
                           "Botox or fillers (2 weeks): no pressure on treated areas, no facial massage pressure (more neck, shoulders and scalp), no radiofrequency."),
    "flag.facial_waxing_3d": ("Cera o hilo (3 días): no exfoliar esas zonas.", "Waxing or threading (3 days): no exfoliant on those areas."),
    "flag.blood_thinners": ("Anticoagulantes: extracción muy suave y mínima (moretones).", "Blood thinners: very gentle, minimal extractions (bruising)."),
    "flag.redness": ("Rosácea o rojez permanente: vapor mínimo o nada, toallas tibias, presión ligera.", "Rosacea or permanent redness: little or no steam, lukewarm towels, light pressure."),
    "flag.fragrance": ("Alergia a fragancias: solo productos sin fragancia.", "Fragrance allergy: fragrance-free products only."),
    "flag.nuts": ("Alergia a nueces: nada con aceite de nuez o almendra.", "Nut allergy: nothing with nut or almond oil."),
    "flag.aspirin": ("Alergia a la aspirina: sin ácido salicílico (BHA).", "Aspirin allergy: no salicylic acid (BHA)."),
    "flag.latex": ("Alergia al látex: solo guantes de nitrilo.", "Latex allergy: nitrile gloves only."),
    "flag.allergy_other": ("Alergia (escrita por la clienta): «{t}»", "Allergy (written by the client): «{t}»"),
    "flag.eczema_psoriasis": ("Eczema o psoriasis: no tratar placas activas; revisar en persona.", "Eczema or psoriasis: avoid active patches; check in person."),
    "flag.acne_inflamed": ("Propensa al acné e inflamada: nunca extraer lesiones inflamadas.", "Acne-prone, inflamed: never extract inflamed lesions."),
    "flag.upgrade_blocked": ("Reservado pero no permitido: {u}. Ofrecer una alternativa.", "Booked but not allowed: {u}. Offer an alternative."),
    "flag.no_form": ("Sin cuestionario: consulta completa en persona. Plan suave de ruta normal.", "No questionnaire: full in-person consultation. Gentle normal-track plan."),
    "note.mismatch": ("Eligió «{f}»; su piel es {t}, así que el plan sigue la versión segura. Explíquelo en la consulta.",
                      "Client chose «{f}»; skin is {t}, so the plan follows the safe version. Explain this at the consultation."),
    "slot.none_mapped": ("Sin producto asignado: agréguelo en Productos", "No product mapped: add one in Products"),
    "slot.excluded": ("Ningún producto adecuado en el catálogo: elegir a mano", "No suitable product in catalog: choose manually"),
    "up.ampoule": ("Ampolleta", "Ampoule"), "up.jelly_mask": ("Mascarilla jelly", "Jelly mask"), "up.led": ("LED", "LED"),
    "up.ultrasonic": ("Espátula ultrasónica", "Ultrasonic spatula"), "up.radiofrequency": ("Radiofrecuencia", "Radiofrequency"),
    "up.long_massage": ("Masaje largo de pies o espalda", "Longer foot or back massage"),
}


def t(code: str, lang: str = "es", **kw) -> str:
    es, en = T.get(code, (code, code))
    s = es if (lang or "").startswith("es") else en
    return s.format(**kw) if kw else s


def _n(code: str, **kw) -> dict:
    """A bilingual note: the code (for tests) and its words in Spanish and English."""
    return {"code": code, "es": t(code, "es", **kw), "en": t(code, "en", **kw)}


@lru_cache(maxsize=4)
def load_rules(path: str | None = None) -> dict:
    return json.loads(Path(path or RULES_FILE).read_text(encoding="utf-8"))


def _many(answers: dict, key: str) -> set[str]:
    v = answers.get(key) or []
    if isinstance(v, str):
        v = [v]
    return {x for x in v if x and x != "none"}


def _yes(v) -> bool:
    return v is True or str(v).lower() in ("yes", "si", "sí", "true", "1")


# ---------------------------------------------------------------- 7.1 the skin profile
def profile(answers: dict) -> dict:
    a = answers or {}
    self_t, mid = a.get("skin_type_self"), a.get("midday_feel")
    by_mid = {"shiny_all": "oily", "shiny_tzone": "combination", "tight_flaky": "dry", "comfortable": "normal"}
    base = self_t if self_t in ("oily", "dry", "combination", "normal") else by_mid.get(mid, "normal")
    conds = _many(a, "skin_conditions")
    concerns = [c for c in (a.get("concerns") or []) if c in CONCERNS][:2]
    sensitive = (self_t == "sensitive" or a.get("reacts_to_products") == "often" or _yes(a.get("visible_redness"))
                 or bool(conds & {"rosacea", "eczema_psoriasis"}))
    br = a.get("active_breakouts")
    acne = br in ("many_inflamed", "cysts") or ("acne" in concerns and br == "few")
    track = "sensitive" if sensitive else "acne" if acne else base
    return {"base": base, "track": track, "sensitive": sensitive, "acne": acne, "concerns": concerns}


# ---------------------------------------------------------------- products
def _excl(flags: set[str]) -> tuple[set[str], set[str]]:
    """(tags a product must NOT have, tags it MUST have) for this client."""
    bad, need = set(), set()
    if "nuts" in flags:
        bad.add("contains_nuts")
    if flags & {"aspirin", "pregnant_breastfeeding"}:
        bad.add("contains_salicylic")
    if "fragrance" in flags:
        need.add("fragrance_free")
    return bad, need


def resolve(slot: str, catalog: list[dict], bad: set[str], need: set[str]) -> dict:
    """One slot -> the product to use: the owner's default first, never an excluded one."""
    mapped = [p for p in catalog or [] if slot in (p.get("slots") or []) and p.get("active", True)]
    if not mapped:
        return {"slot": slot, "product": None, "problem": "none_mapped"}
    ok = [p for p in mapped if not (set(p.get("tags") or []) & bad)
          and (slot == "gloves_nitrile" or need <= set(p.get("tags") or []))]
    if not ok:
        return {"slot": slot, "product": None, "problem": "excluded"}
    ok.sort(key=lambda p: (slot not in (p.get("default_for") or []), p.get("name") or ""))
    p = ok[0]
    return {"slot": slot, "product": {"id": p.get("id"), "name": p.get("name"), "brand": p.get("brand")}, "problem": None}


def _first_ok(options: list[str], catalog, bad, need) -> dict:
    tries = [resolve(s, catalog, bad, need) for s in options]
    return next((r for r in tries if not r["problem"]), tries[0])


# ---------------------------------------------------------------- 7 the plan
def build_plan(answers: dict | None, catalog: list[dict], rules: dict | None = None, *, focus: str | None = None,
               upgrades: list[str] | tuple = ()) -> dict:
    """The whole plan for one visit. `answers` None = no questionnaire (gentle normal-track plan, consult in person)."""
    R = rules or load_rules()
    no_form = not answers
    a = answers or {}
    pr = profile(a)
    track = pr["track"]
    TR = dict(R["tracks"][track])
    conds, meds, procs = _many(a, "skin_conditions"), _many(a, "medications"), _many(a, "recent_procedures")
    health, allergy = _many(a, "health"), _many(a, "allergies")
    fl = conds | meds | procs | health | allergy
    redness = "rosacea" in conds or _yes(a.get("visible_redness"))
    bad, need = _excl(fl)
    flags: list[dict] = []

    def flag(level: str, code: str, **kw):
        flags.append({"level": level, **_n(code, **kw)})

    for b in BLOCKS:
        if b in fl:
            flag("block", "flag." + b)
    if no_form:
        flag("change", "flag.no_form")
    if pr["sensitive"] and pr["acne"]:
        flag("info", "flag.acne_inflamed")

    # focus -> first concern (serum + mask); the track keeps deciding everything about safety
    concerns = list(pr["concerns"])
    fc = R["focus"].get(focus or "", None)
    if fc:
        concerns = [fc] + [c for c in concerns if c != fc]
    concerns = concerns[:2]
    first = concerns[0] if concerns else ""

    pressure = a.get("pressure_pref") if a.get("pressure_pref") in ("light", "medium", "firm") else "medium"
    if track == "sensitive" or redness or "botox_fillers" in fl or no_form:
        pressure = "light"
    side = "feet" if a.get("massage_pref") == "feet" else "hands_arms"

    # ---- the track table
    exf_opts = list(TR["exfoliant"])
    exf_min = TR["exf_min"]
    steam = {"min": TR["steam_min"], "ozone": TR["ozone"], "far": track == "sensitive"}
    extract, extract_min = TR["extract"], TR["extract_min"]
    hf = TR["hf"]
    mask_opts = list(TR["mask"])
    if mask_opts == ["by_concern"]:
        mask_opts = [R["concern_mask"].get(first, R["concern_mask"][""])]
    spf = TR["spf"]
    skip3 = skip5 = None
    notes: list[dict] = []
    weeks = TR["weeks"]

    if no_form:                                               # gentle options all the way
        exf_opts, exf_min = ["exfoliant_enzyme"], "3"
        steam = {"min": "5", "ozone": "off", "far": False}
        extract, extract_min, hf = "minimal", "5", None

    # ---- health flags win (applied after the table)
    if "isotretinoin_6m" in fl:
        flag("change", "flag.isotretinoin_6m")
        skip3 = skip5 = "skip.isotretinoin"
        steam = {"min": "3", "ozone": "off", "far": True}
        mask_opts = ["mask_soothing"] if track == "sensitive" else ["mask_hydrating", "mask_soothing"]
        weeks = R["interval_isotretinoin"]
    if "retinoid_acids_5d" in fl:
        flag("change", "flag.retinoid_acids_5d")
        exf_opts, exf_min = ["exfoliant_enzyme"], "3"
    if "pregnant_breastfeeding" in fl:
        flag("change", "flag.pregnant_breastfeeding")
        hf = None
        spf = "spf_mineral_oilfree" if track in ("oily", "acne") else "spf_mineral"
    if fl & {"pacemaker", "metal_implants_face", "epilepsy"}:
        flag("change", "flag.electric")
        hf = None
    if fl & {"pregnant_breastfeeding", "aspirin"}:
        exf_opts = [s for s in exf_opts if s != "exfoliant_bha"] or ["exfoliant_enzyme"]
        if "exfoliant_enzyme" not in exf_opts and "exfoliant_aha_lactic" not in exf_opts:
            exf_opts = ["exfoliant_enzyme", "exfoliant_aha_lactic"]
    if "botox_fillers" in fl:
        flag("change", "flag.botox_fillers")
    if "facial_waxing_3d" in fl:
        flag("change", "flag.facial_waxing_3d")
    if "blood_thinners" in fl:
        flag("change", "flag.blood_thinners")
        if extract not in ("minimal",):
            extract, extract_min = "minimal", "5"
    if redness:
        flag("change", "flag.redness")
        steam = {"min": "3", "ozone": "off", "far": True}
    for k in ("fragrance", "nuts", "aspirin", "latex"):
        if k in allergy:
            flag("change", "flag." + k)
    if "other" in allergy or (a.get("allergies_other") or "").strip():
        flag("info", "flag.allergy_other", t=(a.get("allergies_other") or "").strip()[:300])
    if "eczema_psoriasis" in conds:
        flag("info", "flag.eczema_psoriasis")

    # ---- serum (first concern), mask, upgrade suggestion
    serum_of = lambda c: (R["serum_sensitive"].get(c) if track == "sensitive" else None) or R["serum"].get(c, R["serum"][""])
    serum = serum_of(first)
    suggest = None
    if len(concerns) > 1 and serum_of(concerns[1]) != serum:
        suggest = {"upgrade": "ampoule", "slot": serum_of(concerns[1]), "concern": concerns[1]}

    # ---- focus that doesn't fit the skin
    mismatch = None
    mm = R["focus_mismatch"].get(track)
    if fc and mm and fc in mm["concerns"]:
        mismatch = {"suggest": mm["suggest"], **_n("note.mismatch", f=_focus_name(focus), t=t("track." + track).lower())}
        notes.append(mismatch)

    # ---- upgrades booked that a flag blocks
    ups = []
    for u in upgrades or ():
        rule = R["upgrades"].get(u)
        if not rule:
            continue
        blocked = sorted(set(rule["blocked_by"]) & fl)
        ups.append({"key": u, "allowed": not blocked, "blocked_by": blocked, "minutes": rule["minutes"]})
        if blocked:
            flag("upgrade", "flag.upgrade_blocked", u=t("up." + u))

    # ---- the 10 steps
    S = lambda s: resolve(s, catalog, bad, need)
    steps = []

    def step(n, slots=(), do=(), skip=None, minutes=""):
        steps.append({"n": n, "name": _n(f"step.{n}"), "action": "skip" if skip else "do", "minutes": minutes,
                      "skip": _n(skip) if skip else None, "slots": list(slots), "do": list(do)})

    step(1, do=[_n("do.no_form" if no_form else "do.consult")], minutes="5")
    step(2, [S("eye_makeup_remover"), S("cleansing_oil_balm"), S(TR["cleanser"]), S(TR["toner"])], minutes="5")
    if skip3:
        step(3, skip=skip3, minutes="0")
    else:
        step(3, [_first_ok(exf_opts, catalog, bad, need)], minutes=exf_min)
    steam_do = [_n("do.steam_far")] if steam["far"] else [_n("do.steam_ozone_" + steam["ozone"], m=steam["min"])]
    steam_do.append(_n("do.steam_massage_" + side))
    step(4, [S("body_lotion")], do=steam_do, minutes=steam["min"])
    if skip5:
        step(5, skip=skip5, minutes="0")
    else:
        step(5, [S("pre_extraction_antiseptic")], do=[_n("do.extract." + extract)], minutes=extract_min)
    calm_do = ([_n("do.cool")] if hf is None else
               [_n("do.hf_optional")] if hf == "optional" else
               [_n("do.hf_optional_m", m=hf.split()[0])] if hf.endswith("optional") else [_n("do.hf", m=hf)])
    step(6, [S(TR["tonic"]), S("soothing_gel")], do=calm_do, minutes="3–5")
    m_do = [_n("do.pressure." + pressure)] + ([_n("do.acne_massage")] if track == "acne" else [])
    step(7, [S(TR["massage"])], do=m_do, minutes="12–15")
    mask_slots = ([S("mask_clay"), S("mask_hydrating")] if mask_opts == ["mask_clay", "mask_hydrating"]
                  else [_first_ok(mask_opts, catalog, bad, need)])
    m8 = ([_n("do.combo_mask")] if mask_opts == ["mask_clay", "mask_hydrating"] else []) + [_n("do.mask_massage_" + side), ]
    step(8, mask_slots + [S("eye_pads"), S("body_lotion")], do=m8, minutes="12–15")
    step(9, [S(serum), S("eye_cream"), S(TR["moist"]), S(spf), S("lip_balm")], minutes="5")
    step(10, do=[_n("do.rebook", w=weeks)], minutes="5")

    # ---- the tray: every product once, in order of use, then the supplies
    tray, seen = [], set()
    for s in steps:
        for r in s["slots"]:
            if r["slot"] not in seen:
                seen.add(r["slot"]); tray.append(r)
    if "latex" in allergy:
        tray.append(S("gloves_nitrile"))
    supplies = [x for x in R["supplies"] if not ("latex" in allergy and x == "gloves")]

    blocked = any(f["level"] == "block" for f in flags)
    return {"rules_version": R["version"], "track": track, "base": pr["base"], "sensitive": pr["sensitive"],
            "acne": pr["acne"], "concerns": concerns, "serum": serum, "pressure": pressure, "massage_side": side,
            "flags": flags, "status": "needs_review" if blocked else "ok", "steps": steps, "tray": tray,
            "supplies": supplies, "upgrades": ups, "suggest": suggest, "mismatch": mismatch, "notes": notes,
            "interval_weeks": weeks, "no_questionnaire": no_form}


FOCUS_NAMES = {"limpieza_profunda": "Limpieza Profunda", "anti_acne": "Anti-acné", "hidratacion": "Hidratación",
               "calmante": "Calmante", "luminosidad": "Luminosidad", "antiedad": "Antiedad y Firmeza",
               "recomienden": "Que me recomienden"}


def _focus_name(key: str | None) -> str:
    return FOCUS_NAMES.get(key or "", key or "")


# ---------------------------------------------------------------- 7.7 next visit, 5.2 event dates
def next_visit(visit: date, weeks: int, rules: dict | None = None) -> dict:
    R = rules or load_rules()
    nxt = visit + timedelta(weeks=int(weeks))
    return {"date": nxt, "remind_at": nxt - timedelta(days=R["rebook_before_days"]),
            "last_call_at": nxt + timedelta(days=R["rebook_after_days"])}


def check_event_date(appointment: date, event: date, rules: dict | None = None) -> None:
    """Novias y Eventos: the facial goes 5–10 days before the event (extraction marks last 1–2 days)."""
    lo, hi = (rules or load_rules())["event_days"]
    gap = (event - appointment).days
    if not lo <= gap <= hi:
        raise Invalid(f"Elija una fecha de {lo} a {hi} días antes de su evento. · Pick a date {lo}–{hi} days before your event.")
