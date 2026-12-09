"""salon70 (v0.70): the salon's own admin — built from the chair, not from the engine.

Hoy (who is coming, by hour and stylist; llegó / cobrar / no vino; allergies; unanswered skin questionnaires; the day's
money), Agenda (a column per stylist; book a free slot, move, block time off), Caja (charge the visit: its services and
products from the shelf, a stylist on each line, a discount, tips per stylist, cash/card/transfer; stock goes down; the
end-of-day close with tips and commission).

Underneath it is the same engine: appointments (deals.book / chatcal.move / set_appointment_status), the register
(pos.sell — the sale, the receipt, stock moves, the cash close) and the team (staff). What only a salon needs is kept
here: who did each line and the tips (salon_checkouts), commission on services and on products (salon_staff_pay),
«llegó» (salon_arrivals).

On for a business only when features.salon_admin is true.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from .. import db, money, phones, packs
from . import Invalid, NotFound, log

AP, CO, PAY, ARR = db.appointments, db.salon_checkouts, db.salon_staff_pay, db.salon_arrivals
SV, ST = db.booking_services, db.staff_members
METHODS = ("cash", "card", "other")                         # efectivo, tarjeta (her own terminal), transferencia
SLOT = 15


def enabled(biz: dict) -> bool:
    return not biz.get("suspended_at") and (biz.get("features") or {}).get("salon_admin") is True


def tz(biz: dict) -> ZoneInfo:
    return ZoneInfo(biz["timezone"])


def today(biz: dict, now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(tz(biz)).date()


def _span(biz: dict, d: date, days: int = 1) -> tuple[datetime, datetime]:
    st = datetime.combine(d, time(0), tz(biz))
    return st, st + timedelta(days=days)


# ---------------------------------------------------------------- the team (lanes of the agenda)
def team(conn: Connection, business_id: UUID) -> list[dict]:
    rows = [dict(r) for r in conn.execute(select(ST).where(ST.c.business_id == business_id, ST.c.active).order_by(ST.c.name)).mappings()]
    pay = {r.staff_id: r for r in conn.execute(select(PAY).where(PAY.c.business_id == business_id))}
    for r in rows:
        p = pay.get(r["id"])
        r["service_bp"], r["product_bp"] = (p.service_bp, p.product_bp) if p else (int(r.get("commission_bp") or 0), 0)
    return rows


def set_pay(conn: Connection, biz: dict, staff_id: UUID, service_bp: int, product_bp: int) -> None:
    for v in (service_bp, product_bp):
        if not isinstance(v, int) or not 0 <= v <= 10_000:
            raise Invalid("comisión: de 0 a 100 %", "commission")
    if not conn.execute(select(ST.c.id).where(ST.c.business_id == biz["id"], ST.c.id == staff_id)).first():
        raise NotFound("staff")
    conn.execute(pg_insert(PAY).values(staff_id=staff_id, business_id=biz["id"], service_bp=service_bp, product_bp=product_bp)
                 .on_conflict_do_update(index_elements=[PAY.c.staff_id], set_={"service_bp": service_bp, "product_bp": product_bp}))


# ---------------------------------------------------------------- Hoy / Agenda
def visits(conn: Connection, biz: dict, start: datetime, end: datetime, staff_id: UUID | None = None) -> list[dict]:
    """Appointments in a window with what the salon needs on screen."""
    from . import servicenotes as SNS
    q = (select(AP, db.contacts.c.name.label("client"), db.contacts.c.phone.label("phone"), ST.c.name.label("stylist"),
                ST.c.color.label("stylist_color"), ARR.c.arrived_at, CO.c.id.label("checkout_id"))
         .select_from(AP.outerjoin(db.contacts, db.contacts.c.id == AP.c.contact_id).outerjoin(ST, ST.c.id == AP.c.staff_id)
                      .outerjoin(ARR, ARR.c.appointment_id == AP.c.id).outerjoin(CO, CO.c.appointment_id == AP.c.id))
         .where(AP.c.business_id == biz["id"], AP.c.starts_at < end, AP.c.ends_at > start, AP.c.status != "cancelled")
         .order_by(AP.c.starts_at))
    if staff_id:
        q = q.where(AP.c.staff_id == staff_id)
    out, seen = [], set()
    for r in conn.execute(q).mappings():
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        v = dict(r)
        v["category"] = SNS.category_of(v["title"])
        v["warnings"] = SNS.reactions(conn, biz["id"], v["contact_id"]) if v["contact_id"] else []
        form = conn.execute(select(db.skin_forms.c.submitted_at).where(db.skin_forms.c.appointment_id == v["id"])).first()
        v["skin_pending"] = bool(form) and form.submitted_at is None
        v["state"] = ("paid" if v["checkout_id"] else "done" if v["status"] == "done" else "no_show" if v["status"] == "no_show"
                      else "here" if v["arrived_at"] else "coming")
        out.append(v)
    return out


def day_board(conn: Connection, biz: dict, d: date) -> dict:
    st, en = _span(biz, d)
    vs = visits(conn, biz, st, en)
    from . import pos as POS
    money_ = POS.day_summary(conn, biz, d)
    tips = sum(t["minor"] for c in checkouts(conn, biz["id"], d) for t in c["tips"])
    waiting = conn.execute(select(func.count()).select_from(db.conversations).where(
        db.conversations.c.business_id == biz["id"], db.conversations.c.needs_human.is_(True))).scalar() or 0
    return {"visits": vs, "sales_minor": money_["net_minor"] - tips, "tips_minor": tips, "count": len(vs),
            "paid": sum(1 for v in vs if v["state"] == "paid"), "waiting": waiting}


def hours_of(biz: dict, d: date) -> tuple[time, time]:
    """The first and last hour the salon works that day (the agenda's rows); closed = 9–19 so it can still be booked."""
    spans = (biz.get("hours") or {}).get(("mon", "tue", "wed", "thu", "fri", "sat", "sun")[d.weekday()]) or []
    if not spans:
        return time(9), time(19)
    a = min(s[0] for s in spans)
    b = max(s[1] for s in spans)
    return time(int(a[:2]), int(a[3:5])), time(int(b[:2]), int(b[3:5]))


def book(conn: Connection, biz: dict, actor: str, *, service_id: UUID, start: datetime, staff_id: UUID | None,
         contact_id: UUID | None = None, name: str = "", phone: str = "", note: str = "") -> dict:
    """The salon books by hand (phone, walk-in): a known client or a new one; that stylist's time must be free."""
    from . import booking as BK
    from . import deals as D
    svc = conn.execute(select(SV).where(SV.c.business_id == biz["id"], SV.c.id == service_id)).mappings().first()
    if not svc:
        raise NotFound("service")
    if not contact_id:
        if not (name or "").strip():
            raise Invalid("Escriba el nombre de la clienta · Write the client's name", "name")
        e164 = None
        if (phone or "").strip():
            try:
                e164 = phones.e164(phone, packs.country(biz["country"]))
            except phones.BadPhone:
                raise Invalid("Revise el teléfono · Check the phone", "phone") from None
        if e164:
            c = BK.customer(conn, biz, name=name.strip(), e164=e164)
        else:
            from . import contacts as C
            c = C.create(conn, biz, actor, {"name": name.strip()[:200]})
        contact_id = c["id"]
    end = start + timedelta(minutes=svc["minutes"])
    if BK.clash(conn, biz, start, end, staff_id):
        raise Invalid("Ese horario ya está ocupado para esa persona · That time is taken for that person", "start")
    return D.book(conn, biz, actor, {"title": svc["name"], "contact_id": contact_id, "starts_at": start, "ends_at": end,
                                     "service_id": svc["id"], "staff_id": staff_id, "notes": (note or "")[:1000], "checked": True})


def move(conn: Connection, biz: dict, actor: str, appt_id: UUID, start: datetime, staff_id: UUID | None) -> dict:
    from . import booking as BK
    from . import chatcal as CC
    ap = conn.execute(select(AP).where(AP.c.business_id == biz["id"], AP.c.id == appt_id)).mappings().first()
    if not ap:
        raise NotFound("appointment")
    end = start + (ap["ends_at"] - ap["starts_at"])
    if BK.clash(conn, biz, start, end, staff_id, ignore=appt_id):
        raise Invalid("Ese horario ya está ocupado para esa persona · That time is taken for that person", "start")
    if staff_id != ap["staff_id"]:
        conn.execute(update(AP).where(AP.c.id == appt_id).values(staff_id=staff_id))
    return CC.move(conn, biz, {**dict(ap), "staff_id": staff_id}, start, actor)


def arrived(conn: Connection, biz: dict, appt_id: UUID) -> None:
    if not conn.execute(select(AP.c.id).where(AP.c.business_id == biz["id"], AP.c.id == appt_id)).first():
        raise NotFound("appointment")
    conn.execute(pg_insert(ARR).values(appointment_id=appt_id, business_id=biz["id"]).on_conflict_do_nothing())


def block_time(conn: Connection, biz: dict, actor: str, staff_id: UUID, start: datetime, end: datetime, note: str = "") -> dict:
    from . import staff as SF
    return SF.add_time_off(conn, biz, actor, staff_id, start, end, note)


# ---------------------------------------------------------------- Caja
def checkout_draft(conn: Connection, biz: dict, appt_id: UUID | None) -> dict:
    """What the visit is: its service at today's price, the client, who did it."""
    if not appt_id:
        return {"appt": None, "lines": []}
    ap = conn.execute(select(AP).where(AP.c.business_id == biz["id"], AP.c.id == appt_id)).mappings().first()
    if not ap:
        raise NotFound("appointment")
    price = None
    if ap["service_id"]:
        price = conn.execute(select(SV.c.price_minor).where(SV.c.id == ap["service_id"])).scalar()
    return {"appt": dict(ap), "lines": [{"kind": "service", "name": ap["title"], "staff_id": str(ap["staff_id"]) if ap["staff_id"] else "",
                                         "qty": 1, "unit_minor": price}]}


def charge(biz: dict, actor: str, *, lines: list[dict], tips: list[dict], method: str, appt_id: UUID | None = None,
           contact_id: UUID | None = None, discount_minor: int = 0, cash_given_minor: int | None = None, note: str = "",
           user_id: UUID | None = None) -> dict:
    """Ring up the visit. Services and products go to the register (products by their shelf item: stock goes down,
    priced from the shelf); tips go in as their own lines so the drawer adds up, and are kept apart for the reports."""
    from . import pos as POS
    if method not in METHODS:
        raise Invalid("efectivo, tarjeta o transferencia · cash, card or transfer", "method")
    with db.tx() as conn:
        names = {str(r["id"]): r["name"] for r in team(conn, biz["id"])}
        ap = None
        if appt_id:
            ap = conn.execute(select(AP).where(AP.c.business_id == biz["id"], AP.c.id == appt_id)).mappings().first()
            if not ap:
                raise NotFound("appointment")
            if conn.execute(select(CO.c.id).where(CO.c.appointment_id == appt_id)).first():
                raise Invalid("Esta cita ya se cobró · This visit is already paid", "appointment")
            contact_id = contact_id or ap["contact_id"]
    pos_lines, kept = [], []
    for ln in lines or []:
        qty = int(ln.get("qty") or 1)
        staff = str(ln.get("staff_id") or "")
        if staff and staff not in names:
            raise Invalid("persona del equipo desconocida · unknown team member", "staff")
        if ln.get("kind") == "product":
            if not ln.get("item_id"):
                raise Invalid("producto sin elegir · pick the product", "lines")
            pos_lines.append({"item_id": ln["item_id"], "qty": qty})
            kept.append({"kind": "product", "item_id": str(ln["item_id"]), "staff_id": staff, "qty": qty})
        else:
            unit = ln.get("unit_minor")
            if not isinstance(unit, int) or unit <= 0:
                raise Invalid(f"{ln.get('name') or 'Servicio'}: escriba el precio · write the price", "lines")
            pos_lines.append({"description": (ln.get("name") or "Servicio")[:200], "qty": qty, "unit_minor": unit})
            kept.append({"kind": "service", "name": (ln.get("name") or "")[:200], "staff_id": staff, "qty": qty, "unit_minor": unit})
    tip_rows = []
    for t in tips or []:
        m = int(t.get("minor") or 0)
        if m <= 0:
            continue
        sid = str(t.get("staff_id") or "")
        if sid not in names:
            raise Invalid("propina: elija a quién · tip: pick who", "tips")
        tip_rows.append({"staff_id": sid, "minor": m})
        pos_lines.append({"description": f"Propina · {names[sid]}"[:200], "qty": 1, "unit_minor": m})
    if not kept:
        raise Invalid("Agregue un servicio o producto · Add a service or product", "lines")
    sale = POS.sell(biz, actor, lines=pos_lines, method=method, discount_minor=discount_minor, contact_id=contact_id,
                    cash_given_minor=cash_given_minor, note=note, user_id=user_id)
    with db.tx() as conn:
        for k, sl in zip([x for x in kept if x["kind"] == "product"], [x for x in sale["lines"] if x.get("item_id")]):
            k["name"], k["unit_minor"] = sl["description"], sl["unit_minor"]
        row = dict(conn.execute(insert(CO).values(business_id=biz["id"], sale_id=sale["id"], appointment_id=appt_id, contact_id=contact_id,
                                                  lines=kept, tips=tip_rows, day=sale["day"]).returning(CO)).mappings().one())
        if appt_id:
            conn.execute(update(AP).where(AP.c.id == appt_id, AP.c.status.in_(("booked", "confirmed"))).values(status="done", updated_at=func.now()))
        log(conn, biz["id"], "salon.checkout", actor, sale["id"], {"appointment_id": str(appt_id) if appt_id else None})
    return {"sale": sale, "checkout": row}


def checkouts(conn: Connection, business_id: UUID, d: date) -> list[dict]:
    rows = conn.execute(select(CO).select_from(CO.join(db.pos_sales, db.pos_sales.c.id == CO.c.sale_id))
                        .where(CO.c.business_id == business_id, CO.c.day == d, db.pos_sales.c.status.in_(("paid", "pending"))))
    return [dict(r) for r in rows.mappings()]


def day_close(conn: Connection, biz: dict, d: date) -> dict:
    """The end of the day: the register by method, tips per stylist, services and products per stylist, commission."""
    from . import pos as POS
    s = POS.day_summary(conn, biz, d)
    people = {str(r["id"]): {**r, "services_minor": 0, "products_minor": 0, "tips_minor": 0} for r in team(conn, biz["id"])}
    for c in checkouts(conn, biz["id"], d):
        for ln in c["lines"]:
            p = people.get(ln.get("staff_id") or "")
            if p:
                p["products_minor" if ln["kind"] == "product" else "services_minor"] += int(ln.get("unit_minor") or 0) * int(ln.get("qty") or 1)
        for t in c["tips"]:
            p = people.get(t["staff_id"])
            if p:
                p["tips_minor"] += t["minor"]
    for p in people.values():
        p["commission_minor"] = money.part(p["services_minor"], p["service_bp"]) + money.part(p["products_minor"], p["product_bp"])
    tips = sum(p["tips_minor"] for p in people.values())
    return {"register": s, "people": [p for p in people.values() if p["services_minor"] or p["products_minor"] or p["tips_minor"]],
            "tips_minor": tips, "closes": POS.closes(conn, biz["id"], day=d)}
