"""salonpay01 (v0.72): the salon's own Mercado Pago, wired through the salon admin.

* Ajustes: the owner pastes her Mercado Pago Access Token (checked against Mercado Pago before it is kept, sealed like
  every key). Her webhook secret is optional: every payment is read back from Mercado Pago with her token anyway.
* An «anticipo para apartar»: one amount for every service (blank = none). Her booking page and her WhatsApp then send
  her own pay link when someone books (bookpay.ask_deposit); a visit of several services asks it once.
* Caja: a deposit already paid comes off the bill (the register takes only the rest); the full price still counts for
  the stylist's commission.
* Every few minutes her Mercado Pago is read (last 3 days): a payment carrying one of our links' references marks that
  link paid if its notice never came; everything else that came into her account (Tap to Pay on her iPhone, a QR, a
  transfer) is listed in Caja and in the Corte, so she can match it to what was rung up. Those are never added to the
  totals by themselves (a tap she also rang up as «Tarjeta» would count twice).
* Corte and Reportes add the money paid online through her links (deposits) — it never went through the register.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from uuid import UUID

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from .. import db, money
from . import Invalid, log

PA, PY, MP, SV, AP = db.payment_accounts, db.payments, db.salon_mp_payments, db.booking_services, db.appointments
API = "https://api.mercadopago.com"
_log = logging.getLogger(__name__)


def _http(http=None) -> httpx.Client:
    return http or httpx.Client(timeout=20)


# ---------------------------------------------------------------- her account
def account(conn: Connection, business_id: UUID) -> dict | None:
    from . import payments as PM
    r = conn.execute(select(PA).where(PA.c.business_id == business_id, PA.c.provider == "mercadopago", PA.c.active)
                     .order_by(PA.c.created_at.desc())).mappings().first()
    return PM.public_account(r) if r else None


def connect(biz: dict, actor: str, token: str, webhook_secret: str = "", http=None) -> dict:
    """Her Access Token, checked with Mercado Pago first (a wrong or test token never gets kept)."""
    from . import payments as PM
    token = (token or "").strip()
    if not token.startswith("APP_USR-") or len(token) < 30:
        raise Invalid("Pegue el «Access Token» de producción (empieza con APP_USR-) · Paste the production Access Token (starts with APP_USR-)", "token")
    try:
        r = _http(http).get(f"{API}/users/me", headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError:
        raise Invalid("Mercado Pago no contestó; intente de nuevo · Mercado Pago didn't answer; try again", "token") from None
    if r.status_code != 200:
        raise Invalid("Mercado Pago no aceptó ese token · Mercado Pago did not accept that token", "token")
    me = r.json() or {}
    cfg = {"access_token": token, "note": (me.get("nickname") or me.get("email") or "")[:80]}
    if (webhook_secret or "").strip():
        cfg["webhook_secret"] = webhook_secret.strip()
    with db.tx() as conn:
        return PM.connect(conn, biz, actor, "mercadopago", cfg)


def disconnect(conn: Connection, biz: dict, actor: str) -> None:
    from . import payments as PM
    acc = account(conn, biz["id"])
    if acc:
        PM.disconnect(conn, biz["id"], actor, acc["id"])


# ---------------------------------------------------------------- the deposit to hold a time
def deposit(conn: Connection, business_id: UUID) -> int | None:
    """The amount most of her active services ask (None = no deposit)."""
    r = conn.execute(select(SV.c.deposit_minor, func.count()).where(SV.c.business_id == business_id, SV.c.active)
                     .group_by(SV.c.deposit_minor).order_by(func.count().desc())).first()
    return int(r[0]) if r and r[0] else None


def set_deposit(conn: Connection, biz: dict, actor: str, amount_minor: int | None) -> int:
    """One amount for every service (fixed, not a share); None or 0 = no deposit. -> services changed."""
    if amount_minor is not None and (not isinstance(amount_minor, int) or amount_minor < 0):
        raise Invalid("Anticipo · Deposit", "deposit")
    amt = amount_minor or None
    n = conn.execute(update(SV).where(SV.c.business_id == biz["id"]).values(deposit_minor=amt, deposit_bp=None)).rowcount
    log(conn, biz["id"], "salon.deposit_set", actor, None, {"deposit_minor": amt, "services": n})
    return n


def deposit_paid(conn: Connection, appt: dict) -> int:
    """What this visit already paid online (its deposit), else 0."""
    from . import bookpay as BP
    if not appt or not appt.get("deposit_minor") or not BP.paid(conn, appt):
        return 0
    if appt.get("deposit_payment_id"):
        amt = conn.execute(select(PY.c.amount_minor).where(PY.c.id == appt["deposit_payment_id"], PY.c.status == "paid")).scalar()
        if amt:
            return int(amt)
    return int(appt["deposit_minor"])


# ---------------------------------------------------------------- what came in (Corte, Reportes, Caja)
def _span(biz: dict, start: date, end: date) -> tuple[datetime, datetime]:
    from .salon import _span as S
    return S(biz, start, (end - start).days + 1)


def online(conn: Connection, biz: dict, start: date, end: date) -> dict:
    """Paid through her own links (deposits and other links): it never went through the register."""
    st, en = _span(biz, start, end)
    rows = [dict(r) for r in conn.execute(select(PY.c.id, PY.c.amount_minor, PY.c.description, PY.c.paid_at, PY.c.provider)
                                          .where(PY.c.business_id == biz["id"], PY.c.status == "paid", PY.c.provider != "cash",
                                                 PY.c.paid_at >= st, PY.c.paid_at < en).order_by(PY.c.paid_at)).mappings()]
    return {"rows": rows, "minor": sum(r["amount_minor"] for r in rows)}


def received(conn: Connection, biz: dict, start: date, end: date) -> dict:
    """Into her Mercado Pago outside our links (her iPhone, QR…), approved — to match against the register."""
    st, en = _span(biz, start, end)
    rows = [dict(r) for r in conn.execute(select(MP).where(MP.c.business_id == biz["id"], MP.c.status == "approved",
                                                           MP.c.paid_at >= st, MP.c.paid_at < en).order_by(MP.c.paid_at)).mappings()]
    return {"rows": rows, "minor": sum(r["amount_minor"] for r in rows)}


# ---------------------------------------------------------------- read her Mercado Pago
def _when(v) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


def sync(biz: dict, http=None, now: datetime | None = None) -> dict:
    from . import payments as PM
    now = now or datetime.now(timezone.utc)
    with db.tx() as conn:
        acc = conn.execute(select(PA).where(PA.c.business_id == biz["id"], PA.c.provider == "mercadopago", PA.c.active)
                           .order_by(PA.c.created_at.desc())).mappings().first()
    if not acc:
        return {"skipped": "no account"}
    cfg = PM._open(acc["config"])
    params = {"sort": "date_created", "criteria": "desc", "range": "date_created", "limit": 100,
              "begin_date": (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%S.000-00:00"),
              "end_date": now.strftime("%Y-%m-%dT%H:%M:%S.000-00:00")}
    r = _http(http).get(f"{API}/v1/payments/search", params=params, headers={"Authorization": f"Bearer {cfg['access_token']}"})
    if r.status_code != 200:
        return {"error": r.status_code}
    out = {"seen": 0, "ours_paid": 0, "kept": 0}
    for p in (r.json() or {}).get("results") or []:
        out["seen"] += 1
        mp_id, status = str(p.get("id") or ""), str(p.get("status") or "")[:20]
        if not mp_id:
            continue
        ref = p.get("external_reference") or ""
        try:
            ours = UUID(str(ref))
        except ValueError:
            ours = None
        if ours:                                               # one of our links: its notice may never have come
            if status == "approved" and PM._paid({"business_id": biz["id"], "provider": "mercadopago"}, ours, mp_id) == "paid":
                out["ours_paid"] += 1
            continue
        try:
            amt = money.to_minor(str(p.get("transaction_amount") or "0"), biz["currency"])
        except (ArithmeticError, ValueError, TypeError):
            continue
        card = p.get("card") or {}
        row = {"business_id": biz["id"], "mp_id": mp_id[:40], "amount_minor": amt, "status": status,
               "kind": str(p.get("payment_type_id") or "")[:30], "last4": (str(card.get("last_four_digits") or "")[:4] or None),
               "paid_at": _when(p.get("date_approved")) or _when(p.get("date_created"))}
        with db.tx() as conn:
            q = pg_insert(MP).values(**row)
            conn.execute(q.on_conflict_do_update(constraint="uq_salon_mp_payment",
                                                 set_={"status": q.excluded.status, "amount_minor": q.excluded.amount_minor}))
        out["kept"] += 1
    return out


def sync_all(http=None, now: datetime | None = None) -> dict:
    """Job step (every 5 minutes): every salon with the admin on and its own Mercado Pago connected (each one alone: one
    failing never stops the next)."""
    now = now or datetime.now(timezone.utc)
    if now.minute % 5:
        return {"skipped": "every 5 minutes"}
    with db.tx() as conn:
        rows = conn.execute(select(db.businesses).join(PA, PA.c.business_id == db.businesses.c.id)
                            .where(PA.c.provider == "mercadopago", PA.c.active,
                                   db.businesses.c.features["salon_admin"].astext == "true").distinct()).mappings().all()
    stats = {"salons": 0, "kept": 0, "ours_paid": 0, "failed": 0}
    for b in rows:
        try:
            r = sync(dict(b), http=http, now=now)
            stats["salons"] += 1
            stats["kept"] += r.get("kept", 0)
            stats["ours_paid"] += r.get("ours_paid", 0)
        except Exception:                                      # noqa: BLE001
            _log.exception("salon mp sync %s", b["id"])
            stats["failed"] += 1
    return stats
