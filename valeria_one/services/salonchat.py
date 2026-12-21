"""wa69 (v0.69): a salon's WhatsApp, like Valeria para Maestros — for every business that books on the chat.

1. She answers a voice note with a voice note (the business's OWN AI key, a stock voice: Gemini «Kore» / OpenAI «nova";
   words only when it can't speak). Only for what she sends herself, only right after the customer spoke.
2. One message books it all: «manicure en gel y pedicure el sábado como a las 11, soy Ana» → she reads the services,
   the day and the time (the business's own AI), checks the calendar and asks «¿Le aparto…? Sí / Cambiar»; «Sí» books
   them back to back. Anything unclear → the usual step-by-step booking.
3. Photo in, advice out: a customer's photo of her skin, nails or hair → a suggestion of which SERVICES fit (never a
   diagnosis; the specialist confirms), with «Reservar» for each.
4. «¿Qué me recomienda?» → the skin finder of the website as tap questions (type → what bothers her → breakouts) →
   the facial that fits, what is done, how often, the cautions (cysts → a dermatologist) and «Reservar este facial».
5. «contacto» / «guardar su número» → the business's contact card (WhatsApp contact message; a link elsewhere).

Plus, for a menu longer than a WhatsApp list (10 rows): services named «Uñas · Manicure en gel» are asked by category
first (chatbook.py).
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import unicodedata
from datetime import datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select, update

from .. import db
from . import Blocked, log


def _L(es: str, en: str, lang: str | None) -> str:
    """The salon chat speaks her language: Spanish, else English."""
    return es if (lang or "es").startswith("es") else en

SEPS = (" · ", ": ")
FLOW_MINUTES = 30


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def split_name(name: str) -> tuple[str, str]:
    """«Uñas · Manicure en gel» -> («Uñas», «Manicure en gel»); a name without a category -> («», name)."""
    for sep in SEPS:
        a, s, b = (name or "").partition(sep)
        if s and a.strip() and b.strip():
            return a.strip(), b.strip()
    return "", (name or "").strip()


def categories(svcs: list[dict]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for s in svcs:
        cat, _ = split_name(s["name"])
        out.setdefault(cat or "Otros", []).append(s)
    return out


# ================================================================ 4. the skin finder (same rules as the website)
REC_WORDS = ("recomienda", "recomiendas", "recomendacion", "que me conviene", "que tratamiento", "que me hago", "no se que me",
             "cual me conviene", "que necesita mi piel", "recommend", "what should i get", "which treatment")
TYPES = [("grasa", "Grasa", "Oily"), ("mixta", "Mixta", "Combination"), ("normal", "Normal", "Normal"), ("seca", "Seca", "Dry"),
         ("sensible", "Sensible", "Sensitive"), ("nose", "No estoy segura", "Not sure")]
CONCERNS = [("acne", "Acné o granitos", "Acne or breakouts"), ("negros", "Puntos negros", "Blackheads"),
            ("blancos", "Puntos blancos", "Whiteheads"), ("poros", "Poros abiertos", "Open pores"), ("manchas", "Manchas", "Dark spots"),
            ("opaca", "Piel opaca", "Dull skin"), ("reseca", "Resequedad", "Dryness"), ("rojez", "Rojeces", "Redness"),
            ("lineas", "Líneas finas", "Fine lines")]
BREAKOUTS = [("pocos", "Algunos pocos", "A few"), ("muchos", "Muchos e inflamados", "Many, inflamed"),
             ("quistes", "Profundos y dolorosos", "Deep and painful")]


def recommend(skin: str, concerns: list[str], breakouts: str | None) -> dict:
    """The website's finder, server side: -> {facial, focus, track, extraction, mask, serum, weeks, warnings}."""
    c = set(concerns)
    sens = skin == "sensible" or "rojez" in c
    acne = "acne" in c and breakouts in ("pocos", "muchos", "quistes")
    track = "Sensible" if sens else "Acné" if acne else {"grasa": "Grasa", "mixta": "Mixta", "seca": "Seca"}.get(skin, "Normal")
    weeks = {"Acné": 3, "Grasa": 4, "Mixta": 4, "Normal": 5, "Seca": 5, "Sensible": 6}[track]
    focus = ("Calmante" if sens else "Anti-acné" if "acne" in c else "Limpieza Profunda" if c & {"negros", "blancos", "poros"}
             else "Luminosidad" if c & {"manchas", "opaca"} else "Antiedad y Firmeza" if "lineas" in c else "Hidratación" if "reseca" in c
             else "Que me recomienden")
    premium = bool(c & {"lineas", "manchas"})
    serum = {"Calmante": "Centella y pantenol", "Anti-acné": "Niacinamida", "Limpieza Profunda": "Niacinamida",
             "Luminosidad": "Niacinamida" if sens else "Vitamina C", "Antiedad y Firmeza": "Péptidos", "Hidratación": "Ácido hialurónico",
             "Que me recomienden": "Según su piel"}[focus]
    extraction = {"Sensible": "Mínima y muy suave, o ninguna", "Acné": "Solo puntos negros y blancos listos; nunca lo inflamado",
                  "Grasa": "Completa, solo lo que sale fácil", "Mixta": "En la zona T", "Normal": "Según lo que haya",
                  "Seca": "Mínima"}[track]
    mask = {"Sensible": "Calmante", "Acné": "Arcilla con azufre o calmante", "Grasa": "Arcilla",
            "Mixta": "Arcilla en zona T, hidratante en mejillas", "Normal": "Iluminadora" if focus == "Luminosidad" else "Hidratante",
            "Seca": "Hidratante en crema"}[track]
    warnings = []
    if "blancos" in c:
        warnings.append("Los puntos blancos cerrados solo se abren si su especialista está capacitada para hacerlo con seguridad; "
                        "si no, se trabajan con exfoliación suave en cada visita.")
    if breakouts == "quistes":
        warnings.append("Los granos profundos y dolorosos los debe ver un dermatólogo. En el facial nunca se aprietan.")
    if breakouts == "muchos":
        warnings.append("Con granitos inflamados no hacemos extracción en ellos: limpiamos, calmamos y cuidamos que no se marque su piel.")
    return {"facial": "Premium" if premium else "Signature", "focus": focus, "track": track, "extraction": extraction, "mask": mask,
            "serum": serum, "weeks": weeks, "warnings": warnings}


def _find_service(svcs: list[dict], *words: str) -> dict | None:
    for s in svcs:
        n = _plain(s["name"])
        if all(_plain(w) in n for w in words):
            return s
    return None


EN_WORDS = {"Grasa": "oily", "Mixta": "combination", "Normal": "normal", "Seca": "dry", "Sensible": "sensitive", "Acné": "acne",
            "Calmante": "Soothing", "Anti-acné": "Anti-acne", "Limpieza Profunda": "Deep Cleanse", "Luminosidad": "Glow",
            "Antiedad y Firmeza": "Anti-aging", "Hidratación": "Hydration", "Que me recomienden": "You recommend"}


def rec_text_en(r: dict) -> str:
    lines = [f"I recommend the {r['facial']} Facial · {EN_WORDS.get(r['focus'], r['focus'])} focus (your skin: {EN_WORDS.get(r['track'], r['track'])}).",
             f"• Your next facial: every {r['weeks']} weeks"]
    if any("dermatólogo" in w for w in r["warnings"]):
        lines.append("⚠️ Deep, painful bumps should be seen by a dermatologist. We never squeeze them in a facial.")
    if any("inflamados" in w for w in r["warnings"]):
        lines.append("⚠️ We don't extract inflamed breakouts: we cleanse and calm them.")
    lines.append("This is guidance: when you book you answer a private skin questionnaire and your specialist confirms it.")
    return "\n".join(lines)


def rec_text(r: dict) -> str:
    lines = [f"Le recomiendo el Facial {r['facial']} · enfoque {r['focus']} (su piel: {r['track'].lower()}).",
             f"• Extracción: {r['extraction']}", f"• Mascarilla: {r['mask']}", f"• Sérum: {r['serum']}",
             f"• Su próximo facial: cada {r['weeks']} semanas"]
    lines += [f"⚠️ {w}" for w in r["warnings"]]
    lines.append("Es una orientación: al reservar contesta su cuestionario privado de piel y su especialista lo confirma.")
    return "\n".join(lines)


# ================================================================ 5. the contact card
CONTACT_WORDS = ("contacto", "guardar su numero", "guardar tu numero", "su tarjeta", "guardarlos", "agendarlos", "save your contact",
                 "your contact", "vcard")


def wants_contact(text: str) -> bool:
    t = _plain(text)
    return any(w in t for w in CONTACT_WORDS) and len(t) < 80


def wants_recommendation(text: str) -> bool:
    t = _plain(text)
    return any(w in t for w in REC_WORDS) and len(t) < 160


# ================================================================ 2. one message books it all
def parse_booking(biz: dict, text: str, svcs: list[dict], now: datetime, http=None) -> dict | None:
    """The business's own AI reads «manicure en gel y pedicure el sábado como a las 11, soy Ana» ->
    {"services": [ids in order], "start": iso local, "name": str|None}; None when it isn't clearly that."""
    from . import ai as AI
    if len(text) < 12 or len(svcs) == 0:
        return None
    with db.tx() as conn:
        creds = AI.own_key(conn, biz)
    if not creds:
        return None
    prov, key, model = creds
    tz = ZoneInfo(biz["timezone"])
    local = now.astimezone(tz)
    menu = "\n".join(f"{i + 1}. {s['name']} ({s['minutes']} min)" for i, s in enumerate(svcs[:120]))
    system = ("You read ONE customer message for a salon and answer ONLY a JSON object, no prose. Keys: "
              '"services": list of the menu NUMBERS she asks for, in her order (empty if none is clear); '
              '"date": "YYYY-MM-DD" or null; "time": "HH:MM" 24h or null (her words «como a las 11», «a las 4 de la tarde»); '
              '"name": her first name if she says it, else null. Never invent a service, date or time she did not say. '
              f"Today is {local.strftime('%A %Y-%m-%d %H:%M')} in {biz['timezone']}.\nMENU:\n{menu}")
    try:
        raw = AI._call(prov, key, model.split(",")[0].strip(), system, [("user", text[:600])], AI._http(http), max_tokens=200)
    except Exception:                                          # noqa: BLE001 — unclear = the usual booking
        return None
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        return None
    try:
        j = json.loads(m.group(0))
    except ValueError:
        return None
    picks = []
    for n in j.get("services") or []:
        try:
            k = int(n) - 1
        except (TypeError, ValueError):
            continue
        if 0 <= k < len(svcs[:120]) and str(svcs[k]["id"]) not in picks:
            picks.append(str(svcs[k]["id"]))
    if not picks or not j.get("date") or not j.get("time"):
        return None
    try:
        start = datetime.fromisoformat(f"{j['date']}T{j['time']}").replace(tzinfo=tz)
    except ValueError:
        return None
    if start <= now:
        return None
    return {"services": picks, "start": start.isoformat(), "name": (j.get("name") or None)}


def plan_fits(conn, biz: dict, svcs: list[dict], plan: dict, now: datetime) -> bool:
    """Every service, back to back from the start, fits the calendar (hours, notice, nothing booked)."""
    from . import booking as BK
    t = datetime.fromisoformat(plan["start"])
    by = {str(s["id"]): s for s in svcs}
    for sid in plan["services"]:
        s = by[sid]
        if not BK.fits(conn, biz, s["minutes"], t, now):
            return False
        t = t + timedelta(minutes=s["minutes"])
    return True


# ================================================================ 1. her voice, back
VOICE_MODELS = ("gemini-3.1-flash-tts-preview", "gemini-2.5-flash-preview-tts")


def to_whatsapp_audio(raw: bytes, mime: str) -> tuple[bytes, str]:
    """WhatsApp plays ogg/opus, mp3, aac, amr — not wav. A wav is turned into ogg/opus with ffmpeg (in the image)."""
    if mime != "audio/wav":
        return raw, mime
    ff = shutil.which("ffmpeg")
    if not ff:
        raise RuntimeError("no ffmpeg")
    p = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "wav", "-i", "pipe:0", "-c:a", "libopus", "-b:a", "32k",
                        "-ac", "1", "-f", "ogg", "pipe:1"], input=raw, capture_output=True, timeout=30)
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("could not make the voice note")
    return p.stdout, "audio/ogg"


def speak_back(biz: dict, conv: dict, words: str, http=None) -> str:
    """A short voice note of what she just wrote (no links, numbers kept short). -> sent | off | failed."""
    from . import inbox as X
    from . import leadvoice as LV
    spoken = re.sub(r"https?://\S+", "", words or "")
    spoken = re.sub(r"[*_•⚠️✓✅📅📍]", "", spoken).strip()
    if not spoken:
        return "off"
    spoken = spoken[:LV.MAX_SCRIPT + 200]
    raw = mime = None
    for model in VOICE_MODELS:
        LV.TTS_MODEL["gemini"] = model
        try:
            raw, mime = LV.speak(biz, spoken, http)
            break
        except Exception:                                      # noqa: BLE001 — next model, then words only
            continue
    if not raw:
        return "off"
    try:
        raw, mime = to_whatsapp_audio(raw, mime)
    except RuntimeError:
        return "off"
    with db.tx() as conn:
        row = LV.save(conn, biz, "valeria", conv["contact_id"], raw, mime, who="valeria", transcript=spoken)
    try:
        X.send(biz, "valeria_voice", contact_id=conv["contact_id"], channel_account_id=conv["channel_account_id"],
               media=[{"type": "audio", "url": LV.url(row), "mime": row["mime"]}], http=http)
    except Blocked:
        return "failed"
    return "sent"


# ================================================================ the conversation
def _send(biz, conv, body, options=None, http=None) -> bool:
    """Like the booking chat: the options as a tap list on WhatsApp, numbered lines everywhere (reply with a number)."""
    from . import inbox as X
    from .chatbook import _numbered
    if options:
        body = body + "\n\n" + _numbered([o["title"] for o in options])
        options = [{**o, "button": "Elegir"} for o in options]
    try:
        X.send(biz, "salon_chat", contact_id=conv["contact_id"], body=body, channel_account_id=conv["channel_account_id"],
               options=options or None, http=http)
        return True
    except Blocked:
        return False


def _set_flow(conversation_id, flow: dict | None) -> None:
    with db.tx() as conn:
        conn.execute(update(db.conversations).where(db.conversations.c.id == conversation_id).values(flow=flow))


def _opts(items, lang: str) -> list[dict]:
    return [{"id": k, "title": (es if lang.startswith("es") else en)[:24]} for k, es, en in items]


def _again(biz, conv, flow, text, lang, http) -> str:
    """chatfix01: not an option. A question, or the 2nd miss → the finder closes and her AI / answers take the message;
    the first miss gets one hint. Never the same line twice."""
    from .chatbook import is_question
    if flow.get("miss") or is_question(text):
        _set_flow(conv["id"], None)
        return "off"
    _set_flow(conv["id"], {**flow, "miss": 1})
    _send(biz, conv, _L("Perdón, no le entendí. Responda con un número de la lista, o escriba «salir».",
                        "Sorry, I didn't get that. Reply with a number from the list, or write «exit».", lang), flow["options"], http)
    return "asked"


def _pick(text: str, opts: list[dict]) -> dict | None:
    from .chatbook import _choose
    return _choose(text, opts)


def handle(business_id: UUID, conversation_id: UUID, now: datetime | None = None, http=None) -> str:
    """After a customer's message (before the usual booking and the AI): -> off | asked | answered | booked."""
    from . import booking as BK
    from . import contacts as C
    from .ai import detect_language
    now = now or datetime.now(timezone.utc)
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == business_id)).mappings().one())
        CV, M = db.conversations, db.messages
        conv = dict(conn.execute(select(CV).where(CV.c.id == conversation_id, CV.c.business_id == business_id)).mappings().one())
        last = conn.execute(select(M.c.direction, M.c.body, M.c.media, M.c.transcript).where(M.c.conversation_id == conversation_id)
                            .order_by(M.c.created_at.desc()).limit(1)).first()
        from .ai import person_talking
        if not last or last.direction != "in" or person_talking(conn, conv, now):     # human02
            return "off"
        svcs = BK.services(conn, business_id, active_only=True) if biz["booking_enabled"] else []
        contact = C.get(conn, business_id, conv["contact_id"])
    text = (last.body or last.transcript or "").strip()
    flow = conv.get("flow") or None
    if flow and flow.get("kind") != "salon":
        return "off"                                           # the usual booking is under way: it continues
    if flow and datetime.fromisoformat(flow["expires"]) < now:
        flow = None
    lang = (flow or {}).get("lang") or detect_language(text) or biz["language"] or "es"
    exp = (now + timedelta(minutes=FLOW_MINUTES)).isoformat()

    # ---- a flow of ours under way
    if flow:
        step = flow["step"]
        if _plain(text) in ("salir", "cancelar", "stop", "0", "exit"):
            _set_flow(conversation_id, None)
            _send(biz, conv, _L("Listo. Si quiere algo más, aquí estoy.", "Done. If you need anything else, I'm here.", lang), http=http)
            return "answered"
        if step == "rec_type":
            p = _pick(text, flow["options"])
            if not p:
                return _again(biz, conv, flow, text, lang, http)
            o = _opts(CONCERNS, lang)
            _set_flow(conversation_id, {**flow, "step": "rec_concern", "skin": p["id"], "concerns": [], "options": o, "expires": exp})
            _send(biz, conv, _L("¿Qué le molesta más de su piel?", "What bothers you most about your skin?", lang), o, http)
            return "asked"
        if step in ("rec_concern", "rec_more"):
            p = _pick(text, flow["options"])
            if not p:
                return _again(biz, conv, flow, text, lang, http)
            got = list(flow.get("concerns") or [])
            if p["id"] != "done" and p["id"] not in got:
                got.append(p["id"])
            if p["id"] != "done" and len(got) < 3:
                o = [x for x in _opts(CONCERNS, lang) if x["id"] not in got] + [{"id": "done", "title": _L("Eso es todo", "That's all", lang)}]
                _set_flow(conversation_id, {**flow, "step": "rec_more", "concerns": got, "options": o[:10], "expires": exp})
                _send(biz, conv, _L("¿Algo más? Si no, toque «Eso es todo».", "Anything else? If not, tap «That's all».", lang), o[:10], http)
                return "asked"
            if "acne" in got:
                o = _opts(BREAKOUTS, lang)
                _set_flow(conversation_id, {**flow, "step": "rec_br", "concerns": got, "options": o, "expires": exp})
                _send(biz, conv, _L("¿Cómo están sus granitos ahora?", "How are your breakouts right now?", lang), o, http)
                return "asked"
            return _rec_result(biz, conv, svcs, {**flow, "concerns": got}, None, http)
        if step == "rec_br":
            p = _pick(text, flow["options"])
            if not p:
                return _again(biz, conv, flow, text, lang, http)
            return _rec_result(biz, conv, svcs, flow, p["id"], http)
        if step == "one_kid":                                  # kkprep01
            from . import salonkids as KS
            kid = KS.kid_from_text(text)
            if not kid:
                _send(biz, conv, _L("Escriba el nombre del niño o niña, por favor.", "Please write the child's name.", lang), http=http)
                return "asked"
            return _book_plan(biz, conv, contact, svcs, {**flow, "kid": kid}, lang, now, http)
        if step == "one_confirm":
            t = _plain(text)
            if t.startswith(("si", "sí", "yes", "ok", "va", "claro")) or t in ("apartar", "yes, book it"):
                from . import salonkids as KS              # kkprep01: a kids' salon asks whose visit it is first
                by = {str(x["id"]): x["name"] for x in svcs}
                if not flow.get("kid") and KS.wants_kid(biz, [by.get(x) for x in flow["plan"]["services"]]):
                    _set_flow(conversation_id, {**flow, "step": "one_kid", "expires": exp})
                    _send(biz, conv, _L("¿Para quién es la cita? Escriba el nombre del niño o niña.",
                                        "Who is the visit for? Write the child's name.", lang), http=http)
                    return "asked"
                return _book_plan(biz, conv, contact, svcs, flow, lang, now, http)
            _set_flow(conversation_id, None)
            return "off"                                       # «Cambiar» → the usual step-by-step booking takes it
        return "off"

    # ---- something new
    if wants_contact(text):
        return _contact_card(biz, conv, http)
    media = last.media or []
    if any((m or {}).get("type") == "image" for m in media) and svcs:      # a photo first: that's what she is asking about
        return _photo_advice(biz, conv, svcs, media, text, http)
    if wants_recommendation(text):
        o = _opts(TYPES, lang)
        _set_flow(conversation_id, {"kind": "salon", "step": "rec_type", "lang": lang, "options": o, "expires": exp})
        _send(biz, conv, _L("Con gusto le recomiendo. ¿Cómo es su piel?", "Happy to recommend. What is your skin like?", lang), o, http)
        return "asked"
    if svcs and text and not media:
        plan = parse_booking(biz, text, svcs, now, http)
        if plan:
            with db.tx() as conn:
                ok = plan_fits(conn, biz, svcs, plan, now)
            if not ok:
                return "off"                                   # that time isn't free: the usual booking offers what is
            by = {str(s["id"]): s for s in svcs}
            tz = ZoneInfo(biz["timezone"])
            st = datetime.fromisoformat(plan["start"]).astimezone(tz)
            names = " + ".join(split_name(by[s]["name"])[1] for s in plan["services"])
            o = [{"id": "apartar", "title": _L("Sí, apártelo", "Yes, book it", lang)}, {"id": "cambiar", "title": _L("Cambiar", "Change", lang)}]
            _set_flow(conversation_id, {"kind": "salon", "step": "one_confirm", "lang": lang, "plan": plan, "expires": exp})
            from babel.dates import format_date, format_time
            when = format_date(st, "EEEE d 'de' MMMM", locale="es") + " a las " + format_time(st, "H:mm", locale="es")
            if not lang.startswith("es"):
                when = format_date(st, "EEEE, MMMM d", locale="en") + " at " + format_time(st, "h:mm a", locale="en")
            _send(biz, conv, _L(f"¿Le aparto {names} el {when}?", f"Shall I book {names} on {when}?", lang), o, http)
            return "asked"
    return "off"


def _rec_result(biz, conv, svcs, flow, breakouts, http) -> str:
    lang = flow.get("lang") or "es"
    r = recommend(flow.get("skin") or "nose", flow.get("concerns") or [], breakouts)
    svc = _find_service(svcs, "facial", r["facial"].lower()) or _find_service(svcs, "facial")
    _set_flow(conv["id"], None)
    o = [{"id": "reservar", "title": "Reservar este facial"}] if svc else None
    body = rec_text(r) if lang.startswith("es") else rec_text_en(r)
    if svc:
        body += _L(f"\n\nPara reservar escriba «quiero una cita» y elija «{split_name(svc['name'])[1]}».",
                   f"\n\nTo book, write «I want an appointment» and pick «{split_name(svc['name'])[1]}».", lang)
    _send(biz, conv, body, http=http)
    return "answered"


def _photo_advice(biz, conv, svcs, media, text, http) -> str:
    """Her photo → which services fit (not a diagnosis). Uses the business's own AI; no key = nothing here."""
    import base64
    from . import ai as AI
    from . import voice as VC
    img = next(m for m in media if (m or {}).get("type") == "image")
    with db.tx() as conn:
        creds = AI.own_key(conn, biz)
    if not creds or creds[0] != "gemini":
        return "off"
    try:
        raw, mime = VC.fetch(conv["channel_account_id"], img, http)
    except Exception:                                          # noqa: BLE001
        return "off"
    if len(raw) > 6 * 1024 * 1024:
        return "off"
    cats = sorted(categories(svcs))
    prompt = ("A salon customer sent this photo" + (f" with the words: «{text[:300]}»" if text else "") + ". In Spanish (usted), in "
              "3 short lines: what you see that a salon can help with (skin, nails, hair, lashes, brows), WITHOUT any medical "
              "diagnosis, and which of these salon categories fit: " + ", ".join(cats) + ". If it is not about skin, nails or "
              "hair, say kindly you can only advise on beauty services. If you see something that looks like a medical problem "
              "(an infection, a wound, a deep painful lesion), say to see a doctor first.")
    prov, key, model = creds
    try:
        r = AI._http(http).post(f"https://generativelanguage.googleapis.com/v1beta/models/{model.split(',')[0].strip()}:generateContent",
                                headers={"x-goog-api-key": key},
                                json={"contents": [{"role": "user", "parts": [{"inline_data": {"mime_type": mime or "image/jpeg",
                                                                                               "data": base64.b64encode(raw).decode()}},
                                                                              {"text": prompt}]}],
                                      "generationConfig": {"maxOutputTokens": 300, "temperature": 0.3}})
        j = AI._json(r)
        said = "".join(p.get("text", "") for p in j["candidates"][0]["content"]["parts"] if not p.get("thought")).strip()
    except Exception:                                          # noqa: BLE001
        return "off"
    if not said:
        return "off"
    _send(biz, conv, said[:900] + "\n\nEs una orientación; su especialista lo confirma en persona. Para reservar escriba «quiero una cita».",
          http=http)
    with db.tx() as conn:
        log(conn, biz["id"], "salon.photo_advice", "valeria", conv["id"])
    return "answered"


def _contact_card(biz, conv, http) -> str:
    from . import inbox as X
    with db.tx() as conn:
        num = conn.execute(select(db.lead_settings.c.chat_number).where(db.lead_settings.c.business_id == biz["id"])).scalar()
    phone = num or (biz.get("site") or {}).get("whatsapp") or ""
    if not phone:
        _send(biz, conv, f"Puede guardar este número como «{biz['name']}». ¡Gracias!", http=http)
        return "answered"
    try:
        X.send(biz, "salon_chat", contact_id=conv["contact_id"], channel_account_id=conv["channel_account_id"],
               media=[{"type": "contact", "name": biz["name"], "phone": phone}], body=f"Nuestro contacto: {biz['name']}", http=http)
    except Blocked:
        return "failed"
    return "answered"


def _book_plan(biz, conv, contact, svcs, flow, lang, now, http) -> str:
    from . import booking as BK
    plan = flow["plan"]
    by = {str(s["id"]): s for s in svcs}
    t = datetime.fromisoformat(plan["start"])
    made = []
    try:
        with db.tx() as conn:
            for sid in plan["services"]:
                res = BK.book(conn, biz, service_id=UUID(sid), starts_at=t, name=plan.get("name") or contact.get("name") or "—",
                              phone=contact.get("phone") or "", now=now, conversation_id=conv["id"])
                if made and res["appointment"].get("deposit_minor"):   # salonpay01: one deposit holds the whole visit
                    conn.execute(update(db.appointments).where(db.appointments.c.id == res["appointment"]["id"])
                                 .values(deposit_minor=None))
                    res["appointment"]["deposit_minor"] = None
                made.append(res)
                t = t + timedelta(minutes=by[sid]["minutes"])
            if flow.get("kid"):                                # kkprep01: the child of each visit, under the parent
                from . import salonkids as KS
                for r in made:
                    KS.visit_kid_named(conn, biz, "booking_chat", r["appointment"], flow["kid"])
    except Exception:                                          # noqa: BLE001 — taken meanwhile: nothing half-booked (one transaction)
        _set_flow(conv["id"], None)
        _send(biz, conv, "Ese horario se acaba de ocupar. Escriba «quiero una cita» y le enseño lo que hay libre.", http=http)
        return "answered"
    _set_flow(conv["id"], None)
    tz = ZoneInfo(biz["timezone"])
    from babel.dates import format_date, format_time
    lines = [f"✅ Listo, quedó apartado" + (f" para {flow['kid']}:" if flow.get("kid") else ":")]
    for r in made:
        a = r["appointment"]
        lines.append(f"• {split_name(r['service']['name'])[1]} · {format_date(a['starts_at'].astimezone(tz), 'EEE d MMM', locale='es')} "
                     f"{format_time(a['starts_at'].astimezone(tz), 'H:mm', locale='es')}")
    from . import bookpay as BP
    dep = BP.ask_deposit(biz, made[0]["appointment"]["id"], http=http, now=now, lang="es", actor="booking_chat") \
        if made and made[0]["appointment"].get("deposit_minor") else None
    if dep:                                                    # salonpay01: her own Mercado Pago link to hold the time
        amt = BP._money(biz, dep["amount_minor"])
        lines.append(f"\nPara confirmar su cita, pague el anticipo de {amt} en los próximos "
                     f"{int(biz.get('deposit_hold_minutes') or 30)} minutos aquí: {dep['url']}" if dep.get("url")
                     else f"\nPara confirmar su cita le indicamos cómo pagar el anticipo de {amt}.")
    skin = next((r["skin_token"] for r in made if r.get("skin_token")), None)
    if skin:
        from . import facial as FA
        lines.append(f"\nÚltimo paso: cuéntenos de su piel en menos de 3 minutos, en privado: {FA.base_url(biz)}/piel/{skin}")
    _send(biz, conv, "\n".join(lines), http=http)
    return "booked"
