"""What happens right after someone writes.

A customer: a voice note is written down first (with the business's own AI); an answer to a reminder ("1" / "2")
is handled next; then a booking under way in this chat (times offered, a question asked, "can we do 7 instead?" /
"cancel" for a booking made here — sch01); then a Facebook Marketplace buyer (services/marketplace.py: the item's own
answer, the owner told); then a request to book; then the business's own online store when connected (stl01:
products, prices, orders from the store's tools); otherwise the business's AI answers
if it is on 'auto' — and when it hands the chat to a person, the owner is asked on their chat. Without AI (or when
it fails), the owner's 24/7 rule answers, when switched on; when nothing answered and the business is closed, the
away message (wati01, services/away.py). "Valeria, stop" pauses the AI, the rule answers and the away message
(an in-chat booking a customer started still finishes).

The owner (a registered number): never a customer — what they wrote is a command for Valeria (respond_owner).
"""
from __future__ import annotations

from uuid import UUID

from . import ai, chatbook


def respond(business_id: UUID, conversation_id: UUID, http=None) -> str:
    from . import answers, reminders, voice
    from . import owner as OW
    from .. import db
    if voice.for_customer(business_id, conversation_id, http) == "unread":   # voicefix01: never silent on a voice note
        return "voice:" + voice.ask_again(business_id, conversation_id, http)
    r = reminders.reply(business_id, conversation_id, http)
    if r:
        return "reminder:" + r
    from . import salonchat
    r = salonchat.handle(business_id, conversation_id, http=http)   # wa69: finder, photo advice, one-message booking, contact card
    if r != "off":
        _voice_back(business_id, conversation_id, http)
        return "salon:" + r
    r = chatbook.handle(business_id, conversation_id, http=http, ongoing=True)   # sch01: a time being picked, a booking moved
    passed = r == "pass"                                       # chatfix01: off the list → the answers below take it
    if r not in ("off", "not_booking", "pass"):
        _voice_back(business_id, conversation_id, http)
        return "booking:" + r
    from . import marketplace
    r = marketplace.respond(business_id, conversation_id, http)   # mkt01: a Marketplace buyer: the item's own answer
    if r != "off":
        return "marketplace:" + r
    r = chatbook.handle(business_id, conversation_id, http=http)
    if r not in ("off", "not_booking"):
        _voice_back(business_id, conversation_id, http)
        return "booking:" + r
    from . import storelink
    r = storelink.respond(business_id, conversation_id, http)   # stl01: the business's own online store (products, orders)
    if r not in ("off", "down", "limit"):
        return "store:" + r
    with db.tx() as conn:
        stopped = OW.paused(conn, business_id)
    if stopped:
        return "booking:" + chatbook.nudge(business_id, conversation_id, http) if passed else "paused"
    res = ai.auto_reply(business_id, conversation_id, http=http)
    if res not in ("off", "failed", "handed_off"):
        _voice_back(business_id, conversation_id, http)
    if res == "handed_off":
        _tell_owner(business_id, conversation_id)
    if res in ("off", "failed"):
        got = answers.respond(business_id, conversation_id, http=http)
        if got != "off":
            return "answers:" + got
        if passed:                                             # chatfix01: nothing answered → never silence, never a loop
            return "booking:" + chatbook.nudge(business_id, conversation_id, http)
        from . import away
        if away.respond(business_id, conversation_id, http=http) == "sent":
            return "away:sent"
    return res


def _voice_back(business_id: UUID, conversation_id: UUID, http=None) -> str:
    """wa69: the customer spoke → she answers what she just wrote with a short voice note too (her own AI key; never
    twice; nothing when she can't speak). Only right after a customer's voice note."""
    from sqlalchemy import select

    from .. import db
    from . import salonchat
    M, CV = db.messages, db.conversations
    with db.tx() as conn:
        rows = conn.execute(select(M.c.direction, M.c.body, M.c.media).where(M.c.conversation_id == conversation_id)
                            .order_by(M.c.created_at.desc()).limit(6)).all()
        if not rows or rows[0].direction != "out" or any((m or {}).get("type") == "audio" for m in (rows[0].media or [])):
            return "off"
        last_in = next((r for r in rows if r.direction == "in"), None)
        if not last_in or not any((m or {}).get("type") == "audio" for m in (last_in.media or [])):
            return "off"
        said = rows[0].body or ""
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == business_id)).mappings().one())
        conv = dict(conn.execute(select(CV).where(CV.c.id == conversation_id)).mappings().one())
    try:
        return salonchat.speak_back(biz, conv, said, http)
    except Exception:                                          # noqa: BLE001 — her words already went; the voice is extra
        return "failed"


def _tell_owner(business_id: UUID, conversation_id: UUID) -> None:
    from sqlalchemy import select

    from .. import db
    from . import answers
    M, CV = db.messages, db.conversations
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == business_id)).mappings().one())
        conv = dict(conn.execute(select(CV).where(CV.c.id == conversation_id)).mappings().one())
        q = conn.execute(select(M.c.body, M.c.transcript).where(M.c.conversation_id == conversation_id, M.c.direction == "in")
                         .order_by(M.c.created_at.desc()).limit(1)).first()
        answers.tell_owner(conn, biz, conv, (q.body or q.transcript or "") if q else "")


def respond_owner(business_id: UUID, message_id: UUID, http=None) -> str:
    """The owner wrote (or spoke, or sent a photo) to the business's chat: Valeria answers them there. Claimed once,
    so a replayed webhook is never answered twice. -> what happened (for logs and tests)."""
    from datetime import datetime, timezone

    from sqlalchemy import select, update

    from .. import db
    from . import commands, voice
    from . import owner as OW
    now = datetime.now(timezone.utc)
    AM = db.assistant_messages
    with db.tx() as conn:
        m = conn.execute(update(AM).where(AM.c.id == message_id, AM.c.business_id == business_id, AM.c.handled_at.is_(None))
                         .values(handled_at=now).returning(AM)).mappings().first()
        if not m:
            return "duplicate"
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == business_id)).mappings().one())
        number = dict(conn.execute(select(db.owner_numbers).where(db.owner_numbers.c.id == m["number_id"])).mappings().one())
    lang = OW.lang_of(biz, number)
    if biz["suspended_at"]:
        return "suspended"
    if m["status"] == "paired":
        OW.say(biz, number, OW.t("va_paired", lang).format(business=biz["name"]), account_id=m["channel_account_id"], http=http)
        return "paired"
    if not number.get("channel"):
        return "unknown"
    text = m["body"] or ""
    people = [x for x in (m["media"] or []) if x.get("type") == "contact"]   # ow01: shared contact card(s)
    if people:
        out = commands.cards(biz, number, people)
        OW.say(biz, number, out["text"], out.get("options"), account_id=m["channel_account_id"], http=http)
        return "contacts"
    doc = next((x for x in (m["media"] or []) if x.get("type") == "document" and (
        "vcard" in str(x.get("mime") or "").lower() or "csv" in str(x.get("mime") or "").lower()
        or str(x.get("filename") or "").lower().endswith((".vcf", ".csv")))), None)
    if doc:                                                   # ow01: a contacts file (.vcf from the phone, or .csv)
        try:
            raw, mime = voice.fetch(m["channel_account_id"], doc, http)
        except Exception:                                      # noqa: BLE001
            OW.say(biz, number, OW.t("va_file_failed", lang), account_id=m["channel_account_id"], http=http)
            return "file_failed"
        out = commands.contacts_file(biz, number, raw, mime)
        OW.say(biz, number, out["text"], out.get("options"), account_id=m["channel_account_id"], http=http)
        return "contacts_file"
    audio, image, video = voice.audio_of(m["media"]), voice.image_of(m["media"]), voice.video_of(m["media"])
    if video:                                                  # ponla01: a video → their page's top video (when they say so)
        from . import site as SI
        if not SI.wants_page(text):
            OW.say(biz, number, OW.t("va_page_hint", lang), account_id=m["channel_account_id"], http=http)
            return "video_hint"
        try:
            raw, mime = voice.fetch(m["channel_account_id"], video, http)
        except Exception:                                      # noqa: BLE001
            OW.say(biz, number, OW.t("va_file_failed", lang), account_id=m["channel_account_id"], http=http)
            return "video_failed"
        out = commands.page_media(biz, number, raw, mime, text)
        OW.say(biz, number, out["text"], account_id=m["channel_account_id"], http=http)
        return "page_video"
    if image:
        try:
            raw, mime = voice.fetch(m["channel_account_id"], image, http)
        except Exception:                                      # noqa: BLE001 — couldn't fetch: tell them plainly
            OW.say(biz, number, OW.t("va_photo_failed", lang), account_id=m["channel_account_id"], http=http)
            return "photo_failed"
        caption = text
        if audio:                                              # a photo and a voice note in one go: the note is the caption
            try:
                caption = voice.listen(biz, m["channel_account_id"], audio, http)
            except Exception:                                  # noqa: BLE001
                pass
        from . import site as SI
        if SI.wants_page(caption):                             # ponla01: «ponla en mi página» → onto their page, not a post
            out = commands.page_media(biz, number, raw, mime, caption)
            OW.say(biz, number, out["text"], account_id=m["channel_account_id"], http=http)
            return "page_photo"
        out = commands.photo(biz, number, raw, mime, caption, http=http, now=now)
        OW.say(biz, number, out["text"], out.get("options"), account_id=m["channel_account_id"], http=http)
        return "photo"
    if audio and not text:
        try:
            text = voice.listen(biz, m["channel_account_id"], audio, http)
        except ai.AIError:
            OW.say(biz, number, OW.t("va_voice_no_ai", lang).format(link=_ai_link()), account_id=m["channel_account_id"], http=http)
            return "voice_no_ai"
        except Exception:                                      # noqa: BLE001
            OW.say(biz, number, OW.t("va_voice_failed", lang), account_id=m["channel_account_id"], http=http)
            return "voice_failed"
        with db.tx() as conn:
            conn.execute(update(AM).where(AM.c.id == m["id"]).values(transcript=text, media=voice._strip(m["media"])))
    out = commands.handle(biz, number, text, http=http, now=now)
    OW.say(biz, number, out["text"], out.get("options"), account_id=m["channel_account_id"], http=http)
    return "answered"


def _ai_link() -> str:
    from .. import config
    return f"{config.PUBLIC_URL()}/app/settings#ai"


def after_inbound(business_id: UUID, stats: dict, http=None) -> list:
    """Both kinds, for callers that run them in line (the sandbox, the API's simulate)."""
    out = [respond_owner(business_id, mid, http) for mid in (stats or {}).get("owner_ids", [])]
    out += [respond(business_id, cid, http) for cid in (stats or {}).get("conversation_ids", [])]
    return out
