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
GIFT_WHY = {"gc_not_found": "No encuentro esa tarjeta · Card not found", "gc_not_paid": "Esa tarjeta no está pagada · Card not paid",
            "gc_void": "Esa tarjeta está cancelada · Card voided", "gc_expired": "Esa tarjeta venció · Card expired",
            "gc_not_enough": "La tarjeta no tiene saldo suficiente · Not enough balance", "gc_bad_amount": "Monto · Amount"}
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
    from . import salonplus as SP4
    SP4.annotate(conn, biz, out)                               # salon4: patch test, at her place, trial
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


def client_for(conn: Connection, biz: dict, actor: str, name: str, phone: str) -> UUID:
    """The client by her phone (found or added), or a new client by name when there's no phone."""
    from . import booking as BK
    if not (name or "").strip():
        raise Invalid("Escriba el nombre de la clienta · Write the client's name", "name")
    e164 = None
    if (phone or "").strip():
        try:
            e164 = phones.e164(phone, packs.country(biz["country"]))
        except phones.BadPhone:
            raise Invalid("Revise el teléfono · Check the phone", "phone") from None
    if e164:
        return BK.customer(conn, biz, name=name.strip(), e164=e164)["id"]
    from . import contacts as C
    return C.create(conn, biz, actor, {"name": name.strip()[:200]})["id"]


def book(conn: Connection, biz: dict, actor: str, *, service_id: UUID, start: datetime, staff_id: UUID | None,
         contact_id: UUID | None = None, name: str = "", phone: str = "", note: str = "", home_address: str = "",
         travel_minor: int | None = None, travel_minutes=0, trial_of: UUID | None = None) -> dict:
    """The salon books by hand (phone, walk-in): a known client or a new one; that stylist's time must be free.
    salon4: at the client's place (address, travel cost + minutes blocked around it) and/or the trial of an event visit."""
    from . import booking as BK
    from . import deals as D
    svc = conn.execute(select(SV).where(SV.c.business_id == biz["id"], SV.c.id == service_id)).mappings().first()
    if not svc:
        raise NotFound("service")
    if trial_of and not contact_id:                            # salon4: the trial is for the event's client
        contact_id = conn.execute(select(AP.c.contact_id).where(AP.c.business_id == biz["id"], AP.c.id == trial_of)).scalar()
    if not contact_id:
        contact_id = client_for(conn, biz, actor, name, phone)
    end = start + timedelta(minutes=svc["minutes"])
    if BK.clash(conn, biz, start, end, staff_id):
        raise Invalid("Ese horario ya está ocupado para esa persona · That time is taken for that person", "start")
    ap = D.book(conn, biz, actor, {"title": svc["name"], "contact_id": contact_id, "starts_at": start, "ends_at": end,
                                   "service_id": svc["id"], "staff_id": staff_id, "notes": (note or "")[:1000], "checked": True})
    if (home_address or "").strip() or trial_of:
        from . import salonplus as SP4
        SP4.save_visit(conn, biz, actor, ap, home_address=home_address, travel_minor=travel_minor, travel_minutes=travel_minutes,
                       trial_of=trial_of)
    return ap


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
    out = CC.move(conn, biz, {**dict(ap), "staff_id": staff_id}, start, actor)
    from . import salonplus as SP4
    SP4.moved(conn, biz, actor, appt_id)                       # salon4: the travel time goes with the visit
    return out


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
    from . import salonpay as SP
    from . import salonplus as SP4
    lines = [{"kind": "service", "name": ap["title"], "staff_id": str(ap["staff_id"]) if ap["staff_id"] else "",
              "qty": 1, "unit_minor": price}]
    ex = SP4.extras(conn, [ap["id"]]).get(ap["id"])
    if ex and ex["home_address"] and ex["travel_minor"]:       # salon4: the travel, no stylist (no commission on it)
        lines.append({"kind": "service", "name": "Traslado · Travel", "staff_id": "", "qty": 1, "unit_minor": ex["travel_minor"]})
    return {"appt": dict(ap), "deposit_paid_minor": SP.deposit_paid(conn, dict(ap)), "lines": lines}


def charge(biz: dict, actor: str, *, lines: list[dict], tips: list[dict], method: str, appt_id: UUID | None = None,
           contact_id: UUID | None = None, discount_minor: int = 0, cash_given_minor: int | None = None, note: str = "",
           user_id: UUID | None = None, gift_code: str = "", gift_minor: int = 0) -> dict:
    """Ring up the visit. Services and products go to the register (products by their shelf item: stock goes down,
    priced from the shelf); tips go in as their own lines so the drawer adds up, and are kept apart for the reports."""
    from . import pos as POS
    from . import salonpayroll as PRL
    if method not in METHODS and not (method == "link" and PRL.on(biz)):   # payroll01: «pago con el celular» = her own pay link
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
            from . import salonpay as SP
            prepaid = SP.deposit_paid(conn, dict(ap))         # salonpay01: paid online to hold the time — comes off the bill
        else:
            prepaid = 0
    pos_lines, kept = [], []
    for ln in lines or []:
        qty = int(ln.get("qty") or 1)
        staff = str(ln.get("staff_id") or "")
        if staff and staff not in names:
            raise Invalid("persona del equipo desconocida · unknown team member", "staff")
        if ln.get("kind") == "package":                       # salon71: a prepaid session — nothing at the register
            if not ln.get("package_id"):
                raise Invalid("paquete sin elegir · pick the package", "lines")
            kept.append({"kind": "service", "name": (ln.get("name") or "")[:200], "staff_id": staff, "qty": 1, "unit_minor": 0,
                         "package_id": str(ln["package_id"])})
        elif ln.get("kind") == "product":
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
    packs = [k for k in kept if k.get("package_id")]
    if packs:                                                  # salon71: the package is hers and has sessions left — checked before any money moves
        from . import facial as FA
        with db.tx() as conn:
            mine = {str(p["id"]): p for p in FA.packages_of(conn, biz["id"], contact_id)}
        for k in packs:
            p = mine.get(k["package_id"])
            if not p or p["left"] < 1:
                raise Invalid("Ese paquete no tiene sesiones · That package has no sessions left", "lines")
            k["name"] = k["name"] or p["name"]
            k["value_minor"] = (p["price_minor"] or 0) // max(1, p["sessions_total"])     # what one session is worth (for commission)
    gift = None
    if gift_code.strip() or gift_minor:                        # salon71: a gift card pays part (or all): its balance goes down first,
        from . import giftcards as GC                          # the register takes only the rest; put back if the sale can't be made
        if not isinstance(gift_minor, int) or gift_minor <= 0:
            raise Invalid("Tarjeta de regalo: ¿cuánto usa? · Gift card: how much?", "gift")
        if gift_minor > sum(x.get("unit_minor", 0) * x.get("qty", 1) for x in pos_lines) - discount_minor:
            raise Invalid("La tarjeta paga más que la cuenta · The card pays more than the bill", "gift")
        try:
            with db.tx() as conn:
                gift = GC.redeem(conn, biz, actor, gift_code, gift_minor, note="Caja")
        except Invalid as e:
            raise Invalid(GIFT_WHY.get(str(e), str(e)), "gift") from None
        discount_minor += gift_minor
        note = (f"Tarjeta de regalo {gift['code'][-4:]}: {money.to_major(gift_minor, biz['currency'])} · " + note)[:500]
    if prepaid and pos_lines:
        bill = sum(x.get("unit_minor", 0) * x.get("qty", 1) for x in pos_lines) - discount_minor
        used = max(0, min(prepaid, bill))                      # never more than what is left to pay
        if used:
            discount_minor += used
            note = (f"Anticipo pagado en línea: {money.to_major(used, biz['currency'])} · " + note)[:500]
    try:
        sale = POS.sell(biz, actor, lines=pos_lines, method=method, discount_minor=discount_minor, contact_id=contact_id,
                        cash_given_minor=cash_given_minor, note=note, user_id=user_id) if pos_lines else None
    except Exception:
        if gift:
            with db.tx() as conn:
                conn.execute(update(db.gift_cards).where(db.gift_cards.c.id == gift["id"])
                             .values(balance_minor=db.gift_cards.c.balance_minor + gift_minor, updated_at=func.now()))
                conn.execute(db.gift_card_uses.delete().where(db.gift_card_uses.c.id == conn.execute(
                    select(db.gift_card_uses.c.id).where(db.gift_card_uses.c.gift_card_id == gift["id"])
                    .order_by(db.gift_card_uses.c.created_at.desc()).limit(1)).scalar()))
        raise
    with db.tx() as conn:
        from . import facial as FA
        for k in packs:
            if not FA.use_session(conn, biz["id"], UUID(k["package_id"])):
                raise Invalid("Ese paquete no tiene sesiones · That package has no sessions left", "lines")
        for k, sl in zip([x for x in kept if x["kind"] == "product"], [x for x in (sale["lines"] if sale else []) if x.get("item_id")]):
            k["name"], k["unit_minor"] = sl["description"], sl["unit_minor"]
        row = dict(conn.execute(insert(CO).values(business_id=biz["id"], sale_id=sale["id"] if sale else None, appointment_id=appt_id,
                                                  contact_id=contact_id, lines=kept, tips=tip_rows,
                                                  day=sale["day"] if sale else today(biz)).returning(CO)).mappings().one())
        if appt_id:
            conn.execute(update(AP).where(AP.c.id == appt_id, AP.c.status.in_(("booked", "confirmed"))).values(status="done", updated_at=func.now()))
        log(conn, biz["id"], "salon.checkout", actor, sale["id"] if sale else row["id"], {"appointment_id": str(appt_id) if appt_id else None})
    return {"sale": sale, "checkout": row}


def checkouts(conn: Connection, business_id: UUID, d: date, until: date | None = None) -> list[dict]:
    """The checkouts of a day (or of the days d..until), of sales paid (not refunded, voided — or still waiting for a phone
    payment: payroll01, a pay link not yet paid counts nothing until it is)."""
    rows = conn.execute(select(CO).select_from(CO.outerjoin(db.pos_sales, db.pos_sales.c.id == CO.c.sale_id))
                        .where(CO.c.business_id == business_id, CO.c.day >= d, CO.c.day <= (until or d),
                               CO.c.sale_id.is_(None) | (db.pos_sales.c.status == "paid")))
    return [dict(r) for r in rows.mappings()]


def earnings(conn: Connection, biz: dict, start: date, end: date) -> list[dict]:
    """salon71: what each person did between two days (both included): services, products, tips, commission, visits."""
    people = {str(r["id"]): {**r, "services_minor": 0, "products_minor": 0, "tips_minor": 0, "services_n": 0}
              for r in team(conn, biz["id"])}
    for c in checkouts(conn, biz["id"], start, end):
        for ln in c["lines"]:
            p = people.get(ln.get("staff_id") or "")
            if p:
                amt = int(ln.get("value_minor") or ln.get("unit_minor") or 0) * int(ln.get("qty") or 1)   # a package session counts at its worth
                if ln["kind"] == "product":
                    p["products_minor"] += amt
                else:
                    p["services_minor"] += amt
                    p["services_n"] += int(ln.get("qty") or 1)
        for t in c["tips"]:
            p = people.get(t["staff_id"])
            if p:
                p["tips_minor"] += t["minor"]
    for p in people.values():
        p["commission_minor"] = money.part(p["services_minor"], p["service_bp"]) + money.part(p["products_minor"], p["product_bp"])
        p["owed_minor"] = p["commission_minor"] + p["tips_minor"]
    return list(people.values())


def day_close(conn: Connection, biz: dict, d: date) -> dict:
    """The end of the day: the register by method, tips per stylist, services and products per stylist, commission."""
    from . import pos as POS
    s = POS.day_summary(conn, biz, d)
    people = {str(p["id"]): p for p in earnings(conn, biz, d, d)}
    tips = sum(p["tips_minor"] for p in people.values())
    from . import salonpay as SP
    return {"register": s, "people": [p for p in people.values() if p["services_minor"] or p["products_minor"] or p["tips_minor"]],
            "tips_minor": tips, "closes": POS.closes(conn, biz["id"], day=d),
            "online": SP.online(conn, biz, d, d), "mp": SP.received(conn, biz, d, d), "mp_on": bool(SP.account(conn, biz["id"]))}


# ---------------------------------------------------------------- salon71: Equipo, Servicios y precios
def add_person(conn: Connection, biz: dict, actor: str, *, name: str, phone: str = "", color: str = "",
               service_bp: int = 0, product_bp: int = 0) -> dict:
    """A stylist: on the agenda (bookable) with her commission."""
    from . import staff as SF
    m = SF.add_member(conn, biz, actor, {"name": name, "phone": phone, **({"color": color} if color else {})})
    SF.set_booking(conn, biz, actor, m["id"], bookable=True)
    set_pay(conn, biz, m["id"], service_bp, product_bp)
    return m


def remove_person(conn: Connection, biz: dict, actor: str, staff_id: UUID) -> None:
    """Off the team and the agenda; her past visits, sales and pay stay as they were."""
    from . import staff as SF
    SF.patch_member(conn, biz, actor, staff_id, {"active": False})


def services_by_category(conn: Connection, business_id: UUID) -> list[dict]:
    from . import booking as BK
    from . import salonplus as SP4
    o = SP4.opts(conn, business_id)
    staff_of = {}
    for r in conn.execute(select(db.booking_service_staff)):
        staff_of.setdefault(r.service_id, []).append(r.staff_id)
    groups: dict[str, list] = {}
    for s in BK.services(conn, business_id):
        cat, _, nm = s["name"].partition(" · ")
        cat, nm = (cat, nm) if nm else ("Otros", s["name"])
        groups.setdefault(cat, []).append({**s, "short": nm, "category": cat, "staff_ids": staff_of.get(s["id"], []),
                                           **{k: bool((o.get(s["id"]) or {}).get(k)) for k in ("patch_test", "home", "trial")}})
    return [{"name": k, "items": v} for k, v in groups.items()]


def save_service(conn: Connection, biz: dict, actor: str, service_id: UUID | None, *, category: str, name: str,
                 minutes, price_minor, staff_ids: list | None = None, active: bool = True, flags: dict | None = None) -> dict:
    """Add or change a service: «Categoría · Servicio», minutes, price (blank = ask), who does it (none = anyone), on/off."""
    from . import booking as BK
    BS = db.booking_services
    cat, nm = " ".join((category or "").split())[:40], " ".join((name or "").split())
    if not nm:
        raise Invalid("Nombre del servicio · Service name", "name")
    full = f"{cat} · {nm}"[:120] if cat else nm[:120]
    try:
        mins = int(minutes)
    except (TypeError, ValueError):
        raise Invalid("Minutos · Minutes", "minutes") from None
    if not 5 <= mins <= 1440:
        raise Invalid("Minutos: de 5 a 1440 · Minutes: 5 to 1440", "minutes")
    if price_minor is not None and (not isinstance(price_minor, int) or price_minor < 0):
        raise Invalid("Precio · Price", "price")
    if service_id is None:
        svc = BK.add_service(conn, biz, actor, name=full, minutes=mins, price_minor=price_minor)
        service_id = svc["id"]
        if staff_ids is not None:
            BK.save_options(conn, biz, actor, service_id, {"staff_ids": [str(x) for x in staff_ids]})
        if flags is not None:
            from . import salonplus as SP4
            SP4.set_opts(conn, biz, service_id, **flags)
        return {"id": service_id}
    if not conn.execute(update(BS).where(BS.c.business_id == biz["id"], BS.c.id == service_id)
                        .values(name=full, minutes=mins, price_minor=price_minor, active=True)).rowcount:
        raise NotFound("service")
    if staff_ids is not None:                                  # who does it — saved while it's on (the engine only edits active services)
        BK.save_options(conn, biz, actor, service_id, {"staff_ids": [str(x) for x in staff_ids]})
    if not active:
        conn.execute(update(BS).where(BS.c.id == service_id).values(active=False))
    if flags is not None:                                      # salon4: patch test / at her place / trial
        from . import salonplus as SP4
        SP4.set_opts(conn, biz, service_id, **flags)
    log(conn, biz["id"], "booking.service_changed", actor, service_id)
    return {"id": service_id}


# ---------------------------------------------------------------- salon71: Paquetes y tarjetas de regalo (sold at the counter)
def sell_package(biz: dict, actor: str, *, name: str, phone: str, package: str, sessions, price_minor: int, method: str,
                 user_id=None) -> dict:
    """N sessions for a client, paid now: the money goes through the register, the sessions are used at Caja."""
    from . import facial as FA
    from . import pos as POS
    if method not in METHODS:
        raise Invalid("efectivo, tarjeta o transferencia · cash, card or transfer", "method")
    if not isinstance(price_minor, int) or price_minor <= 0:
        raise Invalid("Precio del paquete · Package price", "price")
    try:
        sessions = int(sessions)
    except (TypeError, ValueError):
        raise Invalid("Sesiones: de 1 a 50 · Sessions: 1 to 50", "sessions") from None
    with db.tx() as conn:
        cid = client_for(conn, biz, actor, name, phone)
        pk = FA.sell_package(conn, biz, cid, name=package, sessions=sessions, price_minor=price_minor)
    try:
        sale = POS.sell(biz, actor, lines=[{"description": f"Paquete · {pk['name']} ({sessions})"[:200], "qty": 1, "unit_minor": price_minor}],
                        method=method, contact_id=cid, user_id=user_id)
    except Exception:
        with db.tx() as conn:
            conn.execute(db.facial_packages.delete().where(db.facial_packages.c.id == pk["id"]))
        raise
    return {"package": pk, "sale": sale}


def sell_gift(biz: dict, actor: str, *, amount_minor: int, recipient: str, buyer: str, phone: str, method: str,
              months: int | None = 12, user_id=None) -> dict:
    """A gift card paid now at the counter: the money goes through the register; the card is used later at Caja."""
    from . import giftcards as GC
    from . import pos as POS
    if method not in METHODS:
        raise Invalid("efectivo, tarjeta o transferencia · cash, card or transfer", "method")
    cid = None
    if (buyer or "").strip():
        with db.tx() as conn:
            cid = client_for(conn, biz, actor, buyer, phone)
    try:
        card = GC.create(biz, actor, amount_minor=amount_minor, recipient_name=recipient, buyer_contact_id=cid, paid_now=True,
                         expires_months=months)
    except Invalid as e:
        raise Invalid(GIFT_WHY.get(str(e), str(e)), "amount") from None
    try:
        sale = POS.sell(biz, actor, lines=[{"description": f"Tarjeta de regalo {GC.pretty(card['code'])}"[:200], "qty": 1,
                                            "unit_minor": amount_minor}], method=method, contact_id=cid, user_id=user_id)
    except Exception:
        with db.tx() as conn:
            GC.void(conn, biz, actor, card["id"])
        raise
    return {"card": card, "sale": sale}


# ---------------------------------------------------------------- salon71: Reportes
def report(conn: Connection, biz: dict, start: date, end: date) -> dict:
    """The period at a glance: money (register), by category, by person, top services, products sold, clients, no-shows."""
    from . import pos as POS
    PS_ = db.pos_sales
    days, total, n = {}, 0, 0
    for r in conn.execute(select(PS_.c.day, PS_.c.total_minor).where(PS_.c.business_id == biz["id"], PS_.c.status == "paid",
                                                                     PS_.c.day >= start, PS_.c.day <= end)):
        days[r.day] = days.get(r.day, 0) + r.total_minor
        total += r.total_minor
        n += 1
    cats, svcs, prods, tips = {}, {}, {}, 0
    for c in checkouts(conn, biz["id"], start, end):
        for ln in c["lines"]:
            amt = int(ln.get("value_minor") or ln.get("unit_minor") or 0) * int(ln.get("qty") or 1)
            if ln["kind"] == "product":
                p = prods.setdefault(ln.get("name") or "—", {"n": 0, "minor": 0})
                p["n"] += int(ln.get("qty") or 1)
                p["minor"] += amt
                cats["Productos"] = cats.get("Productos", 0) + amt
            else:
                nm = ln.get("name") or "—"
                cat = nm.split(" · ")[0] if " · " in nm else "Otros"
                cats[cat] = cats.get(cat, 0) + amt
                s_ = svcs.setdefault(nm, {"n": 0, "minor": 0})
                s_["n"] += int(ln.get("qty") or 1)
                s_["minor"] += amt
        tips += sum(t["minor"] for t in c["tips"])
    st, en = _span(biz, start, (end - start).days + 1)
    ap = [dict(r) for r in conn.execute(select(AP.c.status, AP.c.contact_id).where(AP.c.business_id == biz["id"], AP.c.starts_at >= st,
                                                                                   AP.c.starts_at < en, AP.c.status != "cancelled")).mappings()]
    done = [a for a in ap if a["status"] == "done"]
    ns = sum(1 for a in ap if a["status"] == "no_show")
    who = {a["contact_id"] for a in done if a["contact_id"]}
    new = 0
    for cid in who:
        first = conn.execute(select(func.min(AP.c.starts_at)).where(AP.c.business_id == biz["id"], AP.c.contact_id == cid,
                                                                    AP.c.status == "done")).scalar()
        new += 1 if first and first >= st else 0
    from . import salonpay as SP
    onl = SP.online(conn, biz, start, end)                 # salonpay01: deposits paid online never went through the register
    on = onl["minor"]
    for r in onl["rows"]:
        dd = r["paid_at"].astimezone(tz(biz)).date()
        days[dd] = days.get(dd, 0) + r["amount_minor"]
    span = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    top = max(days.values(), default=0)
    return {"total_minor": total + on, "online_minor": on, "sales": n, "avg_minor": total // n if n else 0, "tips_minor": tips,
            "by_day": [{"d": d, "minor": days.get(d, 0), "pct": round(100 * days.get(d, 0) / top) if top else 0} for d in span],
            "by_cat": sorted(cats.items(), key=lambda x: -x[1]),
            "people": sorted([p for p in earnings(conn, biz, start, end) if p["services_minor"] or p["products_minor"] or p["tips_minor"]],
                             key=lambda p: -(p["services_minor"] + p["products_minor"])),
            "top_services": sorted(svcs.items(), key=lambda x: -x[1]["n"])[:10],
            "products": sorted(prods.items(), key=lambda x: -x[1]["n"])[:10],
            "visits": len(done), "no_shows": ns, "no_show_pct": round(100 * ns / (len(done) + ns)) if (len(done) + ns) else 0,
            "clients": len(who), "new_clients": new, "returning": len(who) - new}


# ---------------------------------------------------------------- salon71: Ajustes — each stylist's own sign-in; hours
USERNAME_OK = set("abcdefghijklmnopqrstuvwxyz0123456789._-")


def login_host(biz: dict) -> str:
    return (biz.get("studio_host") or f"{biz['slug'] or 'salon'}.salon").lower()


def logins(conn: Connection, business_id: UUID) -> dict:
    """staff_id → the username she signs in with (the part before @)."""
    U = db.users
    rows = conn.execute(select(ST.c.id, U.c.email).join(U, U.c.id == ST.c.user_id).where(ST.c.business_id == business_id))
    return {r.id: r.email.split("@")[0] for r in rows}


def set_login(conn: Connection, biz: dict, actor: str, staff_id: UUID, username: str, password: str) -> str:
    """A stylist's sign-in: a username the owner picks + a password (10+). She sees the salon's day, agenda, clients and caja —
    not pay, reports or settings. Changing it again changes her password (and signs her other browsers out)."""
    from . import users as US
    U, MB = db.users, db.memberships
    m = conn.execute(select(ST).where(ST.c.business_id == biz["id"], ST.c.id == staff_id)).mappings().first()
    if not m:
        raise NotFound("staff")
    if len(password or "") < 10:
        raise Invalid("La contraseña necesita 10 caracteres o más · The password needs 10+ characters", "password")
    if m["user_id"]:
        US.set_password(conn, m["user_id"], password)
        log(conn, biz["id"], "salon.login_changed", actor, staff_id)
        return conn.execute(select(U.c.email).where(U.c.id == m["user_id"])).scalar().split("@")[0]
    un = (username or "").strip().lower()
    if not 3 <= len(un) <= 40 or set(un) - USERNAME_OK:
        raise Invalid("Usuario: 3–40 letras, números, punto o guion · Username: 3–40 letters, numbers, dot or dash", "username")
    email = f"{un}@{login_host(biz)}"
    if conn.execute(select(U.c.id).where(func.lower(U.c.email) == email)).first():
        raise Invalid("Ese usuario ya existe · That username is taken", "username")
    uid = conn.execute(insert(U).values(email=email, name=m["name"], password_hash=US._ph.hash(password)).returning(U.c.id)).scalar()
    conn.execute(insert(MB).values(business_id=biz["id"], user_id=uid, role="staff"))
    conn.execute(update(ST).where(ST.c.id == staff_id).values(user_id=uid))
    log(conn, biz["id"], "salon.login_made", actor, staff_id)
    return un


def remove_login(conn: Connection, biz: dict, actor: str, staff_id: UUID) -> None:
    """She can't sign in any more (her account leaves this salon); her work stays."""
    MB = db.memberships
    uid = conn.execute(select(ST.c.user_id).where(ST.c.business_id == biz["id"], ST.c.id == staff_id)).scalar()
    if not uid:
        return
    if conn.execute(select(MB.c.role).where(MB.c.business_id == biz["id"], MB.c.user_id == uid)).scalar() == "owner":
        raise Invalid("La dueña no se quita aquí · The owner can't be removed here", "staff")
    conn.execute(MB.delete().where(MB.c.business_id == biz["id"], MB.c.user_id == uid))
    conn.execute(update(ST).where(ST.c.id == staff_id).values(user_id=None))
    conn.execute(update(db.users).where(db.users.c.id == uid).values(password_hash=db.users.c.password_hash + "!"))   # old sessions end
    log(conn, biz["id"], "salon.login_removed", actor, staff_id)
