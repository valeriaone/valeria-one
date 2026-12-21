"""Booking inside the chat — on WhatsApp, Messenger, Instagram, SMS, Telegram, anything.

A customer writes "quiero una cita" / "book" / "予約"… and the conversation walks them through it:
service -> day -> time -> (phone, if the channel doesn't give one) -> booked. WhatsApp shows tap-to-pick
lists; every other channel gets numbered options ("reply with a number"). Uses the same rules as the public
booking page (hours, notice, no double booking — checked again at the last second).

bk01 (v0.26): with a team, "With whom?" (anyone available, or a person); a table or a class asks "For how many people?"
(digits in any script, numbers in words in several languages); a deposit's pay link and the booking's policy come with
the confirmation.

sch01 (v0.23, chatcal.py): a day or time can also be written ("tomorrow at 10"); offer mode ("When works for you? Today
5:00–7:00 PM or tomorrow …") for a Marketplace pickup or anything else; the confirmation carries "Add to my calendar"
links; "can we do 7 instead?" / "cancel" move or free a booking made in this chat; the owner hears each of them.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from babel.dates import format_date, format_time
from sqlalchemy import select, update

from .. import blocks, db, money, packs
from . import Blocked, Invalid, NotFound, log
from . import booking as BK
from . import chatcal as CC
from .ai import detect_language

FLOW_MINUTES = 30
TRIGGERS = ("cita", "agendar", "reservar", "reservación", "reservacion", "turno", "book", "booking", "appointment",
            "reserve", "schedule", "agendamento", "marcar", "horário", "rendez-vous", "réserver", "reserver", "termin",
            "buchen", "mag-book", "magpa-book", "iskedyul", "janji", "pesan", "booking", "予約", "预约", "預約", "حجز", "موعد",
            "बुक", "अपॉइंटमेंट")
CANCEL = ("cancel", "cancelar", "salir", "exit", "stop", "parar", "annuler", "abbrechen", "kanselahin", "batal", "キャンセル",
          "取消", "إلغاء", "रद्द", "0")

P = {   # what the conversation says, per language (English fallback)
    "service": {"en": "Sure! What would you like to book?", "es": "¡Claro! ¿Qué le gustaría agendar?", "pt": "Claro! O que você quer agendar?",
                "fr": "Bien sûr ! Que souhaitez-vous réserver ?", "de": "Gern! Was möchten Sie buchen?", "fil": "Sige! Ano ang gusto mong i-book?",
                "id": "Tentu! Mau pesan apa?", "hi": "ज़रूर! आप क्या बुक करना चाहेंगे?", "ar": "بكل سرور! ماذا تودّ أن تحجز؟",
                "ja": "かしこまりました。ご予約内容をお選びください。", "zh": "好的！您想预约什么？"},
    "day": {"en": "Which day?", "es": "¿Qué día?", "pt": "Qual dia?", "fr": "Quel jour ?", "de": "Welcher Tag?", "fil": "Anong araw?",
            "id": "Hari apa?", "hi": "कौन सा दिन?", "ar": "أي يوم؟", "ja": "ご希望の日をお選びください。", "zh": "哪一天？"},
    "time": {"en": "What time?", "es": "¿A qué hora?", "pt": "Que horas?", "fr": "À quelle heure ?", "de": "Welche Uhrzeit?",
             "fil": "Anong oras?", "id": "Jam berapa?", "hi": "कितने बजे?", "ar": "في أي ساعة؟", "ja": "ご希望の時間をお選びください。", "zh": "几点？"},
    "phone": {"en": "Almost done — what's your phone number?", "es": "Ya casi: ¿cuál es su número de teléfono?",
              "pt": "Quase lá — qual é o seu telefone?", "fr": "Presque fini — quel est votre numéro de téléphone ?",
              "de": "Fast geschafft — wie lautet Ihre Telefonnummer?", "fil": "Halos tapos na — ano ang phone number mo?",
              "id": "Hampir selesai — berapa nomor telepon Anda?", "hi": "बस हो गया — आपका फ़ोन नंबर क्या है?",
              "ar": "اقتربنا — ما رقم هاتفك؟", "ja": "最後に、お電話番号を教えてください。", "zh": "快好了——请告诉我您的电话号码。"},
    "booked": {"en": "Booked! {what} — {when}. See you then.", "es": "¡Listo! {what} — {when}. Le esperamos.",
               "pt": "Agendado! {what} — {when}. Até lá.", "fr": "C’est réservé ! {what} — {when}. À bientôt.",
               "de": "Gebucht! {what} — {when}. Bis dann.", "fil": "Naka-book na! {what} — {when}. Kita-kits.",
               "id": "Sudah dipesan! {what} — {when}. Sampai jumpa.", "hi": "बुक हो गया! {what} — {when}। मिलते हैं।",
               "ar": "تم الحجز! {what} — {when}. نراك قريبًا.", "ja": "ご予約が完了しました。{what} — {when}。お待ちしております。",
               "zh": "预约成功！{what} — {when}。到时见。"},
    "taken": {"en": "That time was just taken. Please pick another:", "es": "Esa hora se acaba de ocupar. Elija otra:",
              "pt": "Esse horário acabou de ser ocupado. Escolha outro:", "fr": "Ce créneau vient d’être pris. Choisissez-en un autre :",
              "de": "Diese Uhrzeit ist gerade vergeben worden. Bitte wählen Sie eine andere:", "fil": "Nakuha na ang oras na iyon. Pumili ng iba:",
              "id": "Jam itu baru saja terisi. Pilih yang lain:", "hi": "यह समय अभी-अभी बुक हो गया। कोई दूसरा चुनें:",
              "ar": "حُجز هذا الموعد للتو. اختر موعدًا آخر:", "ja": "その時間はちょうど埋まりました。別の時間をお選びください。",
              "zh": "该时间刚被预约，请选择其他时间："},
    "none": {"en": "There are no free times right now — someone from the team will write to you.",
             "es": "No hay horarios libres por ahora; alguien del equipo le escribirá.",
             "pt": "Não há horários livres agora — alguém da equipe vai te escrever.",
             "fr": "Aucun créneau libre pour le moment — quelqu’un de l’équipe vous écrira.",
             "de": "Gerade sind keine Zeiten frei — jemand aus dem Team meldet sich.",
             "fil": "Walang bakanteng oras ngayon — may susulat sa iyo mula sa team.",
             "id": "Belum ada jadwal kosong — tim kami akan menghubungi Anda.",
             "hi": "अभी कोई समय खाली नहीं है — टीम से कोई आपको लिखेगा।",
             "ar": "لا توجد مواعيد متاحة الآن — سيتواصل معك أحد أفراد الفريق.",
             "ja": "現在空きがありません。スタッフからご連絡いたします。", "zh": "目前没有空闲时间——团队成员会联系您。"},
    "again": {"en": "Sorry, I didn't get that — reply with one of the numbers:", "es": "Perdón, no le entendí; responda con uno de los números:",
              "pt": "Desculpe, não entendi — responda com um dos números:", "fr": "Désolé, je n’ai pas compris — répondez avec un des numéros :",
              "de": "Entschuldigung, das habe ich nicht verstanden — antworten Sie mit einer der Nummern:",
              "fil": "Pasensya, hindi ko nakuha — sumagot ng isa sa mga numero:", "id": "Maaf, saya kurang paham — balas dengan salah satu nomor:",
              "hi": "माफ़ कीजिए, समझ नहीं आया — किसी एक नंबर से जवाब दें:", "ar": "عذرًا، لم أفهم — ردّ برقم من الأرقام:",
              "ja": "すみません、番号でお答えください。", "zh": "抱歉，我没看懂——请回复其中一个数字："},
    "bad_phone": {"en": "That number doesn't look right — please send it again.", "es": "Ese número no parece correcto; envíelo de nuevo.",
                  "pt": "Esse número não parece certo — envie de novo.", "fr": "Ce numéro ne semble pas correct — renvoyez-le.",
                  "de": "Die Nummer scheint nicht zu stimmen — bitte erneut senden.", "fil": "Mukhang mali ang numero — pakipadala ulit.",
                  "id": "Nomor itu sepertinya salah — kirim lagi ya.", "hi": "यह नंबर सही नहीं लगता — कृपया फिर से भेजें।",
                  "ar": "يبدو أن الرقم غير صحيح — أرسله مرة أخرى.", "ja": "番号が正しくないようです。もう一度お送りください。",
                  "zh": "号码似乎不对——请重新发送。"},
    "cancelled": {"en": "No problem — cancelled. Write anytime.", "es": "Sin problema, cancelado. Escríbanos cuando quiera.",
                  "pt": "Sem problema — cancelado. Escreva quando quiser.", "fr": "Pas de souci — annulé. Écrivez quand vous voulez.",
                  "de": "Kein Problem — abgebrochen. Schreiben Sie jederzeit.", "fil": "Walang problema — kinansela. Sumulat kahit kailan.",
                  "id": "Tidak masalah — dibatalkan. Hubungi kapan saja.", "hi": "कोई बात नहीं — रद्द किया। कभी भी लिखें।",
                  "ar": "لا مشكلة — تم الإلغاء. راسلنا في أي وقت.", "ja": "承知しました。キャンセルしました。いつでもご連絡ください。",
                  "zh": "没问题——已取消。随时联系我们。"},
    "hint": {"en": "Sorry, I didn't get that. Reply with a number, or write what you're looking for (for example «haircut»). "
                   "To stop, write «exit».",
             "es": "Perdón, no le entendí. Responda con un número, o escriba lo que busca (por ejemplo «corte»). "
                   "Para salir, escriba «salir»."},
    "narrow": {"en": "I found these — which one?", "es": "Encontré estos, ¿cuál le gustaría?"},
    "kid": {"en": "Who is the visit for? Write the child's name.", "es": "¿Para quién es la cita? Escriba el nombre del niño o niña."},
    "handover": {"en": "I'll pass your message to the team; they'll write to you shortly.",
                 "es": "Le paso su mensaje al equipo; le escriben en un momento."},
    "pick": {"en": "Choose", "es": "Elegir", "pt": "Escolher", "fr": "Choisir", "de": "Auswählen", "fil": "Pumili", "id": "Pilih",
             "hi": "चुनें", "ar": "اختر", "ja": "選ぶ", "zh": "选择"},
}


def say(key: str, lang: str, **kw) -> str:
    row = P[key]
    return (row.get(lang) or row["en"]).format(**kw)


_CJK_NUM = {"一": 1, "二": 2, "两": 2, "兩": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}
_WORD_NUM = {w: i for i, ws in enumerate((
    (), ("one", "uno", "una", "um", "uma", "un", "une", "eins", "ein", "eine", "isa", "satu", "एक", "واحد"),
    ("two", "dos", "dois", "duas", "deux", "zwei", "dalawa", "dua", "दो", "اثنين", "اثنان"),
    ("three", "tres", "três", "trois", "drei", "tatlo", "tiga", "तीन", "ثلاثة"),
    ("four", "cuatro", "quatro", "quatre", "vier", "apat", "empat", "चार", "أربعة", "اربعة"),
    ("five", "cinco", "cinq", "fünf", "funf", "lima", "पांच", "पाँच", "خمسة"),
    ("six", "seis", "sechs", "anim", "enam", "छह", "ستة"),
    ("seven", "siete", "sete", "sept", "sieben", "pito", "tujuh", "सात", "سبعة"),
    ("eight", "ocho", "oito", "huit", "acht", "walo", "delapan", "आठ", "ثمانية"),
    ("nine", "nueve", "nove", "neuf", "neun", "siyam", "sembilan", "नौ", "تسعة"),
    ("ten", "diez", "dez", "dix", "zehn", "sampu", "sepuluh", "दस", "عشرة"))) for w in ws}


def party_in(text: str) -> int | None:
    """How many people a customer wrote: "4", "para 4 personas", "٤", "४", "４人", "四人", "we are three"."""
    t = (text or "").strip().lower()
    m = re.search(r"\d+", t)                                  # any script's digits (Arabic-Indic, Devanagari, full-width…)
    if m:
        try:
            return int(m.group())
        except ValueError:
            return None
    for ch in t:
        if ch in _CJK_NUM:
            return _CJK_NUM[ch]
    for w in re.split(r"[\s,.!?¿¡;:()'\"]+", t):
        if w in _WORD_NUM:
            return _WORD_NUM[w]
    return None


def holds(flow: dict | None, now: datetime) -> bool:
    """A booking question is waiting for its answer (an open offer of times doesn't hold the chat: other answers run)."""
    return bool(flow) and flow.get("step") != "offer" and not flow.get("loose") and datetime.fromisoformat(flow["expires"]) >= now


def wants_booking(text: str) -> bool:
    t = (text or "").lower()
    return any(w in t for w in TRIGGERS)


def _numbered(lines: list[str]) -> str:
    return "\n".join(f"{i}) {x}" for i, x in enumerate(lines, 1))


_STOP = {"de", "del", "la", "el", "los", "las", "lo", "un", "una", "y", "o", "a", "al", "en", "con", "para", "por",
         "me", "mi", "mis", "se", "su", "sus", "que", "quiero", "quisiera", "queria", "necesito", "gustaria", "hacer", "hacerme",
         "cita", "citas", "agendar", "reservar", "apartar", "favor", "hola", "buenas", "buenos", "dias", "tardes", "noches",
         "gracias", "si", "no", "ok", "porfa", "pf", "opcion", "numero", "servicio", "servicios", "the", "an", "and", "or", "for",
         "to", "of", "my", "me", "i", "want", "would", "like", "need", "get", "book", "booking", "appointment", "please", "hi",
         "hello", "thanks", "yes", "option", "number", "service", "services"}
_ORD = {"primero": 1, "primera": 1, "first": 1, "segundo": 2, "segunda": 2, "second": 2, "tercero": 3, "tercera": 3,
        "third": 3, "cuarto": 4, "cuarta": 4, "fourth": 4, "quinto": 5, "quinta": 5, "fifth": 5}
_QWORDS = ("cuanto", "cuantos", "cuanta", "cuantas", "precio", "precios", "cuesta", "cuestan", "costo", "costos", "cobran",
           "horario", "horarios", "abren", "cierran", "donde", "ubicacion", "direccion", "how", "much", "price", "prices",
           "cost", "where", "hours", "open")
_QSTART = ("que ", "como ", "cual ", "cuales ", "cuando ", "por que ", "porque ", "tienen ", "hay ", "hacen ", "aceptan ",
           "what ", "how ", "which ", "when ", "why ", "do you ", "can i ", "is there ", "are you ")


def _norm(text: str) -> str:
    """Lower case, no accents (ñ → n: «unas» = «uñas»), no punctuation: «¿Corte de Cabello?» -> «corte de cabello»."""
    import unicodedata
    t = (text or "").lower()
    t = "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn")
    return " ".join(re.split(r"[^\w]+", t)).strip()


def _words(text: str) -> list[str]:
    out = []
    for w in _norm(text).split():
        if w in _STOP or w.isdigit() or len(w) < 3:
            continue
        out.append(w[:-2] if len(w) > 5 and w.endswith("es") else w[:-1] if len(w) > 4 and w.endswith("s") else w)
    return out


def _score(words: list[str], title: str) -> int:
    tw = _words(title)
    return sum(1 for w in words if any(t == w or (len(w) >= 4 and t.startswith(w)) or (len(t) >= 4 and w.startswith(t)) for t in tw))


def _best(text: str, items: list[dict], key: str = "title") -> list[dict]:
    """The items whose words best match what the customer wrote (all of them when tied); [] when nothing matches."""
    words = _words(text)
    if not words:
        return []
    scored = [(_score(words, it[key]), it) for it in items]
    top = max((s for s, _ in scored), default=0)
    return [it for s, it in scored if s and s == top]


def is_question(text: str) -> bool:
    """«¿Cuánto cuesta?», «cuantos», «what time do you open» — a question, not a pick from the list."""
    t = _norm(text)
    if "?" in (text or "") or "¿" in (text or ""):
        return True
    return any(w in t.split() for w in _QWORDS) or (t + " ").startswith(_QSTART)


def _choose(text: str, options: list[dict], prefix: bool = True, words: bool = True) -> dict | None:
    """By number ("2", "el 2", "opción 2", "dos", "la segunda"), by the tapped title, by the start of a title, or by its
    words when only one option fits («corte de dama.»). Not for offered times (prefix=False): "tomorrow" is a day to look
    at, not the first time tomorrow."""
    t = (text or "").strip()
    m = re.match(r"^\s*(\d{1,2})\b", t) if prefix else re.fullmatch(r"\s*(\d{1,2})\s*[.)]?\s*", t)
    if prefix and not m:                                       # «el 2», «opción 3», «#4», «número 1»
        m = re.fullmatch(r"\s*(?:el|la|opci[oó]n|option|n[uú]mero|number|no\.?|#)\s*#?\s*(\d{1,2})\s*[.)!]?\s*", t, re.I)
    if m and 1 <= int(m.group(1)) <= len(options):
        return options[int(m.group(1)) - 1]
    low = t.lower()
    for o in options:
        if low and (low in (o["title"].lower(), o["title"].lower()[:24])                    # a WhatsApp list tap: its title, cut at 24
                    or (prefix and len(low) >= 3 and o["title"].lower().startswith(low))):
            return o
    if not prefix:
        return None
    n = _norm(t)
    for o in options:                                          # the title without accents / punctuation: «corte de dama.»
        if n and n in (_norm(o["title"]), _norm(o["title"][:24])):
            return o
    ws = n.split()
    if 1 <= len(ws) <= 3:                                      # «dos», «el segundo», «la tercera»
        k = next((_WORD_NUM.get(w) or _ORD.get(w) for w in reversed(ws) if w not in _STOP and (_WORD_NUM.get(w) or _ORD.get(w))), None)
        if k and 1 <= k <= len(options) and all(w in _STOP or w in _WORD_NUM or w in _ORD for w in ws):
            return options[k - 1]
    if not words:
        return None
    best = _best(t, options)
    return best[0] if len(best) == 1 else None


def handle(business_id: UUID, conversation_id: UUID, now: datetime | None = None, http=None, ongoing: bool = False) -> str:
    """Called after a customer's message. Returns: off | not_booking | asked | booked | moved | cancelled | none | failed.
    ongoing: only a booking already under way in this chat (a question asked, times offered, a booking to move or
    cancel) — nothing new starts (autoreply runs this before the Marketplace answers)."""
    from . import contacts as C
    from . import inbox as X
    now = now or datetime.now(timezone.utc)
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == business_id)).mappings().one())
        if not biz["booking_enabled"] or not blocks.on(biz, "calendar"):
            return "off"
        CV, M = db.conversations, db.messages
        conv = dict(conn.execute(select(CV).where(CV.c.id == conversation_id, CV.c.business_id == business_id)).mappings().one())
        last = conn.execute(select(M.c.id, M.c.direction, M.c.body, M.c.transcript).where(M.c.conversation_id == conversation_id)
                            .order_by(M.c.created_at.desc()).limit(1)).first()
        if not last or last.direction != "in":
            return "not_booking"
        text = last.body or last.transcript or ""                # wa69: a voice note books too (its words, as her AI heard them)
        flow = conv.get("flow") or None
        if flow and datetime.fromisoformat(flow["expires"]) < now:
            flow = None
        if flow and flow.get("seen") == str(last.id):           # chatfix01: this message was already let through to the answers
            return "not_booking"
        intent, ap = None, None                                # sch01: "can we do 7 instead?" / "cancel" a booking made here
        if not flow:
            ap = CC.upcoming(conn, business_id, conversation_id, now)
            if ap:                                             # "change" only with a day or time in it (else the usual answers)
                intent = "cancel" if CC.is_cancel(text) else "change" if CC.is_change(text) and \
                    CC.parse(text, now.astimezone(ZoneInfo(biz["timezone"])).date(), loose=True) else None
        from . import servicenotes as SNS                      # wa69: «lo mismo que la vez pasada»
        repeat = None if flow or ongoing else (SNS.last_done(conn, business_id, conv["contact_id"]) if SNS.wants_repeat(text) else None)
        if not flow and not intent and not repeat and (ongoing or not wants_booking(text)):
            return "not_booking"
        from .ai import person_talking
        if person_talking(conn, dict(conv), now):         # human02: flagged chats keep their booking chat
            return "not_booking"
        contact = C.get(conn, business_id, conv["contact_id"])
        svcs = BK.services(conn, business_id, active_only=True)
    lang = (flow or {}).get("lang") or detect_language(text) or biz["language"]
    lang = lang if lang in P["service"] else "en"
    pack = packs.country(biz["country"])
    tz = ZoneInfo(biz["timezone"])
    loc = pack.locale if pack.locale.startswith(lang) else lang

    # bookfix01: a day/time said BEFORE the day step («un facial el sábado a las 11») is kept in the flow ("said") and
    # used when the day is asked, instead of asking for it again
    wish = text if not flow and CC.parse(text, now.astimezone(tz).date()) else None
    carry = (flow or {}).get("said") or wish

    def reply(body: str, options: list[dict] | None = None, new_flow: dict | None = ...) -> str:
        if isinstance(new_flow, dict) and carry and "said" not in new_flow:
            new_flow = {**new_flow, "said": carry}
        if options:
            body = body + "\n\n" + _numbered([o["title"] + (f" · {o['description']}" if o.get("description") else "") for o in options])
            options = [{**o, "button": say("pick", lang)} for o in options]
        try:
            X.send(biz, "booking_chat", contact_id=conv["contact_id"], body=body, channel_account_id=conv["channel_account_id"],
                   options=options or None, http=http, now=now)
        except Blocked:
            return "failed"
        if new_flow is not ...:
            with db.tx() as conn:
                conn.execute(update(db.conversations).where(db.conversations.c.id == conversation_id).values(flow=new_flow))
        return "asked"

    def expires():
        return (now + timedelta(minutes=FLOW_MINUTES)).isoformat()

    if flow and flow.get("step") == "offer":
        return _offer_step(biz, conv, flow, text, lang, reply, now, http)
    if intent:
        return _change(biz, conv, ap, intent, text, lang, reply, now, http)
    if flow and (text.strip().lower() in CANCEL or _norm(text) in CANCEL):
        reply(say("cancelled", lang), new_flow=None)
        return "cancelled"
    if not svcs:
        return "not_booking"
    svc_opts = [{"id": str(s["id"]), "title": s["name"],
                 "description": (money.fmt(s["price_minor"], biz["currency"], pack.locale) + " · " if s["price_minor"] is not None else "")
                 + f"{s['minutes']} min"} for s in svcs][:10]

    def who(fl: dict | None) -> dict:                          # bk01: the person picked (anyone) and the party
        fl = fl or {}
        return {"staff": None if fl.get("staff") in (None, "any") else fl["staff"], "party": int(fl.get("party") or 1)}

    def days_for(service_id: str, fl: dict | None = None):
        with db.tx() as conn:
            ds = BK.open_days(conn, biz, UUID(service_id), now, limit=10, **who(fl))
        return [{"id": d.isoformat(), "title": format_date(d, "EEE d MMM", locale=loc)} for d in ds]

    def times_for(service_id: str, day: str, fl: dict | None = None):
        svc = next((x for x in svcs if str(x["id"]) == service_id), None)
        left = {}
        with db.tx() as conn:
            if svc and svc["capacity"] > 1:                    # bk01: a class / a table: "9:00 AM · 3 left"
                left, _ = BK.spots(conn, biz, UUID(service_id), date.fromisoformat(day), now, **who(fl))
                ts = list(left)
            else:
                ts = BK.slots(conn, biz, UUID(service_id), date.fromisoformat(day), now, **who(fl))
        step = max(1, len(ts) // 10 + (1 if len(ts) % 10 else 0)) if len(ts) > 10 else 1
        ts = ts[::step][:10]
        return [{"id": t.isoformat(), "title": format_time(t.astimezone(tz), "short", locale=loc)
                 + (" · " + CC._t("bkg_left", lang).format(n=left[t]) if t in left else "")} for t in ts]

    def day_prompt(service_id: str, title: str, fl: dict | None = None) -> str:
        """"Corte — Which day?" + (sch01) the free stretches of the first days, so a time can be written straight away."""
        svc = next((x for x in svcs if str(x["id"]) == service_id), None)
        with db.tx() as conn:
            got = CC.offer(conn, biz, svc["minutes"], lang, now, service=svc, **who(fl)) if svc else None
        return f"{title} — {say('day', lang)}" + ("\n" + _dot(CC._t("sc_free", lang).format(windows=got[0])) if got else "")

    def by_time(fl: dict, said: dict | None) -> str | None:
        """sch01: a day and/or time in words → book it (free), offer that day's times, or morning/evening; None = no use."""
        svc = next((s for s in svcs if str(s["id"]) == fl["service"]), None)
        if not svc or not said:
            return None
        with db.tx() as conn:
            r = CC.resolve(conn, biz, svc["minutes"], said, now, service=svc, **who(fl))
        if r and r[0] == "at":
            fl = {**fl, "day": r[1].astimezone(tz).date().isoformat(), "start": r[1].isoformat()}
            if _ask_kid(biz, svcs, fl):                        # kkprep01
                return reply(say("kid", lang), new_flow={**fl, "step": "kid", "options": [], "expires": expires()})
            if not contact.get("phone"):
                return reply(say("phone", lang), new_flow={**fl, "step": "phone", "options": [], "expires": expires()})
            return _finish(biz, conv, contact, fl, lang, loc, tz, reply, now, http)
        if r and r[0] == "ampm":
            o = [{"id": x.isoformat(), "title": CC.when(biz, x, lang, now)} for x in r[1]]
            return reply(CC._t("sc_ampm", lang), o, {**fl, "step": "time", "day": r[1][0].astimezone(tz).date().isoformat(),
                                                     "options": o, "expires": expires()})
        if r and r[0] in ("day", "busy") and r[1]:
            d = r[1] if r[0] == "day" else r[1].astimezone(tz).date()
            o = times_for(fl["service"], d.isoformat(), fl)
            if o:
                head = say("time", lang) if r[0] == "day" else CC._t("sc_busy", lang).format(when=CC.when(biz, r[1], lang, now))
                return reply(head, o, {**fl, "step": "time", "day": d.isoformat(), "options": o, "expires": expires()})
        return None

    def advance(fl: dict, title: str) -> str:
        """bk01: after the service — "With whom?" (a team: anyone, or a person), "For how many people?" (a table, a class),
        then the day (as before when neither is asked)."""
        svc = next((x for x in svcs if str(x["id"]) == fl["service"]), None)
        if svc and "staff" not in fl:
            with db.tx() as conn:
                people = BK.eligible(conn, biz, svc)
            if len(people) > 1:
                o = ([{"id": "any", "title": CC._t("bkg_anyone", lang)[:24]}]
                     + [{"id": str(x["id"]), "title": x["name"][:24]} for x in people][:9])
                return reply(f"{title} — {CC._t('bkg_who_q', lang)}", o, {**fl, "step": "staff", "options": o, "expires": expires()})
        if svc and svc["ask_party"] and "party" not in fl:
            return reply(CC._t("bkg_party_q", lang), new_flow={**fl, "step": "party", "options": [], "expires": expires()})
        wished = fl.get("said") or carry                       # bookfix01: the day/time they already said
        if wished:
            fl = {**fl, "said": None}
            got = by_time(fl, CC.parse(wished, now.astimezone(tz).date()))
            if got:
                return got
        o = days_for(fl["service"], fl)
        if not o:
            return reply(say("none", lang), new_flow=None) and "none"
        return reply(day_prompt(fl["service"], title, fl), o, {**fl, "step": "day", "options": o, "expires": expires()})

    from . import salonchat as SC                             # wa69: a menu longer than a WhatsApp list → by category first
    cats = SC.categories(svcs) if len(svcs) > 10 else {}
    def cat_opts(cat: str) -> list[dict]:
        return [{"id": str(s["id"]), "title": SC.split_name(s["name"])[1][:24],
                 "description": (money.fmt(s["price_minor"], biz["currency"], pack.locale) + " · " if s["price_minor"] is not None else "")
                 + f"{s['minutes']} min"} for s in cats.get(cat, [])][:10]
    if not flow and repeat:
        return advance({"lang": lang, "service": str(repeat["service_id"]), "expires": expires()},
                       SC.split_name(repeat["title"])[1] + (" (como la última vez)" if lang == "es" else " (same as last time)"))
    def by_words(fl: dict | None):
        """chatfix01: the services her words name, across the whole menu («corte de cabello» → the 3 haircuts)."""
        if not svcs:
            return []
        return _best(text, [{"id": str(s["id"]), "title": s["name"]} for s in svcs])

    def narrowed(found: list[dict], fl: dict | None) -> str:
        if len(found) == 1:
            svc = next(x for x in svcs if str(x["id"]) == found[0]["id"])
            return advance({"lang": lang, "service": found[0]["id"], "expires": expires()}, SC.split_name(svc["name"])[1])
        ids = [f["id"] for f in found]
        o = [x for x in svc_opts_all if x["id"] in ids][:10]
        return reply(say("narrow", lang), o, {**(fl or {}), "step": "service", "lang": lang, "options": o, "miss": 0,
                                              "loose": False, "expires": expires()})

    svc_opts_all = [{"id": str(s["id"]), "title": SC.split_name(s["name"])[1][:24] if cats else s["name"],
                     "description": (money.fmt(s["price_minor"], biz["currency"], pack.locale) + " · " if s["price_minor"] is not None else "")
                     + f"{s['minutes']} min"} for s in svcs]
    if not flow and not repeat and len(svc_opts) > 1:
        found = by_words(None)
        if found and len(found) <= 10:
            return narrowed(found, None)
    if not flow:
        if len(svc_opts) == 1:
            return advance({"lang": lang, "service": svc_opts[0]["id"], "expires": expires()}, svc_opts[0]["title"])
        if len(cats) > 1:
            co = [{"id": "cat:" + c, "title": c[:24], "description": f"{len(v)} " + ("servicios" if lang == "es" else "services")}
                  for c, v in cats.items()][:10]
            with db.tx() as conn:
                last = SNS.last_done(conn, business_id, conv["contact_id"])
            if last:                                           # wa69: a returning client, first option = what she had last time
                co = [{"id": "rep:" + str(last["service_id"]), "title": ("Lo de la vez pasada" if lang == "es" else "Same as last time")[:24],
                       "description": SC.split_name(last["title"])[1][:72]}] + co[:9]
            return reply(say("service", lang), co, {"step": "category", "lang": lang, "options": co, "expires": expires()})
        return reply(say("service", lang), svc_opts, {"step": "service", "lang": lang, "options": svc_opts, "expires": expires()})

    step, opts = flow["step"], flow.get("options", [])

    def let_through() -> bool:
        """chatfix01: a question, or the 2nd thing in a row that isn't an answer → her AI / answers take this message
        (the question stays open for a number); the first miss gets one hint. Never the same line twice."""
        miss = int(flow.get("miss") or 0)
        if not (miss or is_question(text)):
            return False
        with db.tx() as conn:
            conn.execute(update(db.conversations).where(db.conversations.c.id == conversation_id).values(
                flow={**flow, "miss": miss + 1, "loose": True, "seen": str(last.id), "expires": expires()}))
        return True
    if step == "party":                                        # bk01: "for how many?"
        svc = next((x for x in svcs if str(x["id"]) == flow["service"]), None)
        n = party_in(text)
        try:
            n = BK.party_of(svc, n) if svc and n else None
        except Invalid:
            n = None
        if not n:
            if let_through():
                return "pass"
            top = min(int(svc["max_party"] or svc["capacity"]), int(svc["capacity"])) if svc else 1
            return reply(CC._t("bkg_party_again", lang).format(max=top), new_flow={**flow, "miss": 1, "expires": expires()})
        flow = {k: v for k, v in flow.items() if k not in ("miss", "loose", "seen")}
        return advance({**flow, "party": n}, svc["name"])
    if step == "kid":                                          # kkprep01: «Se llama Sofía» → Sofía, then the phone or done
        from . import salonkids as KS
        kid = KS.kid_from_text(text)
        if not kid:
            if let_through():
                return "pass"
            return reply(say("kid", lang), new_flow={**flow, "miss": 1, "expires": expires()})
        flow = {**{k: v for k, v in flow.items() if k not in ("miss", "loose", "seen")}, "kid": kid}
        if not (contact.get("phone")):
            return reply(say("phone", lang), new_flow={**flow, "step": "phone", "options": [], "expires": expires()})
        return _finish(biz, conv, contact, flow, lang, loc, tz, reply, now, http)
    if step == "phone":
        from .. import phones
        try:
            e164 = phones.e164(text, pack)
        except phones.BadPhone:
            if let_through():
                return "pass"
            return reply(say("bad_phone", lang), new_flow={**flow, "miss": 1, "expires": expires()})
        flow = {**{k: v for k, v in flow.items() if k not in ("miss", "loose", "seen")}, "phone": e164}
        return _finish(biz, conv, contact, flow, lang, loc, tz, reply, now, http)
    menu = step in ("category", "service")
    pick = _choose(text, opts, words=not menu)                 # a number / a tap / a title first
    if not pick and menu and is_question(text) and let_through():   # «¿cuánto cuesta el corte?»: answered, list stays
        return "pass"
    if not pick and menu:                                      # chatfix01: then her words, across the whole menu
        found = by_words(flow)
        if found and len(found) <= 10:
            return narrowed(found, {k: v for k, v in flow.items() if k not in ("miss", "loose", "seen")})
        pick = _choose(text, opts)
    if pick:
        flow = {k: v for k, v in flow.items() if k not in ("miss", "loose", "seen")}
    if not pick and step in ("day", "time"):                   # sch01: "tomorrow at 10" instead of a number
        svc = next((s for s in svcs if str(s["id"]) == flow["service"]), None)
        said = CC.parse(text, now.astimezone(tz).date(), loose=step == "time") if svc else None
        if said and step == "time" and not said["day"]:
            said = {**said, "day": date.fromisoformat(flow["day"])}
        got = by_time(flow, said)
        if got:
            return got
    if not pick:                                               # chatfix01: never the same line twice
        if let_through():
            return "pass"
        return reply(say("hint", lang), opts, {**flow, "miss": 1, "expires": expires()})
    if step == "category" and pick["id"].startswith("rep:"):   # wa69: same as last time
        svc = next((x for x in svcs if str(x["id"]) == pick["id"][4:]), None)
        if svc:
            return advance({"lang": lang, "service": str(svc["id"]), "expires": expires()}, SC.split_name(svc["name"])[1])
    if step == "category":                                     # wa69: the services of that category
        o = cat_opts(pick["id"][4:])
        return reply(say("service", lang), o, {**flow, "step": "service", "options": o, "expires": expires()})
    if step == "service":
        return advance({"lang": lang, "service": pick["id"], "expires": expires()}, pick["title"])
    if step == "staff":                                        # bk01: anyone, or this person
        svc = next((x for x in svcs if str(x["id"]) == flow["service"]), None)
        return advance({**flow, "staff": pick["id"]}, svc["name"] if svc else "")
    if step == "day":
        o = times_for(flow["service"], pick["id"], flow)
        if not o:
            o2 = days_for(flow["service"], flow)
            return reply(say("taken", lang), o2, {**flow, "options": o2, "expires": expires()})
        return reply(say("time", lang), o, {**flow, "step": "time", "day": pick["id"], "options": o, "expires": expires()})
    if step == "time":
        flow = {**flow, "start": pick["id"]}
        if _ask_kid(biz, svcs, flow):                          # kkprep01: a kids' salon asks whose visit it is
            return reply(say("kid", lang), new_flow={**flow, "step": "kid", "options": [], "expires": expires()})
        if not (contact.get("phone")):
            return reply(say("phone", lang), new_flow={**flow, "step": "phone", "options": [], "expires": expires()})
        return _finish(biz, conv, contact, flow, lang, loc, tz, reply, now, http)
    return "not_booking"


def _dot(s: str) -> str:
    """bookfix01: «6:50 p.m.» + the sentence's own period → «6:50 p.m.», never «p.m..»."""
    return re.sub(r"\.\.(?=\s|$)", ".", s)


def nudge(business_id: UUID, conversation_id: UUID, http=None, now: datetime | None = None) -> str:
    """chatfix01: a message let through to the answers, and nothing answered it (no AI, paused, no saved answer).
    The first time: the hint with the list; after that the booking question closes and the team is told — the customer
    is never left with silence or the same line again. -> asked | handed | off."""
    from . import answers
    from . import inbox as X
    now = now or datetime.now(timezone.utc)
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == business_id)).mappings().one())
        conv = dict(conn.execute(select(db.conversations).where(db.conversations.c.id == conversation_id,
                                                                db.conversations.c.business_id == business_id)).mappings().one())
    flow = conv.get("flow") or None
    if not flow or not flow.get("loose"):
        return "off"
    lang = flow.get("lang") or biz["language"] or "en"
    lang = lang if lang in P["service"] else "en"
    opts = flow.get("options") or []
    if int(flow.get("miss") or 0) >= 2:
        body, options, new = say("handover", lang), None, None
    else:
        body = say("hint", lang) + ("\n\n" + _numbered([o["title"] for o in opts]) if opts else "")
        options, new = ([{**o, "button": say("pick", lang)} for o in opts] or None), flow
    try:
        X.send(biz, "booking_chat", contact_id=conv["contact_id"], body=body, channel_account_id=conv["channel_account_id"],
               options=options, http=http, now=now)
    except Blocked:
        return "off"
    with db.tx() as conn:
        conn.execute(update(db.conversations).where(db.conversations.c.id == conversation_id).values(flow=new))
        if new is None:
            q = conn.execute(select(db.messages.c.body, db.messages.c.transcript).where(
                db.messages.c.conversation_id == conversation_id, db.messages.c.direction == "in")
                .order_by(db.messages.c.created_at.desc()).limit(1)).first()
            answers.tell_owner(conn, biz, conv, (q.body or q.transcript or "") if q else "")
    return "handed" if new is None else "asked"


def _ask_kid(biz: dict, svcs: list[dict], flow: dict) -> bool:
    from . import salonkids as KS
    svc = next((x for x in svcs if str(x["id"]) == flow.get("service")), None)
    return not flow.get("kid") and bool(svc) and KS.wants_kid(biz, [svc["name"]])


def _finish(biz, conv, contact, flow, lang, loc, tz, reply, now, http=None) -> str:
    staff = None if flow.get("staff") in (None, "any") else flow["staff"]
    party = int(flow.get("party") or 1)
    try:
        with db.tx() as conn:
            res = BK.book(conn, biz, service_id=UUID(flow["service"]), starts_at=datetime.fromisoformat(flow["start"]),
                          name=contact.get("name") or "—", phone=flow.get("phone") or contact.get("phone") or "", now=now,
                          conversation_id=conv["id"], staff_id=staff, party=party)
            log(conn, biz["id"], "booking.chat", "booking_chat", res["appointment"]["id"], {"conversation_id": str(conv["id"])})
            if flow.get("kid"):                                # kkprep01: the child of this visit, under the parent
                from . import salonkids as KS
                KS.visit_kid_named(conn, biz, "booking_chat", res["appointment"], flow["kid"])
    except Invalid as e:
        if e.field == "starts_at":
            with db.tx() as conn:
                ts = BK.slots(conn, biz, UUID(flow["service"]), date.fromisoformat(flow["day"]), now, staff=staff, party=party)[:10]
            o = [{"id": t.isoformat(), "title": format_time(t.astimezone(tz), "short", locale=loc)} for t in ts]
            reply(say("taken", lang), o, {**flow, "step": "time", "options": o})
            return "asked"
        reply(say("bad_phone", lang), new_flow={**flow, "step": "phone", "options": []})
        return "asked"
    except NotFound:
        reply(say("none", lang), new_flow=None)
        return "none"
    a = res["appointment"]
    when = format_date(a["starts_at"].astimezone(tz), "EEEE d MMMM", locale=loc) + " · " + format_time(a["starts_at"].astimezone(tz), "short", locale=loc)
    what = res["service"]["name"]                              # bk01: "Corte · with Ana", "Mesa · for 4"
    if res.get("staff"):
        what += " · " + CC._t("bkg_with", lang).format(name=BK.first_name(res["staff"]))
    if a["party"] > 1:
        what += " · " + CC._t("bkg_for", lang).format(n=a["party"])
    if flow.get("kid"):
        what += (" · para " if lang.startswith("es") else " · for ") + flow["kid"]
    from . import bookpay as BP
    money_lines = ""
    if a["deposit_minor"] or a["fee_minor"]:                   # bk01: the deposit's own pay link, and the policy in words
        got = BP.ask_deposit(biz, a["id"], http=http, now=now, lang=lang, actor="booking_chat")
        money_lines = "\n".join(x for x in [BP.deposit_words(biz, got, lang)] + BP.policy_lines(biz, a, lang) if x)
    skin = ""
    if res.get("skin_token"):                                  # facial01: health questions go through a private link, never the chat
        from .. import config
        from . import facial as FA
        url = f"{FA.base_url(biz)}/piel/{res['skin_token']}"
        skin = (f"Último paso: cuéntenos de su piel en menos de 3 minutos, en privado, para prepararle la cabina: {url}"
                if lang.startswith("es") else f"Last step: tell us about your skin in under 3 minutes, privately, so your room is ready: {url}?hl=en")
    tail = "\n\n".join(x for x in (skin, money_lines, CC.add_lines(biz, a, lang), CC._t("sc_change_hint", lang)) if x)   # sch01: into their calendar
    reply(say("booked", lang, what=what, when=when) + ("\n\n" + tail if tail else ""), new_flow=None)
    CC.tell_owner(biz, "sc_ping_booked", a, dedupe=f"sch:booked:{a['id']}", http=http, now=now)
    return "booked"


# ---------------------------------------------------------------- sch01: offer mode, moving and cancelling in the chat
def offer_flow(conn, biz: dict, conversation_id: UUID, *, what: str, minutes: int, lang: str, now: datetime,
               item_id=None, location: str | None = None, move=None) -> tuple[str, list[dict]] | None:
    """Open an offer of free times in this chat (inside the caller's transaction) -> (the sentence, the tap options), or
    None when nothing is free. The caller sends it (marketplace.py puts it in the item's first answer)."""
    got = CC.offer(conn, biz, minutes, lang, now, ignore=UUID(str(move)) if move else None, **_want_for(conn, biz, move))
    if not got:
        return None
    text, opts = got
    flow = {"step": "offer", "lang": lang, "what": what, "minutes": minutes, "item": str(item_id) if item_id else None,
            "location": location, "move": str(move) if move else None, "options": opts,
            "expires": (now + timedelta(hours=CC.OFFER_HOURS)).isoformat()}
    conn.execute(update(db.conversations).where(db.conversations.c.id == conversation_id, db.conversations.c.business_id == biz["id"])
                 .values(flow=flow))
    return _dot(CC._t("sc_offer", lang).format(windows=text)) + " " + CC._t("sc_offer_how", lang), opts


def start_offer(business_id: UUID, conversation_id: UUID, *, minutes: int, what: str | None = None, item_id=None,
                location: str | None = None, lang: str | None = None, http=None, now: datetime | None = None) -> str:
    """Offer mode for anything (a home to see, a sofa to pick up, an estimate): "When works for you? …" in the chat, the
    customer's answer books it. `what` names it in both calendars; without it, the kit's own word (Showing, Pickup,
    Visit, Appointment…). -> asked | none | off | failed."""
    from . import inbox as X
    now = now or datetime.now(timezone.utc)
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == business_id)).mappings().one())
        if not biz["booking_enabled"] or not blocks.on(biz, "calendar"):
            return "off"
        conv = dict(conn.execute(select(db.conversations).where(db.conversations.c.id == conversation_id,
                                                                db.conversations.c.business_id == business_id)).mappings().one())
        lang = lang if lang in P["service"] else biz["language"] if biz["language"] in P["service"] else "en"
        what = what or blocks.word(biz, "appointment", biz["language"])
        got = offer_flow(conn, biz, conversation_id, what=what, minutes=minutes, lang=lang, now=now, item_id=item_id, location=location)
    if not got:
        return "none"
    body, opts = got
    try:
        X.send(biz, "booking_chat", contact_id=conv["contact_id"], body=body + "\n\n" + _numbered([o["title"] for o in opts]),
               channel_account_id=conv["channel_account_id"], options=[{**o, "button": say("pick", lang)} for o in opts], http=http, now=now)
    except Blocked:
        return "failed"
    return "asked"


def _want_for(conn, biz: dict, appt_id) -> dict:
    """bk01: offering times to move a booking: its own person, service and party (nothing for a new offer)."""
    if not appt_id:
        return {}
    r = conn.execute(select(db.appointments).where(db.appointments.c.business_id == biz["id"],
                                                   db.appointments.c.id == UUID(str(appt_id)))).mappings().first()
    return CC.want_of(conn, biz, dict(r)) if r else {}


def _appt(business_id: UUID, appt_id) -> dict | None:
    AP = db.appointments
    with db.tx() as conn:
        r = conn.execute(select(AP).where(AP.c.business_id == business_id, AP.c.id == UUID(str(appt_id)),
                                          AP.c.status.in_(("booked", "confirmed")))).mappings().first()
    return dict(r) if r else None


def _offer_step(biz, conv, flow, text, lang, reply, now, http) -> str:
    """The customer answers an offer of times: a number / a tap, or a time in words. Anything else isn't about the time:
    the offer stays open and the usual answers run (a Marketplace buyer's question, an offer…)."""
    tz = ZoneInfo(biz["timezone"])
    moving = _appt(biz["id"], flow["move"]) if flow.get("move") else None
    if flow.get("move") and not moving:
        reply(say("cancelled", lang), new_flow=None)
        return "cancelled"
    if moving and CC.is_cancel(text):
        return _cancel(biz, conv, moving, lang, reply, now, http)
    if not moving and text.strip().lower() in CANCEL:
        reply(say("cancelled", lang), new_flow=None)
        return "cancelled"
    ignore = moving["id"] if moving else None
    pick = _choose(text, flow.get("options", []), prefix=False)
    if pick:
        start = datetime.fromisoformat(pick["id"])
    else:
        said = CC.parse(text, now.astimezone(tz).date(), loose=True)
        if said and not said["day"] and said["h"] is not None and (flow.get("day") or moving):   # "10am": the day just shown
            said = {**said, "day": date.fromisoformat(flow["day"]) if flow.get("day") else moving["starts_at"].astimezone(tz).date()}
        with db.tx() as conn:
            r = CC.resolve(conn, biz, flow["minutes"], said, now, ignore, **_want_for(conn, biz, ignore))
        if not r:
            return "not_booking"
        if r[0] == "ampm":
            o = [{"id": x.isoformat(), "title": CC.when(biz, x, lang, now)} for x in r[1]]
            reply(CC._t("sc_ampm", lang), o, {**flow, "options": o})
            return "asked"
        if r[0] != "at":
            return _reoffer(biz, flow, r, lang, reply, now, ignore)
        start = r[1]
    return _place(biz, conv, flow, start, lang, reply, now, http, moving)


def _reoffer(biz, flow, r, lang, reply, now, ignore) -> str:
    """Not free (or only a day was said): the free times of that day, else the next free ones."""
    tz = ZoneInfo(biz["timezone"])
    day = r[1] if r[0] == "day" else r[1].astimezone(tz).date() if r[1] else None
    with db.tx() as conn:
        want = _want_for(conn, biz, ignore)
        that_day = CC.offer(conn, biz, flow["minutes"], lang, now, ignore, only=day, **want) if day else None
        got = that_day or CC.offer(conn, biz, flow["minutes"], lang, now, ignore, **want)
    if not got:
        reply(CC._t("sc_none", lang), new_flow=None)
        return "none"
    text, opts = got
    if r[0] == "day" and that_day:
        head = CC._t("sc_which_time", lang).format(day=CC.day_label(biz, day, lang, now))
    elif r[0] == "day":
        head = CC._t("sc_busy", lang).format(when=CC.day_label(biz, day, lang, now)) + " " + _dot(CC._t("sc_offer", lang).format(windows=text))
    elif r[1]:
        head = CC._t("sc_busy", lang).format(when=CC.when(biz, r[1], lang, now))
    else:
        head = _dot(CC._t("sc_offer", lang).format(windows=text))
    reply(head + " " + CC._t("sc_offer_how", lang), opts, {**flow, "options": opts, "day": day.isoformat() if that_day else None,
                                                           "expires": (now + timedelta(hours=CC.OFFER_HOURS)).isoformat()})
    return "asked"


def _place(biz, conv, flow, start, lang, reply, now, http, moving=None) -> str:
    """Book it (or move the booking to it) — free time checked again at the last second."""
    from sqlalchemy import func
    with db.tx() as conn:
        if moving:
            conn.execute(select(func.pg_advisory_xact_lock(func.hashtext(str(biz["id"])))))
            a = CC.move(conn, biz, moving, start, "booking_chat") if BK.fits(conn, biz, flow["minutes"], start, now, moving["id"],
                                                                             **CC.want_of(conn, biz, moving)) else None
        else:
            title = flow["what"]
            a = CC.book(conn, biz, conv=conv, title=title, minutes=flow["minutes"], start=start, now=now, item_id=flow.get("item"),
                        location=flow.get("location"))
        if a and a.get("item_id"):                               # a Marketplace buyer: "coming", with the time
            from . import marketplace as MK
            b = MK.of_conversation(conn, biz["id"], conv["id"])
            if b and b["status"] in MK.TAPS:
                conn.execute(update(db.marketplace_buyers).where(db.marketplace_buyers.c.id == b["id"]).values(
                    status="coming", coming=CC.when(biz, start, biz["language"], now)[:60], updated_at=func.now()))
    if not a:
        return _reoffer(biz, flow, ("busy", start), lang, reply, now, moving["id"] if moving else None)
    wh = CC.when(biz, a["starts_at"], lang, now)
    links = CC.add_lines(biz, a, lang)
    if moving:
        reply("\n\n".join(x for x in (CC._t("sc_moved", lang).format(what=a["title"], when=wh), links) if x), new_flow=None)
        CC.tell_owner(biz, "sc_ping_moved", a, old=moving["starts_at"], dedupe=f"sch:moved:{a['id']}:{a['sequence']}", http=http, now=now)
        return "moved"
    reply("\n\n".join(x for x in (CC._t("sc_booked", lang).format(what=a["title"], when=wh), links, CC._t("sc_change_hint", lang)) if x),
          new_flow=None)
    CC.tell_owner(biz, "sc_ping_booked", a, dedupe=f"sch:booked:{a['id']}", http=http, now=now)
    return "booked"


def _cancel(biz, conv, ap, lang, reply, now, http) -> str:
    from . import deals as D
    with db.tx() as conn:
        a = D.set_appointment_status(conn, biz["id"], "booking_chat", ap["id"], "cancelled")
    extra = ""                                                 # bk01: what becomes of a paid deposit, in their words
    if a.get("deposit_outcome") in ("kept", "refund"):
        from .bookpay import _money
        extra = "\n" + CC._t(f"bkg_cancel_{a['deposit_outcome']}", lang).format(amount=_money(biz, a["deposit_minor"]),
                                                                              hours=a["cancel_hours"] or "")
    reply(CC._t("sc_cancelled", lang).format(what=a["title"], when=CC.when(biz, a["starts_at"], lang, now)) + extra, new_flow=None)
    CC.tell_owner(biz, "sc_ping_cancelled", a, dedupe=f"sch:cancel:{a['id']}", http=http, now=now)
    return "cancelled"


def _change(biz, conv, ap, intent, text, lang, reply, now, http) -> str:
    """A booking made in this chat: "cancel" frees it; "can we do 7 instead?" moves it (or offers the free times)."""
    if intent == "cancel":
        return _cancel(biz, conv, ap, lang, reply, now, http)
    tz = ZoneInfo(biz["timezone"])
    minutes = int((ap["ends_at"] - ap["starts_at"]).total_seconds() // 60)
    flow = {"step": "offer", "lang": lang, "what": ap["title"], "minutes": minutes, "item": str(ap["item_id"]) if ap["item_id"] else None,
            "location": ap["location"], "move": str(ap["id"]), "options": [],
            "expires": (now + timedelta(hours=CC.OFFER_HOURS)).isoformat()}
    said = CC.parse(text, now.astimezone(tz).date(), loose=True)
    if said and not said["day"] and said["h"] is not None:
        said = {**said, "day": ap["starts_at"].astimezone(tz).date()}
    with db.tx() as conn:
        r = CC.resolve(conn, biz, minutes, said, now, ap["id"], **CC.want_of(conn, biz, ap))
    if r and r[0] == "at":
        return _place(biz, conv, flow, r[1], lang, reply, now, http, ap)
    if r and r[0] == "ampm":
        o = [{"id": x.isoformat(), "title": CC.when(biz, x, lang, now)} for x in r[1]]
        reply(CC._t("sc_ampm", lang), o, {**flow, "options": o})
        return "asked"
    return _reoffer(biz, flow, r or ("busy", None), lang, reply, now, ap["id"])
