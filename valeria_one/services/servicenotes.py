"""wa69 (v0.69): the salon remembers — what was done at every visit, for every service.

After an appointment the person who did it fills ONE quick card that fits the service: nails (colour, shape, length,
technique), hair (colour formula, developer, time, cut), lashes (curl, thickness, length, type), brows, waxing, makeup.
A reaction or allergy noted once warns on every booking after. The client's history shows every service, when, by whom,
the formula and the notes. On WhatsApp «lo mismo que la vez pasada» books the same service again; and when the
service's rhythm comes round (acrylic touch-up ~3 weeks, root colour ~6, lash refill ~2–3) a «ya le toca su retoque»
goes out — only to clients who agreed to messages, never when she already has a booking, once.

Services named «Uñas · Manicure en gel» give the category; anything else is «Otros» (notes only).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection

from .. import db
from . import Invalid, NotFound, log

SN, AP = db.service_notes, db.appointments
FIELDS = {
    "Uñas": ["Color y marca", "Forma", "Largo", "Técnica (gel, acrílico…)"],
    "Pies": ["Color y marca", "Técnica"],
    "Cabello": ["Fórmula de color", "Tono", "Oxidante", "Tiempo de pose", "Corte"],
    "Extensiones": ["Tipo", "Largo", "Color", "Cantidad"],
    "Pestañas": ["Curva", "Grosor", "Largo", "Tipo"],
    "Cejas": ["Forma", "Tinte o henna"],
    "Maquillaje": ["Productos", "Tono de base"],
    "Depilación": ["Zona", "Tipo de cera"],
    "Faciales": ["Productos usados"],
}
RHYTHM = {"Uñas": 21, "Pies": 30, "Cabello": 42, "Extensiones": 42, "Pestañas": 18, "Cejas": 28, "Depilación": 28}
REPEAT_WORDS = ("lo mismo", "lo de siempre", "lo mismo que la vez pasada", "repetir", "same as last time", "the usual")
TOUCH = ("Hola {name}, ya le toca su {service} (la última vez fue el {when}{how}). ¿Le aparto su lugar? "
         "Escriba «lo mismo» y le enseño los horarios. Si ya no quiere estos mensajes, escriba BAJA.")


def _plain(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def wants_repeat(text: str) -> bool:
    t = _plain(text).strip(" .!¡¿?")
    return len(t) < 60 and any(w in t for w in REPEAT_WORDS)


def category_of(title: str) -> str:
    from .salonchat import split_name
    return split_name(title)[0] or "Otros"


def fields_for(title: str) -> list[str]:
    return FIELDS.get(category_of(title), [])


def save(conn: Connection, biz: dict, appointment_id: UUID, *, fields: dict | None = None, notes: str = "", reaction: str = "",
         by: str = "", touch_up_days: int | None = None, now: datetime | None = None) -> dict:
    """The card for one visit (once per appointment; saving again updates it). Marks the appointment done."""
    now = now or datetime.now(timezone.utc)
    ap = conn.execute(select(AP).where(AP.c.business_id == biz["id"], AP.c.id == appointment_id)).mappings().first()
    if not ap:
        raise NotFound("appointment")
    cat = category_of(ap["title"])
    allowed = fields_for(ap["title"])
    vals = {k: str(v).strip()[:200] for k, v in (fields or {}).items() if k in allowed and str(v).strip()}
    if touch_up_days is None:
        touch_up_days = RHYTHM.get(cat)
    elif not 0 <= int(touch_up_days) <= 365:
        raise Invalid("retoque: de 0 a 365 días", "touch_up_days")
    row = dict(category=cat, fields=vals, notes=(notes or "").strip()[:2000], reaction=(reaction or "").strip()[:300],
               by=(by or "")[:100], touch_up_days=touch_up_days or None, updated_at=now)
    got = conn.execute(update(SN).where(SN.c.appointment_id == appointment_id).values(**row).returning(SN)).mappings().first()
    if not got:
        got = conn.execute(insert(SN).values(business_id=biz["id"], appointment_id=appointment_id, contact_id=ap["contact_id"],
                                             **row).returning(SN)).mappings().one()
    conn.execute(update(AP).where(AP.c.id == appointment_id, AP.c.status.in_(("booked", "confirmed"))).values(status="done", updated_at=now))
    log(conn, biz["id"], "service.noted", by or "owner", appointment_id, {"category": cat})
    return dict(got)


def history(conn: Connection, business_id: UUID, contact_id: UUID, limit: int = 50) -> list[dict]:
    q = (select(AP.c.id, AP.c.title, AP.c.starts_at, AP.c.status, AP.c.staff_id, SN.c.fields, SN.c.notes, SN.c.reaction, SN.c.by)
         .select_from(AP.outerjoin(SN, SN.c.appointment_id == AP.c.id))
         .where(AP.c.business_id == business_id, AP.c.contact_id == contact_id)
         .order_by(AP.c.starts_at.desc()).limit(limit))
    return [dict(r) for r in conn.execute(q).mappings()]


def last_done(conn: Connection, business_id: UUID, contact_id: UUID | None) -> dict | None:
    """Her last finished visit (with its card, if there is one) and the service it was, while that service is offered."""
    if not contact_id:
        return None
    r = conn.execute(select(AP.c.id, AP.c.title, AP.c.starts_at, AP.c.service_id, SN.c.fields)
                     .select_from(AP.outerjoin(SN, SN.c.appointment_id == AP.c.id))
                     .where(AP.c.business_id == business_id, AP.c.contact_id == contact_id, AP.c.status == "done",
                            AP.c.service_id.isnot(None))
                     .order_by(AP.c.starts_at.desc()).limit(1)).mappings().first()
    if not r:
        return None
    live = conn.execute(select(db.booking_services.c.id).where(db.booking_services.c.id == r["service_id"],
                                                               db.booking_services.c.active)).first()
    return dict(r) if live else None


def reactions(conn: Connection, business_id: UUID, contact_id: UUID | None) -> list[str]:
    if not contact_id:
        return []
    return [x for x in conn.execute(select(SN.c.reaction).where(SN.c.business_id == business_id, SN.c.contact_id == contact_id,
                                                                SN.c.reaction != "").order_by(SN.c.created_at)).scalars()]


def summary(fields: dict | None) -> str:
    return ", ".join(f"{k.split(' (')[0].lower()}: {v}" for k, v in (fields or {}).items())[:160]


def round_(now: datetime | None = None, http=None) -> dict:
    """The touch-up rhythm (marketing consent only; not when she has a booking; once per visit)."""
    from babel.dates import format_date

    from . import contracts as K
    from .salonchat import split_name
    now = now or datetime.now(timezone.utc)
    stats = {"touch_ups": 0}
    with db.tx() as conn:
        due = [dict(r) for r in conn.execute(
            select(SN.c.id, SN.c.business_id, SN.c.contact_id, SN.c.fields, SN.c.touch_up_days, AP.c.title, AP.c.starts_at)
            .select_from(SN.join(AP, AP.c.id == SN.c.appointment_id))
            .where(SN.c.touch_up_sent.is_(False), SN.c.touch_up_days.isnot(None), SN.c.contact_id.isnot(None),
                   AP.c.starts_at + func.make_interval(0, 0, 0, SN.c.touch_up_days) <= now).limit(200)).mappings()]
    for d in due:
        with db.tx() as conn:
            if not conn.execute(update(SN).where(SN.c.id == d["id"], SN.c.touch_up_sent.is_(False)).values(touch_up_sent=True)).rowcount:
                continue
            biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == d["business_id"])).mappings().one())
            c = conn.execute(select(db.contacts).where(db.contacts.c.id == d["contact_id"])).mappings().first()
            newer = conn.execute(select(AP.c.id).where(AP.c.business_id == d["business_id"], AP.c.contact_id == d["contact_id"],
                                                       AP.c.starts_at > d["starts_at"],
                                                       AP.c.status.in_(("booked", "confirmed", "done"))).limit(1)).first()
        if biz.get("suspended_at") or not c or c.get("deleted_at") or not c["marketing_consent"] or newer:
            continue
        name = ((c["name"] or "").split(" ") or [""])[0]
        how = summary(d["fields"])
        text = TOUCH.format(name=name or "", service=split_name(d["title"])[1].lower(),
                            when=format_date(d["starts_at"], "d 'de' MMMM", locale="es"), how=f": {how}" if how else "")
        ch, _ = K._deliver(biz, "touch_up", c["id"], re.sub(r"\s+", " ", text).replace("Hola ,", "Hola,"), http=http, now=now)
        stats["touch_ups"] += 1 if ch else 0
    return stats
