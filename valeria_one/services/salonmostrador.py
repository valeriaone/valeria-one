"""counter01 (v0.83.0): the salon's counter («Mostrador») — on where features.salon_counter is true.

Tad (2026-12-21): one iPad at the counter shared by the team; each stylist taps her name + her PIN and sees only her
screens — clock in/out (a photo is taken each time), charge, her day. The owner decides, per person, which other
screens she may open (agenda, clients, products, expenses, packages, reviews, WhatsApp, documents, the day close,
discounts up to a cap). Payroll, profit, advances, settings and the money accounts stay the owner's, always.

The counter is a DEVICE the owner made one (signed in as owner → «Usar este equipo como mostrador»): it keeps a long
secret in a cookie; a PIN only works on such a device. 5 wrong PINs lock that name for 15 minutes and the owner is told.
A PIN sign-in is her own account (made for her when the owner sets her PIN), so everything she does is in her name.
"""
from __future__ import annotations

import hashlib
import io
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError
from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from .. import db
from . import Invalid, NotFound, log
from . import salon as SA

CS, CD, CP, ST = db.salon_counter_staff, db.salon_counters, db.salon_clock_photos, db.staff_members
_ph = PasswordHasher()
PERMS = ("hoy", "agenda", "clientas", "productos", "gastos", "paquetes", "resenas", "whatsapp", "docs", "corte", "descuentos")
BASE = ("/salon/turnos", "/salon/caja", "/salon/mi-dia", "/salon/espera")       # every stylist at the counter
MAX_TRIES, LOCK = 5, timedelta(minutes=15)
PHOTO_DAYS = 60
COOKIE = "vo_counter"


def on(biz: dict) -> bool:
    return SA.enabled(biz) and (biz.get("features") or {}).get("salon_counter") is True


# ---------------------------------------------------------------- what a stylist may open
_PATHS = (("/salon/caja/corte", "corte"), ("/salon/caja/terminal", "corte"), ("/salon/caja", None), ("/salon/turnos", None),
          ("/salon/mi-dia", None), ("/salon/espera", None), ("/salon/agenda", "agenda"), ("/salon/cita", "hoy"), ("/salon/diploma", "hoy"),
          ("/salon/clientas", "clientas"), ("/salon/clienta", "clientas"), ("/salon/foto", "clientas"),
          ("/salon/consentimiento", "clientas"), ("/salon/productos", "productos"), ("/salon/gastos", "gastos"),
          ("/salon/gasto", "gastos"), ("/salon/paquetes", "paquetes"), ("/salon/resenas", "resenas"),
          ("/salon/whatsapp", "whatsapp"), ("/salon/documentos", "docs"), ("/salon/documento", "docs"),
          ("/salon/piel", None))                       # piel02: skin cards — every stylist who does facials
NAV_PERM = {"salon_hoy": "hoy", "salon_agenda": "agenda", "salon_clientas": "clientas", "salon_productos": "productos",
            "salon_gastos": "gastos", "salon_paquetes": "paquetes", "salon_resenas": "resenas", "salon_whatsapp": "whatsapp",
            "salon_docs": "docs", "salon_caja": None, "salon_turnos": None, "salon_midia": None, "salon_espera": None, "salon_piel": None}


def need_for(path: str) -> tuple[bool, str | None]:
    """(known, the permission it needs — None = every stylist) for a /salon path; unknown paths are the owner's."""
    if path in ("/salon", "/salon/"):
        return True, "hoy"
    for p, perm in _PATHS:
        if path == p or path.startswith(p + "/") or path.startswith(p + "?"):
            return True, perm
    return False, None


def perms_of(conn: Connection, business_id: UUID, staff_id: UUID | None) -> dict:
    r = conn.execute(select(CS).where(CS.c.business_id == business_id, CS.c.staff_id == staff_id)).mappings().first() if staff_id else None
    return {"perms": set(r["perms"]) if r else set(), "discount_bp": r["discount_bp"] if r else 0, "has_pin": bool(r and r["pin_hash"])}


def staff_of_user(conn: Connection, business_id: UUID, user_id) -> dict | None:
    if not user_id:
        return None
    r = conn.execute(select(ST).where(ST.c.business_id == business_id, ST.c.user_id == UUID(str(user_id)))).mappings().first()
    return dict(r) if r else None


def allowed(conn: Connection, biz: dict, user_id, path: str) -> bool:
    known, perm = need_for(path)
    if not known:
        return False
    if perm is None:
        return True
    st = staff_of_user(conn, biz["id"], user_id)
    return bool(st) and perm in perms_of(conn, biz["id"], st["id"])["perms"]


def nav_ok(conn: Connection, biz: dict, user_id) -> set:
    st = staff_of_user(conn, biz["id"], user_id)
    mine = perms_of(conn, biz["id"], st["id"])["perms"] if st else set()
    return {pg for pg, perm in NAV_PERM.items() if perm is None or perm in mine}


def set_access(conn: Connection, biz: dict, actor: str, staff_id: UUID, perms, discount_bp: int = 0) -> None:
    clean = sorted({p for p in (perms or []) if p in PERMS})
    if not isinstance(discount_bp, int) or not 0 <= discount_bp <= 10_000:
        raise Invalid("Descuento: de 0 a 100 % · Discount: 0 to 100 %", "discount")
    if "descuentos" not in clean:
        discount_bp = 0
    _member(conn, biz, staff_id)
    vals = {"perms": clean, "discount_bp": discount_bp, "updated_at": func.now()}
    conn.execute(pg_insert(CS).values(staff_id=staff_id, business_id=biz["id"], **vals).on_conflict_do_update(index_elements=[CS.c.staff_id], set_=vals))
    log(conn, biz["id"], "salon.counter_access", actor, staff_id, {"perms": clean, "discount_bp": discount_bp})


def _member(conn: Connection, biz: dict, staff_id: UUID) -> dict:
    m = conn.execute(select(ST).where(ST.c.business_id == biz["id"], ST.c.id == staff_id)).mappings().first()
    if not m:
        raise NotFound("staff")
    return dict(m)


# ---------------------------------------------------------------- PIN
def set_pin(conn: Connection, biz: dict, actor: str, staff_id: UUID, pin: str) -> None:
    """4–6 digits. She gets her own sign-in if she has none (a random password nobody sees), so what she does is hers."""
    pin = (pin or "").strip()
    if not (pin.isdigit() and 4 <= len(pin) <= 6):
        raise Invalid("PIN: de 4 a 6 números · PIN: 4 to 6 digits", "pin")
    m = _member(conn, biz, staff_id)
    if not m["user_id"]:
        base = "".join(ch for ch in m["name"].lower().split(" ")[0] if ch.isalnum() and ch.isascii()) or "equipo"
        for i in range(50):
            un = base if i == 0 else f"{base}{i + 1}"
            try:
                SA.set_login(conn, biz, actor, staff_id, un, secrets.token_urlsafe(24))
                break
            except Invalid as e:
                if e.field != "username":
                    raise
        else:
            raise Invalid("No pude crear su usuario · Couldn't make her sign-in", "pin")
    vals = {"pin_hash": _ph.hash(pin), "failed": 0, "locked_until": None, "updated_at": func.now()}
    conn.execute(pg_insert(CS).values(staff_id=staff_id, business_id=biz["id"], **vals).on_conflict_do_update(index_elements=[CS.c.staff_id], set_=vals))
    log(conn, biz["id"], "salon.counter_pin_set", actor, staff_id)


def counter_people(conn: Connection, business_id: UUID) -> list[dict]:
    q = (select(ST.c.id, ST.c.name, ST.c.color, ST.c.user_id).join(CS, CS.c.staff_id == ST.c.id)
         .where(ST.c.business_id == business_id, ST.c.active, CS.c.pin_hash.isnot(None)).order_by(ST.c.name))
    return [dict(r) for r in conn.execute(q).mappings()]


def check_pin(conn: Connection, biz: dict, staff_id: UUID, pin: str, now: datetime | None = None) -> tuple[str, dict | None]:
    """-> ("ok", staff) | ("wrong", None) | ("locked", None | {"notice": the owner's note to send now}). The 5th wrong PIN
    locks her name 15 minutes and the owner is told."""
    now = now or datetime.now(timezone.utc)
    r = conn.execute(select(CS, ST.c.name, ST.c.user_id, ST.c.active).join(ST, ST.c.id == CS.c.staff_id)
                     .where(CS.c.business_id == biz["id"], CS.c.staff_id == staff_id).with_for_update(of=CS)).mappings().first()
    if not r or not r["pin_hash"] or not r["active"] or not r["user_id"]:
        return "wrong", None
    if r["locked_until"] and r["locked_until"] > now:
        return "locked", None
    try:
        _ph.verify(r["pin_hash"], (pin or "").strip())
    except (VerifyMismatchError, VerificationError):
        n = r["failed"] + 1
        lock = now + LOCK if n >= MAX_TRIES else None
        conn.execute(update(CS).where(CS.c.staff_id == staff_id).values(failed=0 if lock else n, locked_until=lock))
        log(conn, biz["id"], "salon.counter_pin_wrong", "counter", staff_id, {"locked": bool(lock)})
        if lock:
            from . import owner as OW
            es = not OW.lang_of(biz).startswith("en")
            text = (f"🔒 Mostrador: 5 PIN equivocados para {r['name']}. Su nombre queda bloqueado 15 minutos." if es else
                    f"🔒 Counter: 5 wrong PINs for {r['name']}. Her name is locked for 15 minutes.")
            a = OW.ask(conn, biz, "notice", text, {"text": text}, by="valeria", dedupe=f"counter:lock:{staff_id}:{now:%Y%m%d%H%M}",
                       owner_says_go=True, now=now)
            return "locked", {"notice": a["id"] if a else None}
        return "wrong", None
    conn.execute(update(CS).where(CS.c.staff_id == staff_id).values(failed=0, locked_until=None))
    log(conn, biz["id"], "salon.counter_in", f"user:{r['user_id']}", staff_id)
    return "ok", {"id": staff_id, "name": r["name"], "user_id": r["user_id"]}


# ---------------------------------------------------------------- the device
def _h(token: str) -> str:
    return hashlib.sha256((token or "").encode()).hexdigest()


def new_device(conn: Connection, biz: dict, actor: str, name: str = "") -> str:
    token = secrets.token_urlsafe(32)
    did = conn.execute(insert(CD).values(business_id=biz["id"], token_hash=_h(token), name=(name or "Mostrador")[:80],
                                         created_by=actor[:100]).returning(CD.c.id)).scalar()
    log(conn, biz["id"], "salon.counter_device_made", actor, did)
    return token


def device(conn: Connection, biz: dict, token: str | None) -> dict | None:
    if not token:
        return None
    r = conn.execute(select(CD).where(CD.c.business_id == biz["id"], CD.c.token_hash == _h(token), CD.c.revoked_at.is_(None))).mappings().first()
    if r:
        conn.execute(update(CD).where(CD.c.id == r["id"]).values(last_seen=func.now()))
    return dict(r) if r else None


def devices(conn: Connection, business_id: UUID) -> list[dict]:
    return [dict(r) for r in conn.execute(select(CD).where(CD.c.business_id == business_id, CD.c.revoked_at.is_(None))
                                          .order_by(CD.c.created_at)).mappings()]


def revoke(conn: Connection, biz: dict, actor: str, device_id: UUID) -> None:
    if not conn.execute(update(CD).where(CD.c.business_id == biz["id"], CD.c.id == device_id, CD.c.revoked_at.is_(None))
                        .values(revoked_at=func.now())).rowcount:
        raise NotFound("device")
    log(conn, biz["id"], "salon.counter_device_revoked", actor, device_id)


# ---------------------------------------------------------------- the clock-in photo
def _jpeg(raw: bytes) -> bytes:
    from PIL import Image, ImageOps
    try:
        im = Image.open(io.BytesIO(raw))
        im = ImageOps.exif_transpose(im).convert("RGB")
    except Exception:                                           # noqa: BLE001 — not a photo
        raise Invalid("La foto no se pudo leer · The photo couldn't be read", "photo") from None
    im.thumbnail((640, 640))
    out = io.BytesIO()
    im.save(out, "JPEG", quality=78)
    return out.getvalue()


def save_photo(conn: Connection, biz: dict, entry_id: UUID, kind: str, raw: bytes) -> None:
    if not raw or len(raw) > 12_000_000:
        raise Invalid("Tome la foto para marcar · Take the photo to clock", "photo")
    conn.execute(insert(CP).values(business_id=biz["id"], entry_id=entry_id, kind=kind, mime="image/jpeg", data=_jpeg(raw)))


def photos_for(conn: Connection, business_id: UUID, entry_ids: list) -> dict:
    """entry_id → {"in": photo id, "out": photo id}."""
    out: dict = {}
    if not entry_ids:
        return out
    for r in conn.execute(select(CP.c.id, CP.c.entry_id, CP.c.kind).where(CP.c.business_id == business_id, CP.c.entry_id.in_(entry_ids))):
        out.setdefault(r.entry_id, {})[r.kind] = r.id
    return out


def photo(conn: Connection, business_id: UUID, photo_id: UUID) -> tuple[bytes, str]:
    r = conn.execute(select(CP.c.data, CP.c.mime).where(CP.c.business_id == business_id, CP.c.id == photo_id)).first()
    if not r:
        raise NotFound("photo")
    return r.data, r.mime


def purge(now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    with db.tx() as conn:
        return conn.execute(CP.delete().where(CP.c.created_at < now - timedelta(days=PHOTO_DAYS))).rowcount


def round_(now: datetime | None = None, http=None) -> dict:
    """The job step: clock-in photos older than 60 days are erased."""
    return {"photos_erased": purge(now)}


# ---------------------------------------------------------------- her day
def my_day(conn: Connection, biz: dict, staff_id: UUID) -> dict:
    """Her hours today and this week, her services today (with the time each was rung), her week's pay so far."""
    from . import salonpayroll as PRL
    from . import staff as SF
    d = SA.today(biz)
    now = datetime.now(timezone.utc)
    ws = PRL.monday(d)

    def mins(es):
        return sum(int(((e["out_at"] or now) - e["in_at"]).total_seconds() // 60) for e in es if not e["voided"])
    today_e = SF.entries(conn, biz, d, d, staff_id=staff_id)
    week_e = SF.entries(conn, biz, ws, d, staff_id=staff_id)
    sid = str(staff_id)
    rings = []
    for c in SA.checkouts(conn, biz["id"], d):
        for ln in c["lines"]:
            if ln.get("staff_id") == sid and ln.get("kind") != "product":
                rings.append({"at": c["created_at"], "name": ln.get("name") or "", "minor": int(ln.get("unit_minor") or 0) * int(ln.get("qty") or 1)})
    rings.sort(key=lambda r: r["at"])
    row = next((r for r in PRL.sheet(conn, biz, ws) if r["staff_id"] == staff_id), None) if PRL.on(biz) else None
    st, en = SA._span(biz, d)                                    # counterday01: her appointments today (with the child's notes)
    tz = SA.tz(biz)
    appts = [v for v in SA.visits(conn, biz, st, en, staff_id=staff_id)]
    from . import salonkids as KS
    if KS.on(biz) and appts:
        kv = KS.visit_kids(conn, biz["id"], [v["id"] for v in appts])
        for v in appts:
            k = kv.get(v["id"])
            v["kid"] = k and {**k, "age": KS.age(k.get("birthday"), d)}
    for v in appts:
        v["hm"] = v["starts_at"].astimezone(tz).strftime("%H:%M")
    stars = None
    if PRL.on(biz):                                              # counterday01: the parents' stars about her (30 days)
        rt = PRL.ratings(conn, biz, d - timedelta(days=29), d)
        mine = [r for r in rt["rows"] if sid in r["staff_ids"]]
        stars = {"n": len(mine), "avg": round(sum(r["stars"] for r in mine) / len(mine), 1) if mine else None,
                 "rows": [{"stars": r["stars"], "comment": r["comment"], "at": r["rated_at"]} for r in mine[:10]]}
    return {"today_min": mins(today_e), "week_min": mins(week_e), "rings": rings, "week": row, "open": SF.open_entry(conn, biz["id"], staff_id),
            "appts": appts, "stars": stars, "brk": open_break(conn, biz["id"], staff_id)}


# ---------------------------------------------------------------- counterday01 (v0.84.0): walk-ins, breaks, «se acabó»
WK, BR = db.salon_walkins, db.salon_breaks
WALKIN_STUCK = timedelta(minutes=60)                            # taken and not charged after this long = flagged


def add_walkin(conn: Connection, biz: dict, actor: str, child: str, phone: str = "") -> dict:
    """A child who walks in: written down at once (with the parent's phone when given — the family's record, stamps, receipt)."""
    child = " ".join((child or "").split())[:120]
    if not child:
        raise Invalid("Escriba el nombre del niño o niña · Write the child's name", "child")
    cid = None
    if (phone or "").strip():
        cid = SA.client_for(conn, biz, actor, f"Familia de {child}", phone)
    row = dict(conn.execute(insert(WK).values(business_id=biz["id"], day=SA.today(biz), child=child, phone=(phone or "").strip()[:40],
                                              contact_id=cid, created_by=actor[:100]).returning(WK)).mappings().one())
    log(conn, biz["id"], "salon.walkin_added", actor, row["id"], {"child": child})
    return row


def walkins(conn: Connection, biz: dict, d=None) -> list[dict]:
    d = d or SA.today(biz)
    q = (select(WK, ST.c.name.label("stylist")).select_from(WK.outerjoin(ST, ST.c.id == WK.c.staff_id))
         .where(WK.c.business_id == biz["id"], WK.c.day == d).order_by(WK.c.created_at))
    return [dict(r) for r in conn.execute(q).mappings()]


def _wk(conn: Connection, biz: dict, wid: UUID) -> dict:
    r = conn.execute(select(WK).where(WK.c.business_id == biz["id"], WK.c.id == wid).with_for_update()).mappings().first()
    if not r:
        raise NotFound("walkin")
    return dict(r)


def take_walkin(conn: Connection, biz: dict, actor: str, wid: UUID, staff_id: UUID) -> dict:
    w = _wk(conn, biz, wid)
    if w["status"] != "waiting":
        raise Invalid("Ya lo está atendiendo alguien · Someone is already on it", "walkin")
    conn.execute(update(WK).where(WK.c.id == wid).values(status="serving", staff_id=staff_id, started_at=func.now()))
    log(conn, biz["id"], "salon.walkin_taken", actor, wid, {"staff_id": str(staff_id)})
    return {**w, "status": "serving", "staff_id": staff_id}


def left_walkin(conn: Connection, biz: dict, actor: str, wid: UUID, reason: str) -> None:
    w = _wk(conn, biz, wid)
    reason = " ".join((reason or "").split())[:300]
    if len(reason) < 3:
        raise Invalid("Escriba por qué se fue · Write why they left", "reason")
    if w["status"] in ("done", "left"):
        return
    conn.execute(update(WK).where(WK.c.id == wid).values(status="left", note=reason, ended_at=func.now(), ended_by=actor[:100]))
    log(conn, biz["id"], "salon.walkin_left", actor, wid, {"reason": reason})


def walkin_charged(conn: Connection, biz: dict, wid: UUID, checkout_id: UUID, actor: str) -> None:
    conn.execute(update(WK).where(WK.c.business_id == biz["id"], WK.c.id == wid, WK.c.status.in_(("waiting", "serving")))
                 .values(status="done", checkout_id=checkout_id, ended_at=func.now(), ended_by=actor[:100]))


def walkin_flags(conn: Connection, biz: dict, d=None, now: datetime | None = None) -> dict:
    """The day's walk-ins: how many came, were charged, left (and who marked it), and taken > 60 min with no charge."""
    now = now or datetime.now(timezone.utc)
    rows = walkins(conn, biz, d)
    stuck = [w for w in rows if w["status"] == "serving" and w["started_at"] and now - w["started_at"] > WALKIN_STUCK]
    names = {}
    for w in rows:
        if w["status"] == "left" and w["ended_by"].startswith("user:"):
            st = staff_of_user(conn, biz["id"], w["ended_by"][5:])
            names[w["id"]] = st["name"] if st else ""
    return {"n": len(rows), "done": sum(1 for w in rows if w["status"] == "done"), "left": [{**w, "by": names.get(w["id"], "")} for w in rows if w["status"] == "left"],
            "stuck": stuck, "waiting": sum(1 for w in rows if w["status"] == "waiting")}


def open_break(conn: Connection, business_id: UUID, staff_id: UUID) -> dict | None:
    r = conn.execute(select(BR).where(BR.c.business_id == business_id, BR.c.staff_id == staff_id, BR.c.ended_at.is_(None))).mappings().first()
    return dict(r) if r else None


def toggle_break(conn: Connection, biz: dict, actor: str, staff_id: UUID) -> str:
    """«Pausa» / «Regresé» — only while clocked in. -> "on" | "off"."""
    from . import staff as SF
    if not SF.open_entry(conn, biz["id"], staff_id):
        raise Invalid("Primero marque su entrada · Clock in first", "break")
    b = open_break(conn, biz["id"], staff_id)
    if b:
        conn.execute(update(BR).where(BR.c.id == b["id"]).values(ended_at=func.now()))
        log(conn, biz["id"], "salon.break_end", actor, b["id"])
        return "off"
    bid = conn.execute(insert(BR).values(business_id=biz["id"], staff_id=staff_id).returning(BR.c.id)).scalar()
    log(conn, biz["id"], "salon.break_start", actor, bid)
    return "on"


def close_breaks(conn: Connection, business_id: UUID, staff_id: UUID) -> None:
    conn.execute(update(BR).where(BR.c.business_id == business_id, BR.c.staff_id == staff_id, BR.c.ended_at.is_(None)).values(ended_at=func.now()))


def breaks_between(conn: Connection, business_id: UUID, a: datetime, b: datetime, now: datetime | None = None) -> dict:
    """staff_id (str) → [(start, end)] of breaks overlapping a..b (an open one runs to now)."""
    now = now or datetime.now(timezone.utc)
    out: dict = {}
    for r in conn.execute(select(BR).where(BR.c.business_id == business_id, BR.c.started_at < b,
                                           (BR.c.ended_at.is_(None)) | (BR.c.ended_at > a))).mappings():
        out.setdefault(str(r["staff_id"]), []).append((r["started_at"], r["ended_at"] or now))
    return out


def tell_owner_out(conn: Connection, biz: dict, actor: str, who: str, what: str) -> dict | None:
    """«Se acabó…» — a stylist tells the owner something ran out. -> the note to send now."""
    from . import owner as OW
    what = " ".join((what or "").split())[:200]
    if len(what) < 2:
        raise Invalid("¿Qué se acabó? · What ran out?", "what")
    es = not OW.lang_of(biz).startswith("en")
    text = (f"📦 Se acabó: {what} — avisó {who}" if es else f"📦 Ran out: {what} — from {who}")
    log(conn, biz["id"], "salon.ran_out", actor, None, {"what": what})
    return OW.ask(conn, biz, "notice", text, {"text": text}, by="valeria", dedupe=f"counter:out:{actor}:{what.lower()}:{SA.today(biz)}",
                  owner_says_go=True)
