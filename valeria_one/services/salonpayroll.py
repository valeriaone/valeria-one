"""payroll01 (v0.82.0): a salon's payroll and the checks around its money — on where features.salon_payroll is true.

Tad (2026-12-21) «make sure there's accountability on payroll and profits are recorded correctly … employees going behind
my back». Eight pieces, all built on what the salon already has:

1. Nómina — each person's week (Monday–Sunday): days worked (from her clock-ins) × her daily pay + her commission on the
   SERVICES she rang up at the register (products never count) + her tips − advances. The owner approves it (frozen:
   later changes to sales never move an approved sheet), then marks it paid; the wage goes into Books.
2. Turnos — she clocks in and out from her own phone (staff.clock, as it is). No clock-in = no day on the sheet; the
   owner can change the days, only with a reason (kept). Forgotten clock-outs are flagged.
3. Agenda vs register — a visit marked done, or «llegó» and over an hour past its end, with no checkout is flagged;
   visits marked «no vino» / cancelled that day are listed with who marked them.
4. The card terminal — the owner writes the day's total from her terminal (Clip); it is set against the register's
   «Tarjeta» for that day; any gap is shown.
5. The receipt — every paid visit queues a receipt to the client (the business's own channel; the job sends it). One that
   couldn't go is counted, so «no receipt» is visible.
6. Turn order for walk-ins — who's next: the clocked-in person with the fewest walk-ins today (then the longest wait).
7. Ganancias — sales (register + online deposits) − every Books expense (wages, advances, rent, supplies…).
8. The nightly message — the day in one note on the owner's chat (sales per person, cash difference, card gap, visits not
   charged, no-shows, receipts not sent, forgotten clock-outs).

Commission here is on services only (Tad 2026-12-21).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import func, insert, select, update
from sqlalchemy.engine import Connection

from .. import db, money
from . import Invalid, NotFound, log
from . import salon as SA

PR, AD, CC, RC, RT = db.salon_payroll, db.salon_advances, db.salon_card_checks, db.salon_receipts, db.salon_ratings
PAY, ST, BE = db.salon_staff_pay, db.staff_members, db.book_entries
FORGOT_HOURS = 12
UNCHARGED_AFTER = timedelta(minutes=60)          # «llegó» and this long past the end with no checkout = flagged
SUMMARY_HOUR = 20                                 # the nightly message, local time (features.payroll_summary_hour)
PAID_HOW = ("cash", "card", "other")


def on(biz: dict) -> bool:
    return SA.enabled(biz) and (biz.get("features") or {}).get("salon_payroll") is True


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _local_day(biz: dict, t: datetime) -> date:
    return t.astimezone(SA.tz(biz)).date()


# ---------------------------------------------------------------- 1. pay terms + the week's sheet
def daily_of(conn: Connection, business_id: UUID) -> dict:
    return {r.staff_id: r.daily_minor for r in conn.execute(select(PAY.c.staff_id, PAY.c.daily_minor).where(PAY.c.business_id == business_id))}


def set_daily(conn: Connection, biz: dict, actor: str, staff_id: UUID, daily_minor: int | None) -> None:
    if daily_minor is not None and (not isinstance(daily_minor, int) or daily_minor < 0):
        raise Invalid("Sueldo por día · Daily pay", "daily")
    if not conn.execute(select(ST.c.id).where(ST.c.business_id == biz["id"], ST.c.id == staff_id)).first():
        raise NotFound("staff")
    if not conn.execute(update(PAY).where(PAY.c.staff_id == staff_id).values(daily_minor=daily_minor)).rowcount:
        conn.execute(insert(PAY).values(staff_id=staff_id, business_id=biz["id"], daily_minor=daily_minor))
    log(conn, biz["id"], "salon.daily_pay_set", actor, staff_id, {"daily_minor": daily_minor})


def clocked(conn: Connection, biz: dict, start: date, end: date) -> dict:
    """staff_id → {"days": set of local days with a clock-in, "forgot": open entries older than FORGOT_HOURS}."""
    from . import staff as SF
    now = datetime.now(timezone.utc)
    out: dict = {}
    for e in SF.entries(conn, biz, start, end):
        if e["voided"]:
            continue
        p = out.setdefault(e["staff_id"], {"days": set(), "forgot": 0})
        p["days"].add(_local_day(biz, e["in_at"]))
        if e["out_at"] is None and (now - e["in_at"]).total_seconds() > FORGOT_HOURS * 3600:
            p["forgot"] += 1
    return out


def _open_advances(conn: Connection, business_id: UUID, until: date) -> dict:
    """Advances not voided and not yet taken off a pay sheet, given on or before `until`: staff_id → [rows]."""
    out: dict = {}
    for r in conn.execute(select(AD).where(AD.c.business_id == business_id, AD.c.voided_at.is_(None), AD.c.payroll_id.is_(None),
                                           AD.c.day <= until).order_by(AD.c.day)).mappings():
        out.setdefault(r["staff_id"], []).append(dict(r))
    return out


def _live(person: dict, days: int, daily: int, earned: dict, advances: int) -> dict:
    services = int(earned.get("services_minor") or 0)
    bp = int(person.get("service_bp") or 0)
    commission = money.part(services, bp)
    tips = int(earned.get("tips_minor") or 0)
    gross = days * daily + commission + tips
    return {"days": days, "daily_minor": daily, "services_minor": services, "service_bp": bp, "commission_minor": commission,
            "tips_minor": tips, "advances_minor": advances, "gross_minor": gross, "net_minor": gross - advances}


def sheet(conn: Connection, biz: dict, week_start: date) -> list[dict]:
    """Every person's week: the live figures, or the frozen ones once approved (with paid / not paid)."""
    ws = monday(week_start)
    we = ws + timedelta(days=6)
    team = {r["id"]: r for r in SA.team(conn, biz["id"])}
    frozen = {r["staff_id"]: dict(r) for r in conn.execute(select(PR).where(PR.c.business_id == biz["id"], PR.c.week_start == ws)).mappings()}
    for sid in frozen.keys() - team.keys():                    # she left the team after this week was approved: still listed
        m = conn.execute(select(ST).where(ST.c.id == sid)).mappings().first()
        if m:
            team[sid] = {**dict(m), "service_bp": frozen[sid]["service_bp"]}
    earned = {UUID(str(p["id"])): p for p in SA.earnings(conn, biz, ws, we)}
    clk = clocked(conn, biz, ws, we)
    daily = daily_of(conn, biz["id"])
    adv = _open_advances(conn, biz["id"], we)
    out = []
    for sid, p in sorted(team.items(), key=lambda x: x[1]["name"]):
        c = clk.get(sid, {"days": set(), "forgot": 0})
        row = {"staff_id": sid, "name": p["name"], "days_clocked": len(c["days"]), "forgot": c["forgot"],
               "advances": adv.get(sid, [])}
        f = frozen.get(sid)
        if f:
            row.update({k: f[k] for k in ("days", "daily_minor", "services_minor", "service_bp", "commission_minor", "tips_minor",
                                          "advances_minor", "gross_minor", "net_minor", "days_reason")})
            row.update({"id": f["id"], "status": "paid" if f["paid_at"] else "approved", "paid_at": f["paid_at"], "paid_how": f["paid_how"],
                        "days_clocked": f["days_clocked"], "advances": []})
        else:
            row.update(_live(p, len(c["days"]), int(daily.get(sid) or 0), earned.get(sid, {}),
                             sum(a["amount_minor"] for a in adv.get(sid, []))))
            row.update({"id": None, "status": "draft", "days_reason": ""})
        out.append(row)
    return out


def approve(conn: Connection, biz: dict, actor: str, staff_id: UUID, week_start: date, days: int | None = None, reason: str = "") -> dict:
    """Freeze her week. Days paid = days she clocked in, unless the owner writes another number — then a reason is required.
    Open advances (given up to the week's Sunday) come off and are tied to this sheet."""
    ws = monday(week_start)
    if ws > monday(SA.today(biz)):
        raise Invalid("Esa semana aún no llega · That week hasn't come yet", "week")
    conn.execute(select(func.pg_advisory_xact_lock(func.hashtext("payroll:" + str(staff_id)))))
    if conn.execute(select(PR.c.id).where(PR.c.staff_id == staff_id, PR.c.week_start == ws)).first():
        raise Invalid("Esa semana ya está aprobada · That week is already approved", "week")
    row = next((r for r in sheet(conn, biz, ws) if r["staff_id"] == staff_id), None)
    if not row:
        raise NotFound("staff")
    reason = " ".join((reason or "").split())[:300]
    if days is not None and days != row["days_clocked"]:
        if not 0 <= days <= 7:
            raise Invalid("Días: de 0 a 7 · Days: 0 to 7", "days")
        if len(reason) < 3:
            raise Invalid("Si cambia los días, escriba el motivo · If you change the days, write the reason", "reason")
        row.update(_live({"service_bp": row["service_bp"]}, days, row["daily_minor"],
                         {"services_minor": row["services_minor"], "tips_minor": row["tips_minor"]}, row["advances_minor"]))
    else:
        reason = ""
    pid = conn.execute(insert(PR).values(
        business_id=biz["id"], staff_id=staff_id, week_start=ws, days=row["days"], days_clocked=row["days_clocked"], days_reason=reason,
        daily_minor=row["daily_minor"], services_minor=row["services_minor"], service_bp=row["service_bp"],
        commission_minor=row["commission_minor"], tips_minor=row["tips_minor"], advances_minor=row["advances_minor"],
        gross_minor=row["gross_minor"], net_minor=row["net_minor"], approved_by=actor[:100]).returning(PR.c.id)).scalar()
    ids = [a["id"] for a in row["advances"]]
    if ids:
        conn.execute(update(AD).where(AD.c.id.in_(ids)).values(payroll_id=pid))
    log(conn, biz["id"], "salon.payroll_approved", actor, pid, {"staff_id": str(staff_id), "week": ws.isoformat(), "net_minor": row["net_minor"],
                                                                "days": row["days"], "days_clocked": row["days_clocked"], "reason": reason})
    return {**row, "id": pid}


def reopen(conn: Connection, biz: dict, actor: str, payroll_id: UUID) -> None:
    """Undo an approval that isn't paid yet (its advances go back to open)."""
    r = conn.execute(select(PR).where(PR.c.business_id == biz["id"], PR.c.id == payroll_id).with_for_update()).mappings().first()
    if not r:
        raise NotFound("payroll")
    if r["paid_at"]:
        raise Invalid("Ya está pagada: no se puede reabrir · Already paid: it can't be reopened", "payroll")
    conn.execute(update(AD).where(AD.c.payroll_id == payroll_id).values(payroll_id=None))
    conn.execute(PR.delete().where(PR.c.id == payroll_id))
    log(conn, biz["id"], "salon.payroll_reopened", actor, payroll_id, {"staff_id": str(r["staff_id"]), "week": r["week_start"].isoformat()})


def mark_paid(conn: Connection, biz: dict, actor: str, payroll_id: UUID, how: str, from_drawer: bool = False) -> dict:
    """She was paid: the wage (what she was handed) goes into Books as money out (category staff), once."""
    from . import books as BK
    if how not in PAID_HOW:
        raise Invalid("efectivo, tarjeta o transferencia · cash, card or transfer", "how")
    r = conn.execute(select(PR).where(PR.c.business_id == biz["id"], PR.c.id == payroll_id).with_for_update()).mappings().first()
    if not r:
        raise NotFound("payroll")
    if r["paid_at"]:
        raise Invalid("Ya está pagada · Already paid", "payroll")
    name = conn.execute(select(ST.c.name).where(ST.c.id == r["staff_id"])).scalar() or ""
    eid = None
    if r["net_minor"] > 0:
        e = BK.add(conn, biz, actor, direction="out", on_date=SA.today(biz), amount_minor=r["net_minor"], category="staff",
                   description=f"Nómina · {name} · semana {r['week_start'].strftime('%d/%m')}"[:300])
        eid = e["id"]
        if from_drawer and how == "cash":
            conn.execute(update(BE).where(BE.c.id == eid).values(from_drawer=True))
    conn.execute(update(PR).where(PR.c.id == payroll_id).values(paid_at=func.now(), paid_by=actor[:100], paid_how=how, book_entry_id=eid))
    log(conn, biz["id"], "salon.payroll_paid", actor, payroll_id, {"staff_id": str(r["staff_id"]), "net_minor": r["net_minor"], "how": how})
    return dict(conn.execute(select(PR).where(PR.c.id == payroll_id)).mappings().one())


def history(conn: Connection, biz: dict, weeks: int = 8) -> list[dict]:
    since = monday(SA.today(biz)) - timedelta(weeks=weeks)
    q = (select(PR, ST.c.name).join(ST, ST.c.id == PR.c.staff_id)
         .where(PR.c.business_id == biz["id"], PR.c.week_start >= since).order_by(PR.c.week_start.desc(), ST.c.name))
    return [dict(r) for r in conn.execute(q).mappings()]


# ---------------------------------------------------------------- advances
def add_advance(conn: Connection, biz: dict, actor: str, staff_id: UUID, amount_minor: int, note: str = "",
                from_drawer: bool = False) -> dict:
    from . import books as BK
    if not isinstance(amount_minor, int) or amount_minor <= 0:
        raise Invalid("Monto mayor a 0 · Amount above 0", "amount")
    name = conn.execute(select(ST.c.name).where(ST.c.business_id == biz["id"], ST.c.id == staff_id)).scalar()
    if not name:
        raise NotFound("staff")
    note = " ".join((note or "").split())[:240]
    e = BK.add(conn, biz, actor, direction="out", on_date=SA.today(biz), amount_minor=amount_minor, category="staff",
               description=(f"Adelanto · {name}" + (f" · {note}" if note else ""))[:300])
    if from_drawer:
        conn.execute(update(BE).where(BE.c.id == e["id"]).values(from_drawer=True))
    row = dict(conn.execute(insert(AD).values(business_id=biz["id"], staff_id=staff_id, day=SA.today(biz), amount_minor=amount_minor,
                                              note=note, book_entry_id=e["id"], created_by=actor[:100]).returning(AD)).mappings().one())
    log(conn, biz["id"], "salon.advance_given", actor, row["id"], {"staff_id": str(staff_id), "amount_minor": amount_minor})
    return row


def void_advance(conn: Connection, biz: dict, actor: str, advance_id: UUID, reason: str) -> None:
    from . import books as BK
    a = conn.execute(select(AD).where(AD.c.business_id == biz["id"], AD.c.id == advance_id).with_for_update()).mappings().first()
    if not a:
        raise NotFound("advance")
    if a["voided_at"]:
        return
    if a["payroll_id"]:
        raise Invalid("Ya se descontó en una nómina: reábrala primero · Already taken off a pay sheet: reopen it first", "advance")
    reason = " ".join((reason or "").split())[:300]
    if len(reason) < 3:
        raise Invalid("Escriba el motivo · Write the reason", "reason")
    conn.execute(update(AD).where(AD.c.id == advance_id).values(voided_at=func.now(), void_reason=reason))
    if a["book_entry_id"]:
        BK.void(conn, biz, actor, a["book_entry_id"], reason)
    log(conn, biz["id"], "salon.advance_voided", actor, advance_id, {"reason": reason})


def shifts(conn: Connection, biz: dict, start: date, end: date) -> dict:
    """The salon's Turnos list: entries start..end + any shift still open from before (forgot to clock out on Sunday stays
    listed until the owner fixes it); minutes and days per person; open ones older than FORGOT_HOURS flagged."""
    from . import staff as SF
    CE = db.clock_entries
    es = SF.entries(conn, biz, start, end)
    a = datetime.combine(start, datetime.min.time(), SA.tz(biz))
    es += [dict(r) for r in conn.execute(select(CE, ST.c.name.label("staff_name")).join(ST, ST.c.id == CE.c.staff_id).where(
        CE.c.business_id == biz["id"], CE.c.out_at.is_(None), CE.c.voided.is_(False), CE.c.in_at < a)).mappings()]
    now = datetime.now(timezone.utc)
    per: dict = {}
    for e in es:
        e["minutes"] = SF.minutes(e)
        e["forgot"] = e["out_at"] is None and not e["voided"] and (now - e["in_at"]).total_seconds() > FORGOT_HOURS * 3600
        if not e["voided"]:
            p = per.setdefault(e["staff_id"], {"name": e["staff_name"], "minutes": 0, "days": set()})
            p["minutes"] += e["minutes"]
            p["days"].add(_local_day(biz, e["in_at"]))
    return {"entries": es, "people": [{"staff_id": k, "name": v["name"], "minutes": v["minutes"], "days": len(v["days"])} for k, v in per.items()]}


# ---------------------------------------------------------------- 3. agenda vs register
def uncharged(conn: Connection, biz: dict, d: date, now: datetime | None = None) -> list[dict]:
    """Visits of the day that happened but were never charged: marked done, or «llegó» and an hour past their end."""
    now = now or datetime.now(timezone.utc)
    st, en = SA._span(biz, d)
    out = []
    for v in SA.visits(conn, biz, st, en):
        if v["checkout_id"]:
            continue
        if v["state"] == "done" or (v["state"] == "here" and v["ends_at"] + UNCHARGED_AFTER <= now):
            out.append({"id": v["id"], "at": v["starts_at"], "client": v["client"] or v["title"], "title": v["title"],
                        "stylist": v["stylist"] or "", "why": "done" if v["state"] == "done" else "here"})
    return out


def marked_off(conn: Connection, biz: dict, d: date) -> list[dict]:
    """Visits of the day marked «no vino» or cancelled, with who marked them (from the audit trail)."""
    st, en = SA._span(biz, d)
    AP, EV = db.appointments, db.events
    aps = {r["id"]: dict(r) for r in conn.execute(select(AP.c.id, AP.c.title, AP.c.starts_at, AP.c.status, db.contacts.c.name.label("client"))
                                                  .select_from(AP.outerjoin(db.contacts, db.contacts.c.id == AP.c.contact_id))
                                                  .where(AP.c.business_id == biz["id"], AP.c.starts_at >= st, AP.c.starts_at < en,
                                                         AP.c.status.in_(("no_show", "cancelled")))).mappings()}
    if not aps:
        return []
    who = {}
    for r in conn.execute(select(EV.c.subject_id, EV.c.actor).where(EV.c.business_id == biz["id"], EV.c.subject_id.in_(list(aps)),
                                                                   EV.c.type.in_(("appointment.no_show", "appointment.cancelled")))
                          .order_by(EV.c.created_at)):
        who[r.subject_id] = r.actor
    names = _actor_names(conn, biz, set(who.values()))
    return [{**a, "by": names.get(who.get(i, ""), "")} for i, a in sorted(aps.items(), key=lambda x: x[1]["starts_at"])]


def _actor_names(conn: Connection, biz: dict, actors: set) -> dict:
    """«user:<id>» → the person's name (her team name, else her account name); anything else → «Valeria / cliente»."""
    out = {}
    for a in actors:
        if a.startswith("user:"):
            try:
                uid = UUID(a[5:])
            except ValueError:
                continue
            n = conn.execute(select(ST.c.name).where(ST.c.business_id == biz["id"], ST.c.user_id == uid)).scalar() or \
                conn.execute(select(db.users.c.name).where(db.users.c.id == uid)).scalar()
            out[a] = n or ""
        else:
            out[a] = "Valeria"
    return out


# ---------------------------------------------------------------- 3b. red flags: long stretches with no sale while clocked in
GAP_MINUTES = 60                                                  # features.payroll_gap_minutes changes it


def gap_minutes(biz: dict) -> int:
    v = (biz.get("features") or {}).get("payroll_gap_minutes")
    return v if isinstance(v, int) and 15 <= v <= 480 else GAP_MINUTES


def gap_flags(conn: Connection, biz: dict, d: date, now: datetime | None = None) -> list[dict]:
    """Tad 2026-12-21: «if she rings and the time from the last ring doesn't match, red flag». For each person, the stretches
    of her clocked-in time with no sale rung for her services (clock-in → first sale, sale → sale, last sale → clock-out or
    now) longer than gap_minutes — with how many sales the rest of the team rang in that same stretch."""
    from . import staff as SF
    now = now or datetime.now(timezone.utc)
    limit = timedelta(minutes=gap_minutes(biz))
    rings: dict = {}                                              # staff_id (str) → sorted ring times (her service lines, paid)
    for c in SA.checkouts(conn, biz["id"], d):
        for sid in {ln.get("staff_id") for ln in c["lines"] if ln.get("kind") != "product" and ln.get("staff_id")}:
            rings.setdefault(sid, []).append(c["created_at"])
    for v in rings.values():
        v.sort()
    out = []
    from . import salonmostrador as MO                         # counterday01: a «pausa» (lunch) is not time without sales
    day_a = datetime.combine(d, datetime.min.time(), SA.tz(biz))
    brk = MO.breaks_between(conn, biz["id"], day_a, day_a + timedelta(days=1), now=now)
    for e in SF.entries(conn, biz, d, d):
        if e["voided"]:
            continue
        sid = str(e["staff_id"])
        a, b = e["in_at"], e["out_at"] or min(now, datetime.combine(d + timedelta(days=1), datetime.min.time(), SA.tz(biz)))
        if b <= a:
            continue
        segs = [(a, b)]
        for bs, be in sorted(brk.get(sid, [])):
            nxt = []
            for x, y in segs:
                if be <= x or bs >= y:
                    nxt.append((x, y))
                    continue
                if bs > x:
                    nxt.append((x, bs))
                if be < y:
                    nxt.append((be, y))
            segs = nxt
        for sa_, sb_ in segs:
            marks = [sa_] + [t for t in rings.get(sid, []) if sa_ <= t <= sb_] + [sb_]
            for x, y in zip(marks, marks[1:]):
                if y - x > limit:
                    others = sum(1 for o, ts in rings.items() if o != sid for t in ts if x <= t <= y)
                    out.append({"staff_id": e["staff_id"], "name": e["staff_name"], "start": x, "end": y,
                                "minutes": int((y - x).total_seconds() // 60), "others": others, "open": e["out_at"] is None and y == b})
    return sorted(out, key=lambda g: (g["start"], g["name"]))


def productivity(conn: Connection, biz: dict, d: date, now: datetime | None = None) -> list[dict]:
    """Per person, the day: hours clocked in, services rung up, sales, and how much of her shift those services fill
    (each service's own minutes from the menu; 30 when unknown) — «busy %». Flagged when hers is under half of the
    best on the team that day (two or more people working, each 2 h or more)."""
    from . import staff as SF
    now = now or datetime.now(timezone.utc)
    end_of_day = datetime.combine(d + timedelta(days=1), datetime.min.time(), SA.tz(biz))
    mins = {r.name: r.minutes for r in conn.execute(select(db.booking_services.c.name, db.booking_services.c.minutes)
                                                     .where(db.booking_services.c.business_id == biz["id"]))}
    per: dict = {}
    from . import salonmostrador as MO                         # counterday01: breaks come off the time on shift
    day_a = datetime.combine(d, datetime.min.time(), SA.tz(biz))
    brk = MO.breaks_between(conn, biz["id"], day_a, end_of_day, now=now)
    for e in SF.entries(conn, biz, d, d):
        if e["voided"]:
            continue
        b = e["out_at"] or min(now, end_of_day)
        p = per.setdefault(str(e["staff_id"]), {"staff_id": e["staff_id"], "name": e["staff_name"], "clocked": 0, "n": 0, "service_min": 0, "sales_minor": 0})
        off = sum(max(0, (min(be, b) - max(bs, e["in_at"])).total_seconds()) for bs, be in brk.get(str(e["staff_id"]), []))
        p["clocked"] += max(0, int(((b - e["in_at"]).total_seconds() - off) // 60))
    for c in SA.checkouts(conn, biz["id"], d):
        for ln in c["lines"]:
            p = per.get(ln.get("staff_id") or "")
            if not p or ln.get("kind") == "product":
                continue
            q = int(ln.get("qty") or 1)
            p["n"] += q
            p["service_min"] += q * int(mins.get(ln.get("name") or "", 30) or 30)
            p["sales_minor"] += int(ln.get("value_minor") or ln.get("unit_minor") or 0) * q
    rows = list(per.values())
    for p in rows:
        p["busy"] = round(100 * p["service_min"] / p["clocked"]) if p["clocked"] else 0
        p["per_hour"] = round(p["n"] * 60 / p["clocked"], 1) if p["clocked"] else 0
    working = [p for p in rows if p["clocked"] >= 120]
    best = max((p["busy"] for p in working), default=0)
    for p in rows:
        p["flag"] = len(working) >= 2 and p in working and best > 0 and p["busy"] * 2 < best
    return sorted(rows, key=lambda p: p["name"])


# ---------------------------------------------------------------- 4. the card terminal vs the register
def register_card(conn: Connection, biz: dict, d: date) -> int:
    from . import pos as POS
    c = POS.day_summary(conn, biz, d)["by"]["card"]
    return c["sales_minor"] - c["refunds_minor"]


def set_card(conn: Connection, biz: dict, actor: str, d: date, terminal_minor: int, note: str = "") -> dict:
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    if not isinstance(terminal_minor, int) or terminal_minor < 0:
        raise Invalid("Total de la terminal · Terminal total", "terminal")
    if d > SA.today(biz):
        raise Invalid("Ese día aún no llega · That day hasn't come yet", "day")
    reg = register_card(conn, biz, d)
    vals = {"terminal_minor": terminal_minor, "register_minor": reg, "note": " ".join((note or "").split())[:300], "by": actor[:100],
            "updated_at": func.now()}
    conn.execute(pg_insert(CC).values(business_id=biz["id"], day=d, **vals).on_conflict_do_update(index_elements=[CC.c.business_id, CC.c.day], set_=vals))
    log(conn, biz["id"], "salon.card_checked", actor, None, {"day": d.isoformat(), "terminal_minor": terminal_minor, "register_minor": reg})
    return card_check(conn, biz, d)


def card_check(conn: Connection, biz: dict, d: date) -> dict:
    """The day: the register's card total now, the terminal's (if written) and the gap (terminal − register)."""
    reg = register_card(conn, biz, d)
    r = conn.execute(select(CC).where(CC.c.business_id == biz["id"], CC.c.day == d)).mappings().first()
    if not r:
        return {"register_minor": reg, "terminal_minor": None, "gap_minor": None, "note": ""}
    return {"register_minor": reg, "terminal_minor": r["terminal_minor"], "gap_minor": r["terminal_minor"] - reg, "note": r["note"]}


# ---------------------------------------------------------------- 5. the receipt to the client
def queue_receipt(conn: Connection, biz: dict, checkout: dict) -> None:
    if not on(biz) or not checkout or not checkout.get("sale_id"):
        return
    from sqlalchemy.dialects.postgresql import insert as pg_insert
    st = "pending" if checkout.get("contact_id") else "none"
    conn.execute(pg_insert(RC).values(checkout_id=checkout["id"], business_id=biz["id"], contact_id=checkout.get("contact_id"), status=st,
                                      why="" if st == "pending" else "no_client").on_conflict_do_nothing())
    if checkout.get("contact_id"):                             # the receipt carries «¿Cómo nos fue?» — one rating per paid visit
        import secrets
        staff = sorted({ln.get("staff_id") for ln in checkout.get("lines") or [] if ln.get("kind") != "product" and ln.get("staff_id")})
        conn.execute(pg_insert(RT).values(checkout_id=checkout["id"], business_id=biz["id"], contact_id=checkout["contact_id"],
                                          token=secrets.token_urlsafe(18), staff_ids=staff).on_conflict_do_nothing())


def receipt_link(biz: dict, sale: dict) -> str:
    from . import pos as POS
    host = (biz.get("studio_host") or "").strip().lower()
    return f"https://{host}/receipt/{sale['token']}" if host else POS.url(sale)


def _base(biz: dict) -> str:
    from .. import config
    host = (biz.get("studio_host") or "").strip().lower()
    return f"https://{host}" if host else config.PUBLIC_URL()


def rating_link(biz: dict, token: str) -> str:
    return f"{_base(biz)}/calificar/{token}"


def receipt_text(conn: Connection, biz: dict, co: dict, sale: dict, lang: str) -> str:
    names = {str(r["id"]): r["name"].split(" ")[0] for r in SA.team(conn, biz["id"])}
    es = not lang.startswith("en")
    fm = lambda m: money.fmt(int(m), biz["currency"], locale="es_MX" if es else "en_US")   # noqa: E731
    lines = []
    for ln in co["lines"]:
        amt = int(ln.get("unit_minor") or 0) * int(ln.get("qty") or 1)
        who = names.get(ln.get("staff_id") or "")
        lines.append(f"• {ln.get('name') or ''}{' · ' + who if who else ''}  {fm(amt) if amt else ''}".rstrip())
    method = {"cash": ("efectivo", "cash"), "card": ("tarjeta", "card"), "other": ("transferencia", "transfer")}.get(sale["method"], ("", ""))
    head = f"¡Gracias por su visita a {biz['name']}! 🧾" if es else f"Thank you for visiting {biz['name']}! 🧾"
    total = (f"Total: {fm(sale['total_minor'])} ({method[0]})" if es else f"Total: {fm(sale['total_minor'])} ({method[1]})")
    out = [head, *lines, total]
    from . import salonkids as KS
    if KS.on(biz):
        kc = KS.card(conn, biz, co.get("contact_id"))
        if kc:
            out.append(f"Tarjeta Club Kool: {kc['show']} de {kc['need']} sellos." if es else f"Club Kool card: {kc['show']} of {kc['need']} stamps.")
    out.append(("Su recibo: " if es else "Your receipt: ") + receipt_link(biz, sale))
    tok = conn.execute(select(RT.c.token).where(RT.c.checkout_id == co["id"])).scalar()
    if tok:
        out.append(("¿Cómo nos fue? Califíquenos de 1 a 5 ⭐: " if es else "How did we do? Rate us 1 to 5 ⭐: ") + rating_link(biz, tok))
    return "\n".join(out)


def send_receipts(biz: dict, http=None, now: datetime | None = None, limit: int = 20) -> int:
    """Pending receipts of this business (last 2 days) go out on the client's channel; ones that can't go say why."""
    from . import contracts as K
    from . import owner as OW
    now = now or datetime.now(timezone.utc)
    with db.tx() as conn:
        rows = [dict(r) for r in conn.execute(select(RC).where(RC.c.business_id == biz["id"], RC.c.status == "pending",
                                                               RC.c.created_at > now - timedelta(days=2)).order_by(RC.c.created_at).limit(limit)).mappings()]
    sent = 0
    for r in rows:
        with db.tx() as conn:
            if not conn.execute(update(RC).where(RC.c.checkout_id == r["checkout_id"], RC.c.status == "pending").values(status="sending")).rowcount:
                continue
            co = dict(conn.execute(select(db.salon_checkouts).where(db.salon_checkouts.c.id == r["checkout_id"])).mappings().one())
            sale = dict(conn.execute(select(db.pos_sales).where(db.pos_sales.c.id == co["sale_id"])).mappings().one())
            if sale["status"] == "pending":                    # paid by phone, not yet: the receipt waits
                conn.execute(update(RC).where(RC.c.checkout_id == r["checkout_id"]).values(status="pending"))
                continue
            if sale["status"] != "paid":
                conn.execute(update(RC).where(RC.c.checkout_id == r["checkout_id"]).values(status="none", why="void"))
                continue
            text = receipt_text(conn, biz, co, sale, OW.lang_of(biz))
        ch, why = (None, "no_client") if not r["contact_id"] else K._deliver(biz, "valeria", r["contact_id"], text, http=http, now=now)
        with db.tx() as conn:
            conn.execute(update(RC).where(RC.c.checkout_id == r["checkout_id"]).values(
                status="sent" if ch else "none", channel=ch or "", why=(why or "")[:60], sent_at=func.now() if ch else None))
        sent += 1 if ch else 0
    with db.tx() as conn:                                        # a run that died mid-send: back to pending after 10 min
        conn.execute(update(RC).where(RC.c.business_id == biz["id"], RC.c.status == "sending",
                                      RC.c.created_at < now - timedelta(minutes=10)).values(status="pending"))
    return sent


def receipts_day(conn: Connection, biz: dict, d: date) -> dict:
    """Paid visits of the day vs receipts that reached the client."""
    CO = db.salon_checkouts
    rows = conn.execute(select(RC.c.status).join(CO, CO.c.id == RC.c.checkout_id).where(CO.c.business_id == biz["id"], CO.c.day == d)).all()
    return {"total": len(rows), "sent": sum(1 for r in rows if r.status == "sent"), "not_sent": sum(1 for r in rows if r.status == "none"),
            "pending": sum(1 for r in rows if r.status in ("pending", "sending"))}


# ---------------------------------------------------------------- 5a. pay by phone after the visit (her own Mercado Pago link)
def can_phone_pay(conn: Connection, biz: dict) -> bool:
    from . import payments as PM
    return on(biz) and PM.can_link(conn, biz["id"])


def phone_pay(conn: Connection, biz: dict, checkout_id) -> dict | None:
    """The waiting phone payment of a checkout: its sale, the pay link, the client's phone."""
    from . import pos as POS
    co = conn.execute(select(db.salon_checkouts).where(db.salon_checkouts.c.business_id == biz["id"],
                                                       db.salon_checkouts.c.id == checkout_id)).mappings().first()
    if not co or not co["sale_id"]:
        return None
    sale = dict(conn.execute(select(db.pos_sales).where(db.pos_sales.c.id == co["sale_id"])).mappings().one())
    if sale["method"] != "link":
        return None
    phone = conn.execute(select(db.contacts.c.phone).where(db.contacts.c.id == co["contact_id"])).scalar() if co["contact_id"] else ""
    return {"sale": sale, "status": sale["status"], "url": POS.pay_url(conn, sale), "phone": phone or "", "checkout_id": co["id"]}


def unpaid_phone(conn: Connection, biz: dict, d: date | None = None) -> list[dict]:
    """Visits charged «by phone» whose payment hasn't arrived (the day's, or all still waiting)."""
    PS, CO = db.pos_sales, db.salon_checkouts
    q = (select(PS.c.id, PS.c.number, PS.c.total_minor, PS.c.created_at, CO.c.id.label("checkout_id"), db.contacts.c.name.label("client"))
         .select_from(PS.join(CO, CO.c.sale_id == PS.c.id).outerjoin(db.contacts, db.contacts.c.id == CO.c.contact_id))
         .where(PS.c.business_id == biz["id"], PS.c.method == "link", PS.c.status == "pending"))
    if d:
        q = q.where(PS.c.day == d)
    return [dict(r) for r in conn.execute(q.order_by(PS.c.created_at)).mappings()]


def cancel_phone_pay(conn: Connection, biz: dict, actor: str, checkout_id, reason: str) -> None:
    """The owner cancels a phone payment that never came (the client paid another way, or left): the sale is voided
    (kept, with the reason) and the visit can be charged again at Caja."""
    from . import pos as POS
    reason = " ".join((reason or "").split())[:300]
    if len(reason) < 3:
        raise Invalid("Escriba el motivo · Write the reason", "reason")
    p = phone_pay(conn, biz, checkout_id)
    if not p or p["status"] != "pending":
        raise Invalid("Ese cobro ya no está esperando · That payment is no longer waiting", "sale")
    POS.void(conn, biz, actor, p["sale"]["id"], reason)
    conn.execute(db.salon_kidcard.delete().where(db.salon_kidcard.c.checkout_id == checkout_id, db.salon_kidcard.c.delta > 0))   # its stamp too
    conn.execute(db.salon_checkouts.delete().where(db.salon_checkouts.c.id == checkout_id))
    log(conn, biz["id"], "salon.phone_pay_cancelled", actor, p["sale"]["id"], {"reason": reason, "number": p["sale"]["number"]})


# ---------------------------------------------------------------- 5b. «¿Cómo nos fue?» — the client rates the visit 1–5 ⭐
RATE_DAYS = 30                                                    # the link works this long after the visit
LOW = 3                                                           # 1–3 ⭐ = the owner is told at once


def rating_by_token(conn: Connection, token: str) -> tuple[dict, dict]:
    r = conn.execute(select(RT).where(RT.c.token == (token or "")[:40])).mappings().first()
    if not r or r["created_at"] < datetime.now(timezone.utc) - timedelta(days=RATE_DAYS):
        raise NotFound("rating")
    biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == r["business_id"])).mappings().one())
    if not on(biz):
        raise NotFound("rating")
    return dict(r), biz


def rating_view(conn: Connection, r: dict, biz: dict) -> dict:
    """What the client sees: who did her visit, the services, the day."""
    co = conn.execute(select(db.salon_checkouts).where(db.salon_checkouts.c.id == r["checkout_id"])).mappings().one()
    names = {str(x["id"]): x["name"] for x in SA.team(conn, biz["id"])}
    return {"day": co["day"], "services": [ln.get("name") or "" for ln in co["lines"] if ln.get("kind") != "product"],
            "who": [names[s] for s in r["staff_ids"] if s in names]}


def rate(conn: Connection, token: str, stars, comment: str = "") -> dict:
    """Once per visit: 1–5 stars and an optional comment (kept as written)."""
    r, biz = rating_by_token(conn, token)
    try:
        n = int(stars)
    except (TypeError, ValueError):
        raise Invalid("Elija de 1 a 5 estrellas · Pick 1 to 5 stars", "stars") from None
    if not 1 <= n <= 5:
        raise Invalid("Elija de 1 a 5 estrellas · Pick 1 to 5 stars", "stars")
    if not conn.execute(update(RT).where(RT.c.checkout_id == r["checkout_id"], RT.c.stars.is_(None)).values(
            stars=n, comment=(comment or "").strip()[:1000], rated_at=func.now())).rowcount:
        raise Invalid("Esta visita ya se calificó. ¡Gracias! · This visit was already rated. Thank you!", "stars")
    log(conn, biz["id"], "salon.rated", f"contact:{r['contact_id']}", r["checkout_id"], {"stars": n})
    return {**r, "stars": n}


def google_link(conn: Connection, token: str) -> str | None:
    r, biz = rating_by_token(conn, token)
    url = (biz.get("review_url") or "").strip()
    if url.startswith("https://"):
        conn.execute(update(RT).where(RT.c.checkout_id == r["checkout_id"], RT.c.google_at.is_(None)).values(google_at=func.now()))
        return url
    return None


def ratings(conn: Connection, biz: dict, start: date, end: date) -> dict:
    """Ratings of visits rated in the period: per stylist (average, how many), all comments, Google taps."""
    a = datetime.combine(start, datetime.min.time(), SA.tz(biz))
    b = datetime.combine(end + timedelta(days=1), datetime.min.time(), SA.tz(biz))
    rows = [dict(r) for r in conn.execute(select(RT, db.contacts.c.name.label("client"), db.contacts.c.phone.label("phone"))
                                          .select_from(RT.outerjoin(db.contacts, db.contacts.c.id == RT.c.contact_id))
                                          .where(RT.c.business_id == biz["id"], RT.c.rated_at >= a, RT.c.rated_at < b)
                                          .order_by(RT.c.rated_at.desc())).mappings()]
    names = {str(x["id"]): x["name"] for x in SA.team(conn, biz["id"])}
    per: dict = {}
    for r in rows:
        r["who"] = [names.get(s, "") for s in r["staff_ids"]]
        for s in r["staff_ids"]:
            p = per.setdefault(s, {"name": names.get(s, "—"), "n": 0, "sum": 0, "low": 0})
            p["n"] += 1
            p["sum"] += r["stars"]
            p["low"] += 1 if r["stars"] <= LOW else 0
    people = sorted([{**p, "avg": round(p["sum"] / p["n"], 1)} for p in per.values()], key=lambda p: (-p["avg"], p["name"]))
    sent = int(conn.execute(select(func.count()).select_from(RT).where(RT.c.business_id == biz["id"], RT.c.created_at >= a, RT.c.created_at < b)).scalar())
    n = len(rows)
    return {"rows": rows, "people": people, "n": n, "avg": round(sum(r["stars"] for r in rows) / n, 1) if n else None,
            "google": sum(1 for r in rows if r["google_at"]), "asked": sent}


def alert_low(biz: dict, http=None, now: datetime | None = None) -> int:
    """A 1–3 ⭐ rating: the owner hears it at once (who, which stylist, the comment, the phone) — once per visit."""
    from . import owner as OW
    now = now or datetime.now(timezone.utc)
    with db.tx() as conn:
        low = [dict(r) for r in conn.execute(select(RT, db.contacts.c.name.label("client"), db.contacts.c.phone.label("phone"))
                                             .select_from(RT.outerjoin(db.contacts, db.contacts.c.id == RT.c.contact_id))
                                             .where(RT.c.business_id == biz["id"], RT.c.stars <= LOW, RT.c.alerted.is_(False))).mappings()]
    n = 0
    for r in low:
        with db.tx() as conn:
            if not conn.execute(update(RT).where(RT.c.checkout_id == r["checkout_id"], RT.c.alerted.is_(False)).values(alerted=True)).rowcount:
                continue
            names = {str(x["id"]): x["name"] for x in SA.team(conn, biz["id"])}
            es = not OW.lang_of(biz).startswith("en")
            who = ", ".join(names.get(s, "") for s in r["staff_ids"]) or "—"
            text = ((f"⚠️ Calificación baja: {'⭐' * r['stars']} — {r['client'] or '—'} (atendió: {who})" if es else
                     f"⚠️ Low rating: {'⭐' * r['stars']} — {r['client'] or '—'} (served by: {who})")
                    + (f"\n«{r['comment']}»" if r["comment"] else "") + (f"\n{'Llámele' if es else 'Call'}: {r['phone']}" if r["phone"] else ""))
            a = OW.ask(conn, biz, "notice", text, {"text": text}, contact_id=r["contact_id"], by="valeria",
                       dedupe=f"payroll:low:{r['checkout_id']}", owner_says_go=True, now=now)
        if a:
            OW.run_now(biz, a["id"], http=http, now=now)
            n += 1
    return n


# ---------------------------------------------------------------- 6. turn order for walk-ins
def walkin_order(conn: Connection, biz: dict, now: datetime | None = None) -> list[dict]:
    """Who takes the next client without an appointment: people clocked in now (everyone on the team if nobody is),
    fewest walk-ins today first, then whoever has waited longest since her last one; busy with a client now = last."""
    from . import staff as SF
    now = now or datetime.now(timezone.utc)
    d = _local_day(biz, now)
    team = {r["id"]: r for r in SA.team(conn, biz["id"])}
    clocked_in = [sid for sid in team if SF.open_entry(conn, biz["id"], sid)]
    pool = clocked_in or [sid for sid, r in team.items() if r.get("bookable", True)] or list(team)
    n, last = {sid: 0 for sid in pool}, {}
    for c in sorted(SA.checkouts(conn, biz["id"], d), key=lambda c: c["created_at"]):
        if c["appointment_id"]:
            continue
        for sid in {ln.get("staff_id") for ln in c["lines"] if ln.get("kind") != "product" and ln.get("staff_id")}:
            try:
                u = UUID(sid)
            except ValueError:
                continue
            if u in n:
                n[u] += 1
                last[u] = c["created_at"]
    st, en = SA._span(biz, d)
    busy = {v["staff_id"] for v in SA.visits(conn, biz, st, en) if v["staff_id"] and v["state"] == "here" and v["starts_at"] <= now < v["ends_at"]}
    epoch = datetime(2000, 1, 1, tzinfo=timezone.utc)
    order = sorted(pool, key=lambda s: (s in busy, n[s], last.get(s, epoch), team[s]["name"]))
    return [{"staff_id": s, "name": team[s]["name"], "walkins": n[s], "busy": s in busy, "clocked": s in clocked_in} for s in order]


# ---------------------------------------------------------------- 7. profit
def profit(conn: Connection, biz: dict, start: date, end: date) -> dict:
    """Sales (register, refunds out; + deposits paid online) − every Books expense in the period (wages and advances included).
    Pay sheets not yet paid are shown apart (still owed) — they become an expense the day they are paid."""
    from . import pos as POS
    from . import salonpay as SP
    sales = 0
    d = start
    while d <= end:
        sales += POS.day_summary(conn, biz, d)["net_minor"]
        d += timedelta(days=1)
    online = SP.online(conn, biz, start, end)["minor"]
    cats: dict = {}
    for r in conn.execute(select(BE.c.category, func.sum(BE.c.amount_minor)).where(
            BE.c.business_id == biz["id"], BE.c.direction == "out", BE.c.voided_at.is_(None), BE.c.currency == biz["currency"],
            BE.c.on_date >= start, BE.c.on_date <= end).group_by(BE.c.category)):
        cats[r[0]] = int(r[1])
    other_in = int(conn.execute(select(func.coalesce(func.sum(BE.c.amount_minor), 0)).where(
        BE.c.business_id == biz["id"], BE.c.direction == "in", BE.c.voided_at.is_(None), BE.c.currency == biz["currency"],
        BE.c.on_date >= start, BE.c.on_date <= end)).scalar())
    expenses = sum(cats.values())
    owed = int(conn.execute(select(func.coalesce(func.sum(PR.c.net_minor), 0)).where(
        PR.c.business_id == biz["id"], PR.c.paid_at.is_(None))).scalar())
    cash_diff = sum(r["counted_minor"] - r["expected_minor"] for r in _last_close_per_day(conn, biz["id"], start, end).values())
    card_gap = sum(r.terminal_minor - r.register_minor for r in conn.execute(select(CC).where(
        CC.c.business_id == biz["id"], CC.c.day >= start, CC.c.day <= end)))
    return {"sales_minor": sales, "online_minor": online, "other_in_minor": other_in, "income_minor": sales + online + other_in,
            "expenses_minor": expenses, "by_cat": sorted(cats.items(), key=lambda x: -x[1]),
            "profit_minor": sales + online + other_in - expenses, "owed_minor": owed, "cash_diff_minor": cash_diff, "card_gap_minor": card_gap}


def _last_close_per_day(conn: Connection, business_id: UUID, start: date, end: date) -> dict:
    PD = db.pos_days
    out = {}
    for r in conn.execute(select(PD).where(PD.c.business_id == business_id, PD.c.day >= start, PD.c.day <= end)
                          .order_by(PD.c.day, PD.c.created_at)).mappings():
        out[r["day"]] = dict(r)                                  # a recount is a new row: the last one counts
    return out


# ---------------------------------------------------------------- the close: cash taken from the drawer comes off
def close_day(conn: Connection, biz: dict, actor: str, d: date, *, float_minor: int, counted_minor: int, note: str = "") -> dict:
    """The register's close minus the cash paid out of the drawer that day (advances, wages, expenses marked «de la caja»)."""
    from . import cafe as CF
    return CF.close_day(conn, biz, actor, d, float_minor=float_minor, counted_minor=counted_minor, note=note)


# ---------------------------------------------------------------- 8. the nightly message
W = {
    "es": {"head": "📊 {biz} · {day}", "sales": "Ventas: {v} ({n} cobros)", "per": "• {name}: {v} en servicios ({n})",
           "cash": "Caja: {state}", "cash_ok": "cuadró ✅", "cash_diff": "diferencia {v} ⚠️", "cash_none": "sin corte todavía ⚠️",
           "card": "Terminal: {state}", "card_ok": "cuadró con «Tarjeta» ✅", "card_gap": "diferencia {v} ⚠️",
           "card_none": "falta anotar el total de la terminal", "unch": "⚠️ Citas sin cobrar: {n}", "unch_l": "  – {t} {client} · {who}",
           "off": "No vino / canceladas: {n}", "off_l": "  – {t} {client} (marcó: {by})", "rc": "Recibos: {sent} de {total} llegaron",
           "rc_bad": "⚠️ {n} sin recibo (sin teléfono o sin canal)", "forgot": "⚠️ Olvidó salir del turno: {names}",
           "exp": "Gastos de hoy: {v}", "none": "Hoy no hubo cobros.",
           "rt": "Calificaciones: {avg} ⭐ ({n})", "rt_low": " · ⚠️ {n} baja(s)",
           "unpaid": "⚠️ Cobros por celular sin pagar: {n} ({v})",
           "prod": "{flag}{name}: {h} h {m:02d} min en turno · {n} servicios · {v} · ocupada {busy} %",
           "gap": "🚩 {name}: {h} h {m:02d} min sin cobrar ({a}–{b}) en turno",
           "wk": "Sin cita: {n} anotados · {done} cobrados · {left} se fueron", "wk_left": "  – {child} se fue: {why} (marcó: {by})",
           "wk_stuck": "  🚩 {child}: lo tomó {who} y no se ha cobrado", "gap_o": " · el resto del equipo cobró {n}"},
    "en": {"head": "📊 {biz} · {day}", "sales": "Sales: {v} ({n} charges)", "per": "• {name}: {v} in services ({n})",
           "cash": "Drawer: {state}", "cash_ok": "matched ✅", "cash_diff": "difference {v} ⚠️", "cash_none": "not closed yet ⚠️",
           "card": "Terminal: {state}", "card_ok": "matches «Card» ✅", "card_gap": "difference {v} ⚠️",
           "card_none": "terminal total not written yet", "unch": "⚠️ Visits not charged: {n}", "unch_l": "  – {t} {client} · {who}",
           "off": "No-shows / cancelled: {n}", "off_l": "  – {t} {client} (marked by: {by})", "rc": "Receipts: {sent} of {total} delivered",
           "rc_bad": "⚠️ {n} with no receipt (no phone or no channel)", "forgot": "⚠️ Forgot to clock out: {names}",
           "exp": "Expenses today: {v}", "none": "No charges today.",
           "rt": "Ratings: {avg} ⭐ ({n})", "rt_low": " · ⚠️ {n} low",
           "unpaid": "⚠️ Phone payments not paid: {n} ({v})",
           "prod": "{flag}{name}: {h} h {m:02d} min on shift · {n} services · {v} · busy {busy} %",
           "gap": "🚩 {name}: {h} h {m:02d} min with no sale ({a}–{b}) while clocked in",
           "wk": "Walk-ins: {n} written down · {done} charged · {left} left", "wk_left": "  – {child} left: {why} (marked by: {by})",
           "wk_stuck": "  🚩 {child}: taken by {who} and not charged", "gap_o": " · the rest of the team rang {n}"},
}


def summary_text(conn: Connection, biz: dict, d: date, lang: str) -> str:
    from . import pos as POS
    L = W["en" if lang.startswith("en") else "es"]
    es = L is W["es"]
    fm = lambda m: money.fmt(int(m), biz["currency"], locale="es_MX" if es else "en_US")   # noqa: E731
    tz = SA.tz(biz)
    s = POS.day_summary(conn, biz, d)
    out = [L["head"].format(biz=biz["name"], day=d.strftime("%d/%m/%Y"))]
    out.append(L["sales"].format(v=fm(s["net_minor"]), n=s["count"]) if s["count"] else L["none"])
    for p in sorted(SA.earnings(conn, biz, d, d), key=lambda p: -p["services_minor"]):
        if p["services_minor"]:
            out.append(L["per"].format(name=p["name"], v=fm(p["services_minor"]), n=p["services_n"]))
    close = _last_close_per_day(conn, biz["id"], d, d).get(d)
    if s["count"] or close:
        diff = (close["counted_minor"] - close["expected_minor"]) if close else None
        out.append(L["cash"].format(state=L["cash_none"] if close is None else L["cash_ok"] if diff == 0 else L["cash_diff"].format(v=fm(diff))))
    cc = card_check(conn, biz, d)
    if cc["register_minor"] or cc["terminal_minor"] is not None:
        out.append(L["card"].format(state=L["card_none"] if cc["terminal_minor"] is None else L["card_ok"] if cc["gap_minor"] == 0
                                    else L["card_gap"].format(v=fm(cc["gap_minor"]))))
    eod = min(datetime.now(timezone.utc), datetime.combine(d + timedelta(days=1), datetime.min.time(), tz))   # an open shift counts to now
    for p in productivity(conn, biz, d, now=eod):
        out.append(L["prod"].format(flag="🚩 " if p["flag"] else "", name=p["name"], h=p["clocked"] // 60, m=p["clocked"] % 60, n=p["n"],
                                    v=fm(p["sales_minor"]), busy=p["busy"]))
    for g in gap_flags(conn, biz, d, now=eod):
        out.append(L["gap"].format(name=g["name"], h=g["minutes"] // 60, m=g["minutes"] % 60, a=g["start"].astimezone(tz).strftime("%H:%M"),
                                   b=g["end"].astimezone(tz).strftime("%H:%M")) + (L["gap_o"].format(n=g["others"]) if g["others"] else ""))
    from . import salonmostrador as MO                         # counterday01: walk-ins written at the counter
    if MO.on(biz):
        wf = MO.walkin_flags(conn, biz, d, now=eod)
        if wf["n"]:
            out.append(L["wk"].format(n=wf["n"], done=wf["done"], left=len(wf["left"])))
            out += [L["wk_left"].format(child=w["child"], why=w["note"], by=w["by"] or "—") for w in wf["left"][:8]]
            out += [L["wk_stuck"].format(child=w["child"], who=w["stylist"] or "—") for w in wf["stuck"][:8]]
    un = uncharged(conn, biz, d, now=datetime.combine(d + timedelta(days=1), datetime.min.time(), tz))
    if un:
        out.append(L["unch"].format(n=len(un)))
        out += [L["unch_l"].format(t=u["at"].astimezone(tz).strftime("%H:%M"), client=u["client"], who=u["stylist"] or "—") for u in un[:8]]
    off = marked_off(conn, biz, d)
    if off:
        out.append(L["off"].format(n=len(off)))
        out += [L["off_l"].format(t=o["starts_at"].astimezone(tz).strftime("%H:%M"), client=o["client"] or o["title"], by=o["by"] or "—") for o in off[:8]]
    rc = receipts_day(conn, biz, d)
    if rc["total"]:
        out.append(L["rc"].format(sent=rc["sent"], total=rc["total"]))
        if rc["not_sent"]:
            out.append(L["rc_bad"].format(n=rc["not_sent"]))
    up = unpaid_phone(conn, biz)
    if up:
        out.append(L["unpaid"].format(n=len(up), v=fm(sum(u["total_minor"] for u in up))))
    rt = ratings(conn, biz, d, d)
    if rt["n"]:
        out.append(L["rt"].format(avg=rt["avg"], n=rt["n"]) + (L["rt_low"].format(n=sum(1 for r in rt["rows"] if r["stars"] <= LOW))
                                                                if any(r["stars"] <= LOW for r in rt["rows"]) else ""))
    forgot = sorted({e["staff_name"] for e in shifts(conn, biz, monday(d), d)["entries"] if e["forgot"]})
    if forgot:
        out.append(L["forgot"].format(names=", ".join(forgot)))
    exp = int(conn.execute(select(func.coalesce(func.sum(BE.c.amount_minor), 0)).where(
        BE.c.business_id == biz["id"], BE.c.direction == "out", BE.c.voided_at.is_(None), BE.c.on_date == d)).scalar())
    if exp:
        out.append(L["exp"].format(v=fm(exp)))
    return "\n".join(out)


def summary_hour(biz: dict) -> int:
    v = (biz.get("features") or {}).get("payroll_summary_hour")
    return v if isinstance(v, int) and 0 <= v <= 23 else SUMMARY_HOUR


def round_(now: datetime | None = None, http=None) -> dict:
    """The job step: receipts out; at the summary hour, the day's note to the owner (once a day)."""
    from . import owner as OW
    now = now or datetime.now(timezone.utc)
    stats = {"receipts": 0, "summary": 0}
    with db.tx() as conn:
        bizs = [dict(r) for r in conn.execute(select(db.businesses).where(
            db.businesses.c.features["salon_payroll"].astext == "true", db.businesses.c.suspended_at.is_(None))).mappings()]
    for biz in bizs:
        if not on(biz):
            continue
        stats["receipts"] += send_receipts(biz, http=http, now=now)
        stats["low"] = stats.get("low", 0) + alert_low(biz, http=http, now=now)
        local = now.astimezone(SA.tz(biz))
        if local.hour < summary_hour(biz):
            continue
        d = local.date()
        lang = OW.lang_of(biz)
        with db.tx() as conn:
            text = summary_text(conn, biz, d, lang)
            a = OW.ask(conn, biz, "notice", text, {"text": text}, by="valeria", dedupe=f"payroll:summary:{d.isoformat()}",
                       owner_says_go=True, now=now)
        if a:
            OW.run_now(biz, a["id"], http=http, now=now)
            stats["summary"] += 1
    return stats
