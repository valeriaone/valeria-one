"""kidsalon01 (v0.80.0, Tad 2026-12-20 «add the snip-its stuff to the office» → «usm go all 5»): a kids' salon (KOOL KIDZ).

On only when businesses.features.kids_salon is true. The client is the parent; the children hang under the parent:
  salon_kids        — name, birthday (→ age), how they like their cut, sensitivity (afraid of the clippers, sensory…), allergies
  salon_visit_kids  — which child a visit was for (booked by the salon or on the public booking page)
  salon_kidcard     — the Club Kool card: a stamp ledger by parent. +1 for each paid visit; when the parent has N stamps
                      (features.kidcard_need, 0 = card off) the register can give the next cut free (−N, under a lock).
The first-haircut diploma is a printable page made from the visit (child, date, stylist).
"""
from __future__ import annotations

import re
from datetime import date
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection

from .. import db
from . import Invalid, NotFound, log

K, VK, KC, AP = db.salon_kids, db.salon_visit_kids, db.salon_kidcard, db.appointments
NEED_MAX = 50


def on(biz: dict | None) -> bool:
    return bool(biz) and (biz.get("features") or {}).get("kids_salon") is True


def need(biz: dict) -> int:
    try:
        n = int((biz.get("features") or {}).get("kidcard_need") or 0)
    except (TypeError, ValueError):
        return 0
    return n if 0 < n <= NEED_MAX else 0


def _txt(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n] if n <= 200 else str(v or "").strip()[:n]


def age(birthday: date | None, today: date) -> int | None:
    if not birthday:
        return None
    a = today.year - birthday.year - ((today.month, today.day) < (birthday.month, birthday.day))
    return a if 0 <= a < 25 else None


def _bday(v) -> date | None:
    v = (v or "").strip() if isinstance(v, str) else v
    if not v:
        return None
    if isinstance(v, date):
        return v
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise Invalid("Fecha de nacimiento: AAAA-MM-DD · Birthday: YYYY-MM-DD", "birthday") from None
    if d > date.today() or d.year < 1990:
        raise Invalid("Revise la fecha de nacimiento · Check the birthday", "birthday")
    return d


# ---------------------------------------------------------------- the children of a parent
def kids_of(conn: Connection, business_id: UUID, contact_id: UUID) -> list[dict]:
    return [dict(r) for r in conn.execute(select(K).where(K.c.business_id == business_id, K.c.contact_id == contact_id)
                                          .order_by(K.c.created_at)).mappings()]


def _contact(conn: Connection, biz: dict, contact_id: UUID) -> None:
    if not conn.execute(select(db.contacts.c.id).where(db.contacts.c.business_id == biz["id"], db.contacts.c.id == contact_id)).first():
        raise NotFound("contact")


def save_kid(conn: Connection, biz: dict, actor: str, contact_id: UUID, *, kid_id: UUID | None = None, name: str = "",
             birthday=None, likes: str = "", sensitivity: str = "", allergies: str = "") -> dict:
    _contact(conn, biz, contact_id)
    nm = _txt(name, 120)
    if not nm:
        raise Invalid("Escriba el nombre del niño o niña · Write the child's name", "kid_name")
    vals = {"name": nm, "birthday": _bday(birthday), "likes": _txt(likes, 1000), "sensitivity": _txt(sensitivity, 1000),
            "allergies": _txt(allergies, 1000)}
    if kid_id:
        r = conn.execute(update(K).where(K.c.business_id == biz["id"], K.c.contact_id == contact_id, K.c.id == kid_id)
                         .values(**vals).returning(K)).mappings().first()
        if not r:
            raise NotFound("kid")
        log(conn, biz["id"], "salon.kid_changed", actor, kid_id)
        return dict(r)
    if conn.execute(select(func.count()).select_from(K).where(K.c.business_id == biz["id"], K.c.contact_id == contact_id)).scalar() >= 12:
        raise Invalid("Hasta 12 niños por familia · Up to 12 children per family", "kid_name")
    r = dict(conn.execute(insert(K).values(business_id=biz["id"], contact_id=contact_id, **vals).returning(K)).mappings().one())
    log(conn, biz["id"], "salon.kid_added", actor, r["id"])
    return r


def remove_kid(conn: Connection, biz: dict, actor: str, contact_id: UUID, kid_id: UUID) -> None:
    n = conn.execute(K.delete().where(K.c.business_id == biz["id"], K.c.contact_id == contact_id, K.c.id == kid_id)).rowcount
    if not n:
        raise NotFound("kid")
    log(conn, biz["id"], "salon.kid_removed", actor, kid_id)


def kid_named(conn: Connection, biz: dict, actor: str, contact_id: UUID, name: str) -> dict | None:
    """The parent's child with this name (case and spaces don't matter), or a new one. No name = None."""
    nm = _txt(name, 120)
    if not nm or not contact_id:
        return None
    for k in kids_of(conn, biz["id"], contact_id):
        if k["name"].casefold() == nm.casefold():
            return k
    return save_kid(conn, biz, actor, contact_id, name=nm)


# ---------------------------------------------------------------- kkprep01: the child's name in the WhatsApp booking chat
_GROWN = re.compile(r"\b(pap[aá]|adult[oa]s?|dad)\b", re.I)
_LEAD = re.compile(r"^(?:(?:hola|buenas|ok|s[ií])[,.!\s]+)?(?:(?:es|ser[aá])\s+)?(?:para\s+)?(?:mi\s+(?:hij[oa]|niñ[oa]|nen[ae]|beb[eé]|peque(?:ñ[oa])?)\s*,?\s*)?"
                   r"(?:(?:que\s+)?se\s+llama|el\s+nombre\s+es|su\s+nombre\s+es|nombre\s*:|my\s+(?:son|daughter|kid)(?:'s\s+name)?\s*(?:is)?|(?:it'?s\s+)?for)?\s*", re.I)


def wants_kid(biz: dict | None, service_names) -> bool:
    """Ask the child's name when this is a kids' salon and the visit isn't only for a grown-up (corte papá, adulto)."""
    names = [n for n in (service_names or []) if n]
    return on(biz) and bool(names) and not all(_GROWN.search(n) for n in names)


def kid_from_text(text: str) -> str:
    """«Se llama Sofía, tiene 5 años» → «Sofía». '' when there is no name in it."""
    t = " ".join((text or "").split()).strip(" .!¡¿?")
    t = _LEAD.sub("", t, count=1)
    t = re.split(r"[,;.\n(]|\s+(?:y|tiene|de|and|is|has|age)\s+|\d", t, maxsplit=1)[0].strip(" .!¡¿?\"'")
    words = [w for w in t.split() if w.isalpha() or "-" in w][:3]
    return " ".join(w[:1].upper() + w[1:] for w in words)[:60]


# ---------------------------------------------------------------- which child a visit is for
def set_visit_kid(conn: Connection, biz: dict, appt_id: UUID, kid_id: UUID | None) -> None:
    ap = conn.execute(select(AP.c.contact_id).where(AP.c.business_id == biz["id"], AP.c.id == appt_id)).first()
    if not ap:
        raise NotFound("appointment")
    conn.execute(VK.delete().where(VK.c.appointment_id == appt_id))
    if kid_id:
        if not conn.execute(select(K.c.id).where(K.c.business_id == biz["id"], K.c.contact_id == ap.contact_id, K.c.id == kid_id)).first():
            raise NotFound("kid")
        conn.execute(insert(VK).values(appointment_id=appt_id, business_id=biz["id"], kid_id=kid_id))


def visit_kid_named(conn: Connection, biz: dict, actor: str, appt: dict, name: str) -> dict | None:
    k = kid_named(conn, biz, actor, appt.get("contact_id"), name)
    if k:
        set_visit_kid(conn, biz, appt["id"], k["id"])
    return k


def visit_kids(conn: Connection, business_id: UUID, appt_ids: list) -> dict:
    """{appointment id: child row} for the visits that have one."""
    ids = [a for a in appt_ids if a]
    if not ids:
        return {}
    q = select(VK.c.appointment_id, K).join(K, K.c.id == VK.c.kid_id).where(VK.c.business_id == business_id, VK.c.appointment_id.in_(ids))
    return {r["appointment_id"]: dict(r) for r in conn.execute(q).mappings()}


# ---------------------------------------------------------------- the Club Kool card
def stamps(conn: Connection, business_id: UUID, contact_id: UUID | None) -> int:
    if not contact_id:
        return 0
    return int(conn.execute(select(func.coalesce(func.sum(KC.c.delta), 0)).where(KC.c.business_id == business_id,
                                                                                  KC.c.contact_id == contact_id)).scalar() or 0)


def card(conn: Connection, biz: dict, contact_id: UUID | None) -> dict | None:
    n = need(biz)
    if not n or not contact_id:
        return None
    s = stamps(conn, biz["id"], contact_id)
    return {"stamps": s, "need": n, "free": s >= n, "show": min(s, n)}


def _lock(conn: Connection, business_id: UUID, contact_id: UUID) -> None:
    conn.execute(select(func.pg_advisory_xact_lock(func.hashtext("kidcard:" + str(business_id) + str(contact_id)))))


def earn(conn: Connection, biz: dict, contact_id: UUID | None, checkout_id: UUID | None) -> bool:
    """One stamp for a paid visit (never twice for the same checkout)."""
    if not need(biz) or not contact_id:
        return False
    if checkout_id and conn.execute(select(KC.c.id).where(KC.c.business_id == biz["id"], KC.c.checkout_id == checkout_id,
                                                          KC.c.delta > 0)).first():
        return False
    conn.execute(insert(KC).values(business_id=biz["id"], contact_id=contact_id, delta=1, checkout_id=checkout_id))
    return True


def redeem(conn: Connection, biz: dict, contact_id: UUID, checkout_id: UUID | None) -> None:
    """Take N stamps for a free cut — re-checked under a lock, so two registers can't spend the same card twice."""
    n = need(biz)
    if not n:
        raise Invalid("La tarjeta Club Kool está apagada · The Club Kool card is off", "redeem")
    _lock(conn, biz["id"], contact_id)
    if stamps(conn, biz["id"], contact_id) < n:
        raise Invalid("Aún no junta los sellos · Not enough stamps yet", "redeem")
    conn.execute(insert(KC).values(business_id=biz["id"], contact_id=contact_id, delta=-n, checkout_id=checkout_id))


def set_need(conn: Connection, biz: dict, actor: str, n) -> None:
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        raise Invalid("Sellos: un número de 0 a 50 · Stamps: a number 0–50", "need") from None
    if not 0 <= n <= NEED_MAX:
        raise Invalid("Sellos: un número de 0 a 50 · Stamps: a number 0–50", "need")
    feats = dict(conn.execute(select(db.businesses.c.features).where(db.businesses.c.id == biz["id"])).scalar() or {})
    feats["kidcard_need"] = n
    conn.execute(update(db.businesses).where(db.businesses.c.id == biz["id"]).values(features=feats))
    biz["features"] = feats
    log(conn, biz["id"], "salon.kidcard_need", actor, None, {"need": n})


# ---------------------------------------------------------------- the first-haircut diploma
def diploma(conn: Connection, biz: dict, appt_id: UUID) -> dict:
    ap = conn.execute(select(AP, db.staff_members.c.name.label("stylist"))
                      .select_from(AP.outerjoin(db.staff_members, db.staff_members.c.id == AP.c.staff_id))
                      .where(AP.c.business_id == biz["id"], AP.c.id == appt_id)).mappings().first()
    if not ap:
        raise NotFound("appointment")
    kid = visit_kids(conn, biz["id"], [appt_id]).get(appt_id)
    return {"appt": dict(ap), "kid": kid, "stylist": ap["stylist"] or ""}
