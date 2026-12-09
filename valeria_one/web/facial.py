"""facial01 (v0.68): the skin questionnaire (public, one link per appointment) and the owner's prep cards.

Public:  /piel/<token>            the questionnaire (Spanish, ?hl=en English), then her route ("Su ruta")
Office:  /app/facial              the next days: who answered, who didn't, who needs review; switch on/off
         /app/facial/<appt>       the prep card (printable): flags, the 10 steps, the tray, the last 3 visits, done
         /app/facial/products     what she stocks, mapped to the protocol's slots, with tags
Health data never leaves in a message: the owner hears «revisar» and opens the card.
"""
from __future__ import annotations

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Request

import json

from .. import crypto, db
from ..services import Invalid, NotFound
from ..services import facial as FA
from . import _ctx, _flash, _form, _go, _guard, _lang, _limit, _own, render

router = APIRouter(include_in_schema=False)
_hits: dict = {}

L = {
    "es": {"title": "Fichas de piel", "intro": "Cada clienta contesta su cuestionario antes de venir; aquí está su plan, paso por paso.",
           "on": "Activar fichas de piel", "off": "Apagar", "is_on": "Encendido", "is_off": "Apagado", "products": "Productos",
           "missing": "Sin cuestionario", "ready": "Lista", "review": "Revisar", "none": "No hay citas en los próximos 7 días.",
           "empty_slots": "Pasos sin producto asignado", "open": "Abrir ficha", "link": "Enlace del cuestionario",
           "copy": "Copiar", "send_wa": "Mandar por WhatsApp", "plan": "Plan de hoy", "route": "ruta", "tray": "Bandeja",
           "supplies": "Insumos", "history": "Últimas visitas", "no_history": "Primera visita.", "done": "Marcar como completada",
           "notes": "Qué se hizo, cómo reaccionó la piel, qué hacer la próxima vez", "weeks": "Próximo facial en (semanas)",
           "save": "Guardar", "print": "Imprimir", "profile": "Perfil de piel", "concerns": "Le preocupa", "pressure": "Presión",
           "massage": "Masaje", "visit": "visita", "first": "Primera visita", "returning": "Regresa", "skip": "Saltar",
           "completed": "Completada. Próximo facial sugerido: {d}.", "upgrades": "Extras", "suggest": "Sugerir ampolleta",
           "add": "Agregar producto", "name": "Nombre", "brand": "Marca", "slots": "Se usa para", "tags": "Etiquetas",
           "default": "Primera opción en", "remove": "Quitar", "answers_free": "Lo que escribió", "prev": "Faciales antes",
           "status_review": "Esta cita espera su revisión: no se ha cancelado. Escríbale a la clienta.",
           "tray_n": "{n} de {m}", "edit": "Editar", "pressure.light": "Suave", "pressure.medium": "Media", "pressure.firm": "Firme",
           "side.hands_arms": "Manos y brazos", "side.feet": "Pies", "no_form_yet": "Aún no contesta",
           "make_link": "Crear enlace del cuestionario", "settings": "Ajustes", "years": "Borrar los datos de salud de clientas sin visita en (años; vacío = mientras sea clienta)", "hour": "Resumen de mañana por WhatsApp a las (hora)", "packages": "Paquetes", "sell": "Vender paquete", "sessions": "Sesiones", "left": "quedan {n} de {m}", "use_pkg": "Usar una sesión de", "no_pkg": "Sin paquete", "arco": "Sus datos de salud (derechos ARCO)", "export": "Descargar", "erase": "Borrar sus datos de salud", "erase_q": "¿Borrar para siempre sus cuestionarios y fichas? Las citas se quedan."},
    "en": {"title": "Skin prep cards", "intro": "Each client answers her questionnaire before coming; here is her plan, step by step.",
           "on": "Switch on skin prep", "off": "Switch off", "is_on": "On", "is_off": "Off", "products": "Products",
           "missing": "No questionnaire", "ready": "Ready", "review": "Review", "none": "No appointments in the next 7 days.",
           "empty_slots": "Steps with no product mapped", "open": "Open card", "link": "Questionnaire link",
           "copy": "Copy", "send_wa": "Send on WhatsApp", "plan": "Today's plan", "route": "track", "tray": "Tray",
           "supplies": "Supplies", "history": "Last visits", "no_history": "First visit.", "done": "Mark completed",
           "notes": "What was done, how the skin reacted, what to do next time", "weeks": "Next facial in (weeks)",
           "save": "Save", "print": "Print", "profile": "Skin profile", "concerns": "Concerns", "pressure": "Pressure",
           "massage": "Massage", "visit": "visit", "first": "First visit", "returning": "Returning", "skip": "Skip",
           "completed": "Completed. Next suggested facial: {d}.", "upgrades": "Upgrades", "suggest": "Suggest ampoule",
           "add": "Add product", "name": "Name", "brand": "Brand", "slots": "Used for", "tags": "Tags",
           "default": "First choice for", "remove": "Remove", "answers_free": "What she wrote", "prev": "Facials before",
           "status_review": "This booking waits for your review: it was not cancelled. Write to the client.",
           "tray_n": "{n} of {m}", "edit": "Edit", "pressure.light": "Light", "pressure.medium": "Medium", "pressure.firm": "Firm",
           "side.hands_arms": "Hands and arms", "side.feet": "Feet", "no_form_yet": "Not answered yet",
           "make_link": "Make the questionnaire link", "settings": "Settings", "years": "Erase health data of clients with no visit in (years; empty = while she is a client)", "hour": "Tomorrow's summary on WhatsApp at (hour)", "packages": "Packages", "sell": "Sell a package", "sessions": "Sessions", "left": "{n} of {m} left", "use_pkg": "Use a session of", "no_pkg": "No package", "arco": "Her health data (ARCO rights)", "export": "Download", "erase": "Erase her health data", "erase_q": "Erase her questionnaires and prep cards for good? The appointments stay."},
}
SLOT_NAMES = {
    "eye_makeup_remover": ("Desmaquillante de ojos", "Eye makeup remover"), "cleansing_oil_balm": ("Aceite o bálsamo limpiador", "Cleansing oil or balm"),
    "cleanser_gel_foam": ("Limpiador gel o espuma", "Gel or foam cleanser"), "cleanser_gentle_gel": ("Limpiador gel suave", "Gentle gel cleanser"),
    "cleanser_cream_milk": ("Limpiador crema o leche", "Cream or milk cleanser"), "cleanser_gentle_ff": ("Limpiador suave sin fragancia", "Gentle fragrance-free cleanser"),
    "toner_balancing": ("Tónico equilibrante", "Balancing toner"), "toner_hydrating": ("Tónico hidratante", "Hydrating toner"),
    "toner_soothing": ("Tónico calmante", "Soothing toner"), "exfoliant_enzyme": ("Exfoliante enzimático", "Enzyme exfoliant"),
    "exfoliant_aha_lactic": ("AHA láctico suave", "Mild lactic AHA"), "exfoliant_bha": ("BHA (salicílico) suave", "Mild BHA (salicylic)"),
    "pre_extraction_antiseptic": ("Antiséptico pre-extracción", "Pre-extraction antiseptic"), "tonic_antiseptic": ("Tónico antiséptico", "Antiseptic tonic"),
    "tonic_soothing": ("Tónico calmante (paso 6)", "Soothing tonic (step 6)"), "soothing_gel": ("Gel calmante", "Soothing gel"),
    "massage_cream_light_nc": ("Crema de masaje ligera no comedogénica", "Light non-comedogenic massage cream"),
    "massage_cream_rich": ("Crema de masaje rica", "Rich massage cream"), "massage_cream_ff": ("Crema de masaje sin fragancia", "Fragrance-free massage cream"),
    "mask_clay": ("Mascarilla de arcilla", "Clay mask"), "mask_clay_sulfur_soothing": ("Arcilla con azufre o calmante", "Sulfur or soothing clay"),
    "mask_hydrating": ("Mascarilla hidratante", "Hydrating mask"), "mask_brightening": ("Mascarilla iluminadora", "Brightening mask"),
    "mask_soothing": ("Mascarilla calmante", "Soothing mask"), "serum_niacinamide": ("Sérum de niacinamida", "Niacinamide serum"),
    "serum_hyaluronic": ("Sérum de ácido hialurónico", "Hyaluronic acid serum"), "serum_vitamin_c": ("Sérum de vitamina C", "Vitamin C serum"),
    "serum_peptides": ("Sérum de péptidos", "Peptide serum"), "serum_soothing": ("Sérum calmante (centella, pantenol)", "Soothing serum (centella, panthenol)"),
    "eye_cream": ("Contorno de ojos", "Eye cream"), "eye_pads": ("Parches de ojos", "Eye pads"),
    "moisturizer_gel_oilfree": ("Hidratante gel sin aceite", "Oil-free gel moisturizer"), "moisturizer_lotion_light": ("Loción ligera", "Light lotion"),
    "moisturizer_cream_light": ("Crema ligera", "Light cream"), "moisturizer_cream_rich": ("Crema rica", "Rich cream"),
    "moisturizer_barrier_ff": ("Crema barrera sin fragancia", "Fragrance-free barrier cream"), "spf_matte_oilfree": ("SPF 30+ matificante sin aceite", "Oil-free matte SPF 30+"),
    "spf_standard": ("SPF 30+", "SPF 30+"), "spf_moisturizing": ("SPF 30+ hidratante", "Moisturizing SPF 30+"), "spf_mineral": ("SPF 30+ mineral", "Mineral SPF 30+"),
    "spf_mineral_oilfree": ("SPF 30+ mineral sin aceite", "Oil-free mineral SPF 30+"), "lip_balm": ("Bálsamo de labios", "Lip balm"),
    "body_lotion": ("Loción para el masaje de manos o pies", "Hand or foot massage lotion"), "gloves_nitrile": ("Guantes de nitrilo", "Nitrile gloves"),
}
TAG_NAMES = {"fragrance_free": ("Sin fragancia", "Fragrance-free"), "contains_nuts": ("Contiene nuez o almendra", "Contains nuts"),
             "contains_salicylic": ("Contiene ácido salicílico", "Contains salicylic acid"), "non_comedogenic": ("No comedogénico", "Non-comedogenic"),
             "mineral_spf": ("Protector mineral", "Mineral SPF"), "pregnancy_safe": ("Apto en embarazo", "Pregnancy-safe")}
SUPPLY_NAMES = {"cotton": ("Algodón", "Cotton pads"), "gauze": ("Gasa o pañuelos", "Gauze or tissue"), "spatulas": ("Espátulas", "Spatulas"),
                "gloves": ("Guantes", "Gloves"), "headband": ("Diadema", "Headband"), "hair_cover": ("Gorro", "Hair cover"), "towels": ("Toallas", "Towels")}


FOCUS_EN = {"limpieza_profunda": "Deep cleanse", "anti_acne": "Anti-acne", "hidratacion": "Hydration", "calmante": "Calming",
            "luminosidad": "Glow", "antiedad": "Anti-aging and firmness", "recomienden": "You recommend"}


def _l(lang: str) -> str:
    return "es" if (lang or "").startswith("es") else "en"


def _nm(table: dict, key: str, lang: str) -> str:
    es, en = table.get(key, (key, key))
    return es if _l(lang) == "es" else en


# ================================================================ public: the questionnaire
def _public(request: Request, token: str, *, error: str | None = None, values: dict | None = None, result: dict | None = None,
            status: int = 200):
    with db.tx() as conn:
        form = FA.form_by_token(conn, token)
        biz = dict(conn.execute(db.businesses.select().where(db.businesses.c.id == form["business_id"])).mappings().one())
        appt = dict(conn.execute(db.appointments.select().where(db.appointments.c.id == form["appointment_id"])).mappings().one())
    hl = request.query_params.get("hl") or ("en" if _lang(request, biz).startswith("en") else "es")
    lang = _l(hl)
    qs = [{"key": k, "kind": kind, "q": q[0] if lang == "es" else q[1],
           "opts": [{"key": o[0], "label": o[1] if lang == "es" else o[2]} for o in opts]} for k, kind, q, opts in FA.QUESTIONS]
    es = lang == "es"
    if not form["focus"]:                                     # 5.3: the focus, when the booking didn't pick it
        qs.insert(0, {"key": "focus", "kind": "one", "q": "¿Qué quiere que trabajemos?" if es else "What should we focus on?",
                      "opts": [{"key": k, "label": FA.FOCUS_NAMES[k] if es else FOCUS_EN[k]} for k in FA.FOCUS_NAMES]})
    if not form["upgrades"]:
        qs.append({"key": "upgrades", "kind": "many_opt", "q": "¿Quiere agregar algo? (opcional)" if es else "Add anything? (optional)",
                   "opts": [{"key": u, "label": FA.t("up." + u, lang)} for u in FA.load_rules()["upgrades"]]})
    event = FA.is_event_service(appt["title"]) and not form["event_date"]
    prev = {}
    with db.tx() as conn:                                     # 4.3: a returning client starts from her last answers
        if form["contact_id"] and not values:
            last = conn.execute(db.skin_forms.select().where(db.skin_forms.c.contact_id == form["contact_id"],
                                                             db.skin_forms.c.submitted_at.isnot(None))
                                .order_by(db.skin_forms.c.submitted_at.desc()).limit(1)).mappings().first()
            if last and last["answers"]:
                prev = json.loads(crypto.open_text(last["answers"]))
                for k in ("skin_conditions", "medications", "recent_procedures", "health", "active_breakouts", "upgrades",
                          "focus", "event_date", "minor"):
                    prev.pop(k, None)                         # what changes often is asked fresh
    ctx = {"biz": biz, "user": None, "actor": "public", "role": None, "businesses": []}
    resp = render(request, "facial_form.html", ctx, form=form, appt=appt, qs=qs, lang=lang, error=error, values=values or prev,
                  returning=bool(prev), event=event,
                  result=result, s=biz.get("site") or {}, token=token, done=bool(form["submitted_at"]) and not result)
    resp.status_code = status
    resp.headers["X-Robots-Tag"] = "noindex"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@router.get("/piel/{token}")
@_guard
async def piel(request: Request, token: str):
    return _public(request, token)


@router.post("/piel/{token}")
@_guard
async def piel_send(request: Request, token: str):
    raw = await request.form()
    f: dict = {}
    for k, v in raw.multi_items():
        if isinstance(v, str):
            f.setdefault(k, []).append(v)
    flat = {k: (v if k in ("concerns", "skin_conditions", "medications", "recent_procedures", "health", "allergies", "upgrades") else v[0])
            for k, v in f.items()}
    if flat.get("website"):                                   # honeypot
        return _go(f"/piel/{token}")
    if not _limit(_hits, request, 20):
        return _public(request, token, error="Demasiados intentos, espere un momento · Too many tries", values=flat, status=429)
    try:
        with db.tx() as conn:
            res = FA.submit(conn, token, flat, consent=flat.get("consent_health_data") == "1",
                            truthful=flat.get("consent_truthful") == "1")
    except Invalid as e:
        return _public(request, token, error=str(e), values=flat, status=400)
    _after_submit(res)
    p = res["plan"]
    return _public(request, token, result={"track": p["track"], "serum": p["serum"], "status": p["status"],
                                           "weeks": p["interval_weeks"], "mismatch": p["mismatch"],
                                           "mask": next((r["slot"] for r in p["steps"][7]["slots"]), "")})


def _after_submit(res: dict) -> None:
    """The owner hears it — never the health details, only «review» and where to look."""
    try:
        from ..services import owner as OW
        biz, form, plan = res["biz"], res["form"], res["plan"]
        lang = OW.lang_of(biz)
        es = lang.startswith("es")
        if plan["status"] == "needs_review":
            text = ("⚠️ Ficha de piel: una cita necesita su revisión antes de atender. Ábrala en Fichas de piel. No se canceló nada."
                    if es else "⚠️ Skin prep: a booking needs your review before treating. Open it in Skin prep. Nothing was cancelled.")
        elif any(u for u in plan["upgrades"] if not u["allowed"]):
            text = ("Ficha de piel: reservó un extra que su salud no permite. Ofrezca otro; detalles en la ficha."
                    if es else "Skin prep: a booked upgrade isn't allowed for her health. Offer another; details on the card.")
        else:
            return
        with db.tx() as conn:
            a = OW.ask(conn, biz, "notice", text, {"text": text, "appointment_id": str(form["appointment_id"])},
                       contact_id=form.get("contact_id"), by="valeria", dedupe=f"facial:{form['appointment_id']}", owner_says_go=True)
        if a:
            OW.run_now(biz, a["id"])
    except Exception:                                         # the client's answers are already kept; the card shows it
        pass


# ================================================================ office
@router.get("/app/facial")
@_guard
async def facial_home(request: Request):
    ctx = _ctx(request)
    biz = ctx["biz"]
    lang = _l(_lang(request, biz))
    with db.tx() as conn:
        rows = FA.upcoming(conn, biz) if FA.enabled(biz) else []
        empty = FA.empty_slots(conn, biz["id"]) if FA.enabled(biz) else []
    for r in rows:
        r["track_name"] = FA.t("track." + r["track"], lang) if r["track"] else ""
    return render(request, "facial_home.html", ctx, page="facial", L=L[lang], rows=rows, on=FA.enabled(biz),
                  years=FA.retention_years(biz) or "", hour=FA.summary_hour(biz),
                  empty=[_nm(SLOT_NAMES, s, lang) for s in empty])


@router.post("/app/facial/switch")
@_guard
async def facial_switch(request: Request):
    ctx = _own(request)
    f = await _form(request)
    from sqlalchemy import update
    feats = dict(ctx["biz"].get("features") or {})
    feats["facial_prep"] = f.get("on") == "1"
    with db.tx() as conn:
        conn.execute(update(db.businesses).where(db.businesses.c.id == ctx["biz"]["id"]).values(features=feats))
    return _go("/app/facial")


@router.post("/app/facial/settings")
@_guard
async def facial_settings(request: Request):
    ctx = _own(request)
    f = await _form(request)
    from sqlalchemy import update
    feats = dict(ctx["biz"].get("features") or {})
    y, h = (f.get("years") or "").strip(), (f.get("hour") or "").strip()
    feats["facial_retention_years"] = int(y) if y.isdigit() and 1 <= int(y) <= 20 else None
    feats["facial_summary_hour"] = int(h) if h.isdigit() and 0 <= int(h) <= 23 else 19
    with db.tx() as conn:
        conn.execute(update(db.businesses).where(db.businesses.c.id == ctx["biz"]["id"]).values(features=feats))
    return _go("/app/facial")


@router.get("/app/facial/export/{contact_id}")
@_guard
async def facial_export(request: Request, contact_id: UUID):
    """ARCO (access): her health data as a file, for her."""
    ctx = _own(request)
    from fastapi.responses import Response
    with db.tx() as conn:
        data = FA.export_contact(conn, ctx["biz"], contact_id, user_id=(ctx.get("user") or {}).get("id"))
    return Response(json.dumps(data, ensure_ascii=False, indent=1), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="datos-de-salud.json"', "Cache-Control": "no-store"})


@router.get("/app/facial/products")
@_guard
async def facial_products(request: Request):
    ctx = _own(request)
    lang = _l(_lang(request, ctx["biz"]))
    with db.tx() as conn:
        rows = FA.catalog(conn, ctx["biz"]["id"])
    edit = None
    if request.query_params.get("edit"):
        edit = next((r for r in rows if str(r["id"]) == request.query_params["edit"]), None)
    return render(request, "facial_products.html", ctx, page="facial", L=L[lang], rows=rows, edit=edit,
                  slots=[(s, _nm(SLOT_NAMES, s, lang)) for s in FA.SLOT_KEYS],
                  tags=[(k, _nm(TAG_NAMES, k, lang)) for k in FA.TAG_KEYS],
                  sn=lambda s: _nm(SLOT_NAMES, s, lang), tn=lambda k: _nm(TAG_NAMES, k, lang))


@router.post("/app/facial/products")
@_guard
async def facial_products_save(request: Request):
    ctx = _own(request)
    raw = await request.form()
    data = {k: v for k, v in raw.multi_items()}
    await _form(request)
    lists = {k: [v for kk, v in raw.multi_items() if kk == k] for k in ("slots", "tags", "default_for")}
    try:
        with db.tx() as conn:
            if data.get("remove"):
                FA.remove_product(conn, ctx["biz"]["id"], UUID(data["remove"]))
            else:
                FA.save_product(conn, ctx["biz"], name=data.get("name", ""), brand=data.get("brand", ""),
                                product_id=UUID(data["id"]) if data.get("id") else None, **lists)
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go("/app/facial/products")


def _card_view(c: dict, lang: str) -> dict:
    p = c["plan"]
    def nm(n):
        return n[lang] if isinstance(n, dict) and lang in n else n
    steps = []
    for s in p["steps"]:
        steps.append({"n": s["n"], "name": nm(s["name"]), "skip": nm(s["skip"]) if s["skip"] else "", "minutes": s["minutes"],
                      "do": [nm(d) for d in s["do"]],
                      "things": [{"slot": r["slot"], "what": _nm(SLOT_NAMES, r["slot"], lang),
                                 "product": (r["product"] or {}).get("name"), "brand": (r["product"] or {}).get("brand"),
                                 "problem": FA.t("slot." + r["problem"], lang) if r["problem"] else ""} for r in s["slots"]]})
    tray = [{"slot": r["slot"], "what": _nm(SLOT_NAMES, r["slot"], lang), "product": (r["product"] or {}).get("name"),
             "problem": FA.t("slot." + r["problem"], lang) if r["problem"] else ""} for r in p["tray"]]
    flags = [{"level": f["level"], "text": f[lang]} for f in p["flags"]]
    order = {"block": 0, "upgrade": 1, "change": 2, "info": 3}
    flags.sort(key=lambda f: order.get(f["level"], 9))
    a = c["answers"] or {}
    return {"steps": steps, "tray": tray, "flags": flags, "track": FA.t("track." + p["track"], lang),
            "concerns": [next((o[1] if lang == "es" else o[2]) for o in FA.QUESTIONS[2][3] if o[0] == k) for k in p["concerns"]],
            "pressure": L[lang]["pressure." + p["pressure"]], "side": L[lang]["side." + p["massage_side"]],
            "supplies": [_nm(SUPPLY_NAMES, s, lang) for s in p["supplies"]],
            "mismatch": p["mismatch"][lang] if p.get("mismatch") else "",
            "suggest": _nm(SLOT_NAMES, p["suggest"]["slot"], lang) if p.get("suggest") else "",
            "upgrades": [{"name": FA.t("up." + u["key"], lang), "allowed": u["allowed"]} for u in p.get("upgrades") or []],
            "free": [x for x in (a.get("allergies_other"), a.get("previous_facials")) if x],
            "weeks": p["interval_weeks"], "review": p["status"] == "needs_review"}


@router.get("/app/facial/{appt_id}")
@_guard
async def facial_card(request: Request, appt_id: UUID):
    ctx = _ctx(request)
    biz = ctx["biz"]
    lang = _l(_lang(request, biz))
    with db.tx() as conn:
        c = FA.card(conn, biz, appt_id, user_id=(ctx.get("user") or {}).get("id"))
    link = ""
    if c["form"]:
        link = str(request.base_url).rstrip("/") + "/piel/" + c["form"]["token"]
    from ..services import servicenotes as SNS
    with db.tx() as conn:
        warn = SNS.reactions(conn, biz["id"], c["appt"].get("contact_id"))
    return render(request, "facial_card.html", ctx, page="facial", L=L[lang], c=c, v=_card_view(c, lang), link=link, warn=warn,
                  done_tray=set((c["row"] or {}).get("tray_done") or []), lang=lang,
                  completed=(c["row"] or {}).get("completed_at"), next_date=(c["row"] or {}).get("next_date"))


@router.post("/app/facial/{appt_id}")
@_guard
async def facial_card_post(request: Request, appt_id: UUID):
    ctx = _ctx(request)
    f = await _form(request)
    biz = ctx["biz"]
    uid = (ctx.get("user") or {}).get("id")
    with db.tx() as conn:
        if f.get("tick"):
            FA.tick_tray(conn, biz, appt_id, f["tick"])
        elif f.get("link"):
            appt = dict(conn.execute(db.appointments.select().where(db.appointments.c.business_id == biz["id"],
                                                                    db.appointments.c.id == appt_id)).mappings().one())
            FA.form_for(conn, biz, appt)
        elif f.get("complete"):
            w = f.get("weeks") or ""
            pk = f.get("package") or ""
            FA.complete(conn, biz, appt_id, notes=f.get("notes", ""), weeks=int(w) if w.isdigit() else None, user_id=uid,
                        package_id=UUID(pk) if len(pk) == 36 else None)
        elif f.get("sell") and ctx["role"] == "owner":
            appt = dict(conn.execute(db.appointments.select().where(db.appointments.c.business_id == biz["id"],
                                                                    db.appointments.c.id == appt_id)).mappings().one())
            n = f.get("sessions") or "3"
            if appt.get("contact_id"):
                try:
                    FA.sell_package(conn, biz, appt["contact_id"], name=f.get("pname") or "Paquete", sessions=int(n) if n.isdigit() else 3)
                except Invalid as e:
                    _flash(request, "x", "warn", raw=str(e))
        elif f.get("erase") and ctx["role"] == "owner":
            appt = dict(conn.execute(db.appointments.select().where(db.appointments.c.business_id == biz["id"],
                                                                    db.appointments.c.id == appt_id)).mappings().one())
            if appt.get("contact_id"):
                FA.erase_contact(conn, biz, appt["contact_id"], user_id=uid)
            return _go("/app/facial")
    return _go(f"/app/facial/{appt_id}" + ("#tray" if f.get("tick") else ""))


# ================================================================ wa69: what was done at each visit (every service, not only facials)
@router.get("/app/historial/{contact_id}")
@_guard
async def service_history(request: Request, contact_id: UUID):
    from ..services import contacts as C
    from ..services import servicenotes as SN
    ctx = _ctx(request)
    biz = ctx["biz"]
    lang = _l(_lang(request, biz))
    with db.tx() as conn:
        c = C.get(conn, biz["id"], contact_id)
        rows = SN.history(conn, biz["id"], contact_id)
        warn = SN.reactions(conn, biz["id"], contact_id)
    return render(request, "service_history.html", ctx, page="contacts", c=c, rows=rows, warn=warn, lang=lang,
                  cat=SN.category_of, summary=SN.summary)


@router.get("/app/servicio/{appt_id}")
@_guard
async def service_card(request: Request, appt_id: UUID):
    from ..services import servicenotes as SN
    ctx = _ctx(request)
    biz = ctx["biz"]
    with db.tx() as conn:
        ap = conn.execute(db.appointments.select().where(db.appointments.c.business_id == biz["id"],
                                                         db.appointments.c.id == appt_id)).mappings().first()
        if not ap:
            raise NotFound("appointment")
        row = conn.execute(db.service_notes.select().where(db.service_notes.c.appointment_id == appt_id)).mappings().first()
        warn = SN.reactions(conn, biz["id"], ap["contact_id"])
        last = SN.history(conn, biz["id"], ap["contact_id"], limit=4) if ap["contact_id"] else []
    last = [r for r in last if r["id"] != appt_id and r["fields"]][:3]
    return render(request, "service_card.html", ctx, page="contacts", ap=dict(ap), row=dict(row) if row else None, warn=warn, last=last,
                  fields=SN.fields_for(ap["title"]), rhythm=SN.RHYTHM.get(SN.category_of(ap["title"])), summary=SN.summary,
                  lang=_l(_lang(request, biz)))


@router.post("/app/servicio/{appt_id}")
@_guard
async def service_card_save(request: Request, appt_id: UUID):
    from ..services import servicenotes as SN
    ctx = _ctx(request)
    f = await _form(request)
    biz = ctx["biz"]
    who = ((ctx.get("user") or {}).get("name") or (ctx.get("user") or {}).get("email") or "")
    fields = {k[2:]: v for k, v in f.items() if k.startswith("f:")}
    t = (f.get("touch") or "").strip()
    try:
        with db.tx() as conn:
            row = SN.save(conn, biz, appt_id, fields=fields, notes=f.get("notes", ""), reaction=f.get("reaction", ""), by=who,
                          touch_up_days=int(t) if t.isdigit() else None)
    except (Invalid, NotFound) as e:
        _flash(request, "x", "warn", raw=str(e))
        return _go(f"/app/servicio/{appt_id}")
    _flash(request, "saved")
    return _go(f"/app/historial/{row['contact_id']}" if row.get("contact_id") else f"/app/servicio/{appt_id}")
