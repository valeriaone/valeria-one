"""salon71 (v0.71): Clientas — the client's whole record — and consents signed on her phone.

The record: name, phone, birthday, notes; visits, total spent, no-shows, last visit; every visit with its card (formula,
colour, shape, lash curl…); allergies and reactions (warn on every booking after); packages with sessions left;
before/after photos (staff only, kept in the database like every file); consents.

Consents: lashes, chemical colour/keratin (with the patch test), waxing, facial — standard Spanish texts the salon can
change. A consent gets a one-time link; the client reads it on her phone, types her name and signs; the signature, the
time and the address it came from are kept with the exact text she saw.
"""
from __future__ import annotations

import secrets
from datetime import date, datetime, timezone
from uuid import UUID

from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.engine import Connection

from .. import db
from . import Invalid, NotFound, log

C, AP, PH, CS, PS = db.contacts, db.appointments, db.salon_photos, db.salon_consents, db.pos_sales
PHOTO_MAX = 6 * 1024 * 1024
PHOTO_MIMES = ("image/jpeg", "image/png", "image/webp")
CONSENTS = {
    "pestanas": ("Consentimiento · Extensiones y lifting de pestañas",
                 "Entiendo que el servicio usa adhesivo y productos cerca de los ojos. Declaro que no tengo infección ni irritación en los "
                 "ojos, que he informado mis alergias, y que mantendré los ojos cerrados durante el servicio. Entiendo que puede haber "
                 "sensibilidad o lagrimeo pasajero y que, si noto ardor, enrojecimiento o hinchazón que no pasa, debo avisar al salón y "
                 "consultar a un médico. Seguiré las indicaciones de cuidado que me dieron."),
    "quimico": ("Consentimiento · Color, decoloración o alisado",
                "Entiendo que el color, la decoloración, la keratina o el alisado usan químicos que pueden causar irritación o alergia. "
                "Se me ofreció una prueba de sensibilidad 48 horas antes. Declaro que he informado mis alergias, tratamientos previos "
                "(henna, alisados, decoloraciones) y si estoy embarazada. Entiendo que el resultado puede variar según mi cabello."),
    "depilacion": ("Consentimiento · Depilación con cera",
                   "Declaro que en los últimos días no he usado retinol, ácidos ni medicamentos que adelgacen la piel en la zona, que no "
                   "tengo quemaduras de sol, heridas ni várices en la zona, y que he informado si uso anticoagulantes o tengo diabetes. "
                   "Entiendo que puede haber enrojecimiento pasajero."),
    "facial": ("Consentimiento · Facial",
               "Declaro que la información de mi cuestionario de piel es correcta y que avisaré si algo cambia. Entiendo que después "
               "de las extracciones puede haber enrojecimiento o pequeños granitos por 1–2 días."),
}


def find(conn: Connection, business_id: UUID, q: str = "", limit: int = 100) -> list[dict]:
    """Search by name or phone; each with visits, last visit, total spent."""
    qs = select(C).where(C.c.business_id == business_id, C.c.deleted_at.is_(None))
    q = (q or "").strip()
    if q:
        digits = "".join(ch for ch in q if ch.isdigit())
        conds = [C.c.name.ilike(f"%{q}%")]
        if len(digits) >= 4:
            conds.append(C.c.phone.like(f"%{digits}%"))
        qs = qs.where(or_(*conds))
    rows = [dict(r) for r in conn.execute(qs.order_by(C.c.updated_at.desc() if hasattr(C.c, "updated_at") else C.c.created_at.desc())
                                          .limit(limit)).mappings()]
    for r in rows:
        r.update(stats(conn, business_id, r["id"]))
    return rows


def stats(conn: Connection, business_id: UUID, contact_id: UUID) -> dict:
    v = conn.execute(select(func.count(), func.max(AP.c.starts_at)).where(AP.c.business_id == business_id, AP.c.contact_id == contact_id,
                                                                          AP.c.status == "done")).one()
    ns = conn.execute(select(func.count()).select_from(AP).where(AP.c.business_id == business_id, AP.c.contact_id == contact_id,
                                                                AP.c.status == "no_show")).scalar() or 0
    spent = conn.execute(select(func.coalesce(func.sum(PS.c.total_minor), 0)).where(
        PS.c.business_id == business_id, PS.c.contact_id == contact_id, PS.c.status == "paid")).scalar() or 0
    return {"visits": v[0] or 0, "last_visit": v[1], "no_shows": ns, "spent_minor": int(spent)}


def record(conn: Connection, biz: dict, contact_id: UUID) -> dict:
    from . import facial as FA
    from . import servicenotes as SN
    c = conn.execute(select(C).where(C.c.business_id == biz["id"], C.c.id == contact_id, C.c.deleted_at.is_(None))).mappings().first()
    if not c:
        raise NotFound("contact")
    photos = [dict(r) for r in conn.execute(select(PH.c.id, PH.c.label, PH.c.appointment_id, PH.c.created_at)
                                            .where(PH.c.business_id == biz["id"], PH.c.contact_id == contact_id)
                                            .order_by(PH.c.created_at.desc())).mappings()]
    consents = [dict(r) for r in conn.execute(select(CS).where(CS.c.business_id == biz["id"], CS.c.contact_id == contact_id)
                                              .order_by(CS.c.created_at.desc())).mappings()]
    upcoming = [dict(r) for r in conn.execute(select(AP).where(AP.c.business_id == biz["id"], AP.c.contact_id == contact_id,
                                                               AP.c.status.in_(("booked", "confirmed")),
                                                               AP.c.starts_at > datetime.now(timezone.utc)).order_by(AP.c.starts_at)).mappings()]
    return {"c": dict(c), "stats": stats(conn, biz["id"], contact_id), "history": SN.history(conn, biz["id"], contact_id),
            "warnings": SN.reactions(conn, biz["id"], contact_id), "packages": FA.packages_of(conn, biz["id"], contact_id),
            "photos": photos, "consents": consents, "upcoming": upcoming,
            "birthday": (c["custom"] or {}).get("salon_birthday") or ""}


def save_profile(conn: Connection, biz: dict, actor: str, contact_id: UUID, *, name: str, phone: str, birthday: str, notes: str) -> None:
    from .. import packs, phones
    c = conn.execute(select(C).where(C.c.business_id == biz["id"], C.c.id == contact_id)).mappings().first()
    if not c:
        raise NotFound("contact")
    vals = {"name": (name or "").strip()[:200] or c["name"], "notes": (notes or "").strip()[:4000]}
    if (phone or "").strip():
        try:
            vals["phone"] = phones.e164(phone, packs.country(biz["country"]))
        except phones.BadPhone:
            raise Invalid("Revise el teléfono · Check the phone", "phone") from None
    custom = dict(c["custom"] or {})
    if (birthday or "").strip():
        try:
            custom["salon_birthday"] = date.fromisoformat(birthday.strip()).isoformat()
        except ValueError:
            raise Invalid("Fecha de cumpleaños · Birthday date", "birthday") from None
    else:
        custom.pop("salon_birthday", None)
    vals["custom"] = custom
    conn.execute(update(C).where(C.c.id == contact_id).values(**vals))
    log(conn, biz["id"], "contact.updated", actor, contact_id)


def add_photo(conn: Connection, biz: dict, contact_id: UUID, raw: bytes, mime: str, label: str = "", appointment_id=None) -> dict:
    """Re-encoded (Pillow) so only a picture is ever kept and served."""
    import io
    from PIL import Image
    if not raw or len(raw) > PHOTO_MAX:
        raise Invalid("Una foto de hasta 6 MB · A photo up to 6 MB", "photo")
    try:
        im = Image.open(io.BytesIO(raw))
        im.thumbnail((1600, 1600))
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=85)
    except Exception:                                          # noqa: BLE001 — not a picture
        raise Invalid("Eso no es una foto · That's not a photo", "photo") from None
    if not conn.execute(select(C.c.id).where(C.c.business_id == biz["id"], C.c.id == contact_id)).first():
        raise NotFound("contact")
    row = conn.execute(insert(PH).values(business_id=biz["id"], contact_id=contact_id, appointment_id=appointment_id,
                                         label=label if label in ("antes", "despues") else "", mime="image/jpeg",
                                         data=out.getvalue()).returning(PH.c.id)).one()
    return {"id": row.id}


def photo(conn: Connection, business_id: UUID, photo_id: UUID) -> tuple[bytes, str]:
    r = conn.execute(select(PH.c.data, PH.c.mime).where(PH.c.business_id == business_id, PH.c.id == photo_id)).first()
    if not r:
        raise NotFound("photo")
    return r.data, r.mime


def ask_consent(conn: Connection, biz: dict, contact_id: UUID, kind: str) -> dict:
    if kind not in CONSENTS:
        raise Invalid("consentimiento desconocido · unknown consent", "kind")
    if not conn.execute(select(C.c.id).where(C.c.business_id == biz["id"], C.c.id == contact_id)).first():
        raise NotFound("contact")
    title, body = (biz.get("features") or {}).get("salon_consents", {}).get(kind) or CONSENTS[kind]
    return dict(conn.execute(insert(CS).values(business_id=biz["id"], contact_id=contact_id, kind=kind, title=title, body=body,
                                               token=secrets.token_urlsafe(24)).returning(CS)).mappings().one())


def consent_by_token(conn: Connection, token: str) -> dict:
    r = conn.execute(select(CS).where(CS.c.token == (token or "")[:64])).mappings().first()
    if not r:
        raise NotFound("consent")
    return dict(r)


def sign(conn: Connection, token: str, name: str, agree: bool, ip: str = "") -> dict:
    c = consent_by_token(conn, token)
    if c["signed_at"]:
        raise Invalid("Ya está firmado · Already signed", "token")
    if not agree or len((name or "").strip()) < 3:
        raise Invalid("Escriba su nombre completo y marque «Acepto» · Write your full name and tick «I agree»", "name")
    row = dict(conn.execute(update(CS).where(CS.c.id == c["id"], CS.c.signed_at.is_(None)).values(
        signed_name=name.strip()[:200], signed_at=func.now(), signed_ip=(ip or "")[:64]).returning(CS)).mappings().one())
    log(conn, c["business_id"], "salon.consent_signed", "public", c["id"], {"kind": c["kind"]})
    return row
