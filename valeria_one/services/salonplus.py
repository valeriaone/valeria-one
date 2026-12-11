"""salon4 (v0.74): what a beauty salon does beyond the chair — Tad 2026-12-11 «usm go build the 4 anyway».

1. Patch test (prueba de alergia). A service can need one (tinte, pestañas, keratina…): a test done on the client at least
   48 h before, and not older than PATCH_VALID_DAYS. Every visit of such a service shows on Hoy / Agenda / the client's
   record whether it is covered; a test that reacted is a warning on every later visit. When it's booked without a valid
   test, the client is asked once on her channel to come for it (no channel = it stays on the owner's «Pendientes»).
2. A domicilio. A visit at the client's place: the address, what the travel costs (a «Traslado» line at the register, no
   commission on it) and the travel minutes, blocked on the stylist's time before and after (taken off again when the
   visit is cancelled or moved, by the salon or anyone else).
3. Prueba (novias / eventos). A service can need a trial before the day (maquillaje, peinado de novia): until a trial is
   booked for it, before it, the visit says so, and «Agendar prueba» books one for the same client.
4. Lista de espera. A client waits for a DAY (any time, morning or afternoon) for a service, with anyone or one stylist.
   When that day has room (a cancellation, a move, a stylist added…) she is told on her channel with the booking link
   for that day — once; no channel = «No se pudo avisar — llámele». From the salon or from her own booking page.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from .. import config, db, phones, packs
from . import Invalid, NotFound, log

OPT, PT, EX, WL, AP = db.salon_service_opts, db.salon_patch_tests, db.salon_visit_extras, db.salon_waitlist, db.appointments
FLAGS = ("patch_test", "home", "trial")
PATCH_HOURS = 48
PATCH_VALID_DAYS = 180
REACTION_DAYS = 730
AFTERNOON = time(14)
NEXT_AFTER_MIN = 30                                       # the next one waiting hears 30 min after the first, if the spot is still open
LIVE = ("booked", "confirmed")

PATCH_ASK = ("Hola {name}, para su {service} del {when} necesitamos hacerle una pequeña prueba de alergia al menos 48 horas antes "
             "(unos minutos, sin costo). ¿Qué día puede pasar al salón? —{business}")
WAIT_OPEN = ("Hola {name}, se abrió un lugar para {service} el {day} en {business}. Apártelo aquí antes de que se ocupe: {link}")


# ---------------------------------------------------------------- what each service needs
def opts(conn: Connection, business_id: UUID) -> dict[UUID, dict]:
    return {r["service_id"]: dict(r) for r in conn.execute(select(OPT).where(OPT.c.business_id == business_id)).mappings()}


def set_opts(conn: Connection, biz: dict, service_id: UUID, **flags) -> None:
    if not conn.execute(select(db.booking_services.c.id).where(db.booking_services.c.business_id == biz["id"],
                                                               db.booking_services.c.id == service_id)).first():
        raise NotFound("service")
    vals = {k: bool(flags.get(k)) for k in FLAGS}
    conn.execute(pg_insert(OPT).values(service_id=service_id, business_id=biz["id"], **vals)
                 .on_conflict_do_update(index_elements=[OPT.c.service_id], set_=vals))


def _flag(conn: Connection, service_id, name: str) -> bool:
    if not service_id:
        return False
    return bool(conn.execute(select(getattr(OPT.c, name)).where(OPT.c.service_id == service_id)).scalar())


# ---------------------------------------------------------------- 1. patch test
def add_patch_test(conn: Connection, biz: dict, actor: str, contact_id: UUID, *, done_on, result: str, product: str = "") -> dict:
    if not conn.execute(select(db.contacts.c.id).where(db.contacts.c.business_id == biz["id"], db.contacts.c.id == contact_id)).first():
        raise NotFound("contact")
    if result not in ("ok", "reaccion"):
        raise Invalid("Resultado · Result", "result")
    try:
        d = done_on if isinstance(done_on, date) else date.fromisoformat(str(done_on))
    except ValueError:
        raise Invalid("Fecha de la prueba · Test date", "done_on") from None
    today = datetime.now(timezone.utc).astimezone(ZoneInfo(biz["timezone"])).date()
    if d > today or d < today - timedelta(days=REACTION_DAYS):
        raise Invalid("Fecha de la prueba · Test date", "done_on")
    row = dict(conn.execute(insert(PT).values(business_id=biz["id"], contact_id=contact_id, done_on=d, result=result,
                                              product=" ".join((product or "").split())[:160], created_by=actor[:100])
                            .returning(PT)).mappings().one())
    log(conn, biz["id"], "salon.patch_test", actor, row["id"], {"result": result})
    return row


def patch_tests(conn: Connection, business_id: UUID, contact_id: UUID) -> list[dict]:
    return [dict(r) for r in conn.execute(select(PT).where(PT.c.business_id == business_id, PT.c.contact_id == contact_id)
                                          .order_by(PT.c.done_on.desc(), PT.c.created_at.desc()).limit(50)).mappings()]


def patch_state(conn: Connection, biz: dict, contact_id: UUID | None, starts_at: datetime, now: datetime | None = None) -> str:
    """For a visit that needs a test: ok | reaccion (a test reacted — check before applying) | missing | too_late (no time left
    for 48 h)."""
    if not contact_id:
        return "missing"
    now = now or datetime.now(timezone.utc)
    tz = ZoneInfo(biz["timezone"])
    day = starts_at.astimezone(tz).date()
    rows = patch_tests(conn, biz["id"], contact_id)
    if any(r["result"] == "reaccion" and r["done_on"] >= day - timedelta(days=REACTION_DAYS) for r in rows):
        return "reaccion"
    for r in rows:                                             # 48 h = done two days before or earlier (the day is kept, not the hour)
        if r["result"] == "ok" and day - timedelta(days=PATCH_VALID_DAYS) <= r["done_on"] <= day - timedelta(days=2):
            return "ok"
    return "too_late" if now + timedelta(hours=PATCH_HOURS) > starts_at else "missing"


# ---------------------------------------------------------------- 2 + 3. a visit's extras: at her place, a trial
def extras(conn: Connection, appointment_ids: list) -> dict[UUID, dict]:
    if not appointment_ids:
        return {}
    return {r["appointment_id"]: dict(r) for r in conn.execute(select(EX).where(EX.c.appointment_id.in_(appointment_ids))).mappings()}


def _travel_blocks(conn: Connection, biz: dict, actor: str, ap: dict, minutes: int) -> list[str]:
    """The stylist's time for the way there and back, blocked as time off around the visit."""
    from . import booking as BK
    from . import staff as SF
    if not minutes or not ap["staff_id"]:
        return []
    before = (ap["starts_at"] - timedelta(minutes=minutes), ap["starts_at"])
    after = (ap["ends_at"], ap["ends_at"] + timedelta(minutes=minutes))
    for a, b in (before, after):
        if BK.clash(conn, biz, a, b, ap["staff_id"], ignore=ap["id"]):
            raise Invalid("No hay tiempo para el traslado: la estilista tiene otra cita · No time to travel: the stylist has "
                          "another appointment", "travel_minutes")
    return [str(SF.add_time_off(conn, biz, actor, ap["staff_id"], a, b, "Traslado · Travel")["id"]) for a, b in (before, after)]


def _drop_blocks(conn: Connection, business_id: UUID, blocks) -> None:
    ids = [UUID(x) for x in (blocks or [])]
    if ids:
        conn.execute(delete(db.staff_time_off).where(db.staff_time_off.c.business_id == business_id, db.staff_time_off.c.id.in_(ids)))


def save_visit(conn: Connection, biz: dict, actor: str, appt: dict, *, home_address: str = "", travel_minor: int | None = None,
               travel_minutes=0, trial_of: UUID | None = None) -> dict | None:
    """After the salon books a visit: at the client's place (address + travel), and/or the trial for an event visit."""
    addr = " ".join((home_address or "").split())[:300]
    try:
        mins = int(travel_minutes or 0)
    except (TypeError, ValueError):
        raise Invalid("Minutos de traslado · Travel minutes", "travel_minutes") from None
    if not 0 <= mins <= 240:
        raise Invalid("Minutos de traslado: de 0 a 240 · Travel minutes: 0 to 240", "travel_minutes")
    if travel_minor is not None and travel_minor < 0:
        raise Invalid("Traslado · Travel", "travel")
    if trial_of:
        ev = conn.execute(select(AP).where(AP.c.business_id == biz["id"], AP.c.id == trial_of)).mappings().first()
        if not ev:
            raise NotFound("appointment")
        if ev["contact_id"] != appt["contact_id"] or appt["starts_at"] >= ev["starts_at"]:
            raise Invalid("La prueba debe ser de la misma clienta y antes del evento · The trial must be the same client, before "
                          "the event", "trial_of")
    if not addr and not trial_of:
        return None
    if not addr:
        travel_minor, mins = None, 0
    blocks = _travel_blocks(conn, biz, actor, appt, mins) if addr else []
    row = dict(conn.execute(pg_insert(EX).values(appointment_id=appt["id"], business_id=biz["id"], home_address=addr or None,
                                                 travel_minor=travel_minor, travel_minutes=mins, travel_blocks=blocks, trial_of=trial_of)
                            .on_conflict_do_update(index_elements=[EX.c.appointment_id],
                                                   set_={"home_address": addr or None, "travel_minor": travel_minor,
                                                         "travel_minutes": mins, "travel_blocks": blocks, "trial_of": trial_of})
                            .returning(EX)).mappings().one())
    if addr:
        conn.execute(update(AP).where(AP.c.id == appt["id"]).values(location=addr))
    log(conn, biz["id"], "salon.visit_extras", actor, appt["id"], {"home": bool(addr), "trial": bool(trial_of)})
    return row


def moved(conn: Connection, biz: dict, actor: str, appt_id: UUID) -> None:
    """The visit moved: its travel time moves with it (or the move is refused if the stylist has no time for the way)."""
    ex = conn.execute(select(EX).where(EX.c.appointment_id == appt_id)).mappings().first()
    if not ex or not ex["home_address"]:
        return
    _drop_blocks(conn, biz["id"], ex["travel_blocks"])
    ap = dict(conn.execute(select(AP).where(AP.c.id == appt_id)).mappings().one())
    blocks = _travel_blocks(conn, biz, actor, ap, ex["travel_minutes"])
    conn.execute(update(EX).where(EX.c.appointment_id == appt_id).values(travel_blocks=blocks))


def release_cancelled(conn: Connection, business_id: UUID | None = None) -> int:
    """Travel time of visits cancelled anywhere (the salon, the client on WhatsApp, the booking page) is freed."""
    q = (select(EX.c.appointment_id, EX.c.business_id, EX.c.travel_blocks).join(AP, AP.c.id == EX.c.appointment_id)
         .where(AP.c.status.in_(("cancelled", "no_show")), func.jsonb_array_length(EX.c.travel_blocks) > 0)).limit(500)
    if business_id:
        q = q.where(EX.c.business_id == business_id)
    n = 0
    for r in conn.execute(q).mappings().all():
        _drop_blocks(conn, r["business_id"], r["travel_blocks"])
        conn.execute(update(EX).where(EX.c.appointment_id == r["appointment_id"]).values(travel_blocks=[]))
        n += 1
    return n


def _trial_booked(conn: Connection, ap: dict) -> bool:
    return bool(conn.execute(select(EX.c.appointment_id).join(AP, AP.c.id == EX.c.appointment_id)
                             .where(EX.c.trial_of == ap["id"], AP.c.status.in_(("booked", "confirmed", "done")),
                                    AP.c.starts_at < ap["starts_at"])).first())


# ---------------------------------------------------------------- on screen: Hoy, Agenda, the record, Pendientes
def annotate(conn: Connection, biz: dict, visits: list[dict], now: datetime | None = None) -> None:
    """Adds to each visit: home (address, travel), trial_for (it is a trial), needs_trial, patch (ok|reaccion|missing|too_late|None)."""
    if not visits:
        return
    o = opts(conn, biz["id"])
    ex = extras(conn, [v["id"] for v in visits])
    for v in visits:
        e, f = ex.get(v["id"]) or {}, o.get(v.get("service_id")) or {}
        v["home"] = e.get("home_address")
        v["travel_minor"], v["travel_minutes"] = e.get("travel_minor"), e.get("travel_minutes") or 0
        v["trial_for"] = e.get("trial_of")
        v["patch"] = patch_state(conn, biz, v.get("contact_id"), v["starts_at"], now) if f.get("patch_test") else None
        v["needs_trial"] = (bool(f.get("trial")) and not v["trial_for"] and v.get("status") in LIVE   # the trial itself needs none
                            and not _trial_booked(conn, v))


def pending(conn: Connection, biz: dict, days: int = 21, now: datetime | None = None) -> dict:
    """What the owner has to sort out in the next weeks: patch tests not done, events without a trial, the waiting list."""
    now = now or datetime.now(timezone.utc)
    o = opts(conn, biz["id"])
    need = [sid for sid, f in o.items() if f["patch_test"] or f["trial"]]
    rows = []
    if need:
        rows = [dict(r) for r in conn.execute(
            select(AP, db.contacts.c.name.label("client"), db.contacts.c.phone.label("phone"))
            .select_from(AP.outerjoin(db.contacts, db.contacts.c.id == AP.c.contact_id))
            .where(AP.c.business_id == biz["id"], AP.c.service_id.in_(need), AP.c.status.in_(LIVE), AP.c.starts_at > now,
                   AP.c.starts_at < now + timedelta(days=days)).order_by(AP.c.starts_at)).mappings()]
    annotate(conn, biz, rows, now)
    tz = ZoneInfo(biz["timezone"])
    return {"patch": [r for r in rows if r["patch"] in ("missing", "too_late", "reaccion")],
            "trial": [r for r in rows if r["needs_trial"]],
            "waiting": waiting(conn, biz, now.astimezone(tz).date())}


# ---------------------------------------------------------------- 4. the waiting list
def join(conn: Connection, biz: dict, actor: str, *, service_id: UUID, day, name: str = "", phone: str = "",
         contact_id: UUID | None = None, staff_id: UUID | None = None, part: str = "") -> dict:
    from . import booking as BK
    svc = conn.execute(select(db.booking_services).where(db.booking_services.c.business_id == biz["id"],
                                                         db.booking_services.c.id == service_id,
                                                         db.booking_services.c.active)).mappings().first()
    if not svc:
        raise NotFound("service")
    try:
        d = day if isinstance(day, date) else date.fromisoformat(str(day))
    except ValueError:
        raise Invalid("Día · Day", "day") from None
    today = datetime.now(timezone.utc).astimezone(ZoneInfo(biz["timezone"])).date()
    if not today <= d <= today + timedelta(days=120):
        raise Invalid("Día: de hoy a 4 meses · Day: today to 4 months", "day")
    if part not in ("", "manana", "tarde"):
        part = ""
    if staff_id and not conn.execute(select(db.staff_members.c.id).where(db.staff_members.c.business_id == biz["id"],
                                                                         db.staff_members.c.id == staff_id)).first():
        raise NotFound("staff")
    if not contact_id:
        if not (name or "").strip():
            raise Invalid("Escriba el nombre · Write the name", "name")
        try:
            e164 = phones.e164(phone, packs.country(biz["country"]))
        except phones.BadPhone:
            raise Invalid("Revise el teléfono: es para avisarle · Check the phone: it's how she hears", "phone") from None
        contact_id = BK.customer(conn, biz, name=name.strip()[:200], e164=e164)["id"]
    have = conn.execute(select(WL).where(WL.c.business_id == biz["id"], WL.c.contact_id == contact_id, WL.c.service_id == service_id,
                                         WL.c.day == d, WL.c.status == "waiting")).mappings().first()
    if have:
        return dict(have)
    row = dict(conn.execute(insert(WL).values(business_id=biz["id"], contact_id=contact_id, service_id=service_id, day=d,
                                              staff_id=staff_id, part=part).returning(WL)).mappings().one())
    log(conn, biz["id"], "salon.waitlisted", actor, row["id"], {"service": svc["name"]})
    return row


def waiting(conn: Connection, biz: dict, since: date) -> list[dict]:
    S, C = db.booking_services, db.contacts
    q = (select(WL, S.c.name.label("service"), C.c.name.label("client"), C.c.phone.label("phone"), db.staff_members.c.name.label("stylist"))
         .select_from(WL.join(S, S.c.id == WL.c.service_id).join(C, C.c.id == WL.c.contact_id)
                      .outerjoin(db.staff_members, db.staff_members.c.id == WL.c.staff_id))
         .where(WL.c.business_id == biz["id"], WL.c.day >= since, WL.c.status.in_(("waiting", "told", "unreachable")))
         .order_by(WL.c.day, WL.c.created_at).limit(300))
    return [dict(r) for r in conn.execute(q).mappings()]


def remove(conn: Connection, biz: dict, actor: str, entry_id: UUID) -> None:
    if not conn.execute(update(WL).where(WL.c.business_id == biz["id"], WL.c.id == entry_id, WL.c.status != "removed")
                        .values(status="removed")).rowcount:
        raise NotFound("waitlist")
    log(conn, biz["id"], "salon.waitlist_removed", actor, entry_id)


def room(conn: Connection, biz: dict, entry: dict, now: datetime | None = None) -> list[datetime]:
    """Free starts that day for her service (with her stylist, if she asked for one), in the part of the day she wants."""
    from . import booking as BK
    try:
        left, _ = BK.spots(conn, biz, entry["service_id"], entry["day"], now, staff=entry["staff_id"])
    except (NotFound, Invalid):
        return []
    tz = ZoneInfo(biz["timezone"])
    out = []
    for t in left:
        lt = t.astimezone(tz).time()
        if entry["part"] == "manana" and lt >= AFTERNOON or entry["part"] == "tarde" and lt < AFTERNOON:
            continue
        out.append(t)
    return out


# ---------------------------------------------------------------- the job: patch asks, the waiting list told, travel freed
def _salons(conn: Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(select(db.businesses).where(db.businesses.c.suspended_at.is_(None),
                                                                      db.businesses.c.features["salon_admin"].astext == "true")).mappings()]


def round_(now: datetime | None = None, http=None) -> dict:
    from babel.dates import format_date

    from . import contracts as K
    from .reminders import when_text
    from .salonchat import split_name
    now = now or datetime.now(timezone.utc)
    stats = {"patch_asked": 0, "waitlist_told": 0, "unreachable": 0, "travel_freed": 0}
    with db.tx() as conn:
        stats["travel_freed"] = release_cancelled(conn)
        salons = _salons(conn)
    for biz in salons:
        # 1. patch test: booked, needs one, none valid, time left for 48 h — asked once
        with db.tx() as conn:
            o = [sid for sid, f in opts(conn, biz["id"]).items() if f["patch_test"]]
            due = [] if not o else [dict(r) for r in conn.execute(
                select(AP).outerjoin(EX, EX.c.appointment_id == AP.c.id)
                .where(AP.c.business_id == biz["id"], AP.c.service_id.in_(o), AP.c.status.in_(LIVE), AP.c.contact_id.isnot(None),
                       AP.c.starts_at > now + timedelta(hours=PATCH_HOURS), AP.c.starts_at < now + timedelta(days=60),
                       EX.c.patch_asked_at.is_(None)).limit(100)).mappings()]
        for ap in due:
            with db.tx() as conn:
                if patch_state(conn, biz, ap["contact_id"], ap["starts_at"], now) != "missing":
                    continue
                conn.execute(pg_insert(EX).values(appointment_id=ap["id"], business_id=biz["id"], patch_asked_at=now)
                             .on_conflict_do_update(index_elements=[EX.c.appointment_id], set_={"patch_asked_at": now}))
                name = conn.execute(select(db.contacts.c.name).where(db.contacts.c.id == ap["contact_id"])).scalar() or ""
            text = PATCH_ASK.format(name=name.split(" ")[0], service=split_name(ap["title"])[1].lower(),
                                    when=when_text(biz, ap["starts_at"], "es"), business=biz["name"])
            ch, _ = K._deliver(biz, "patch_test", ap["contact_id"], re.sub(r"\s+", " ", text).replace("Hola ,", "Hola,"), http=http, now=now)
            stats["patch_asked"] += 1 if ch else 0
        # 4. the waiting list: a day with room for her → told once, with the link for that day
        with db.tx() as conn:
            today = now.astimezone(ZoneInfo(biz["timezone"])).date()
            entries = [dict(r) for r in conn.execute(select(WL).where(WL.c.business_id == biz["id"], WL.c.status == "waiting",
                                                                      WL.c.day >= today).order_by(WL.c.created_at).limit(200)).mappings()]
        taken: set = set()                                     # an opening goes to the first one waiting; the next one 30 min later
        for e in entries:
            if (e["service_id"], e["day"]) in taken:
                continue
            with db.tx() as conn:
                recent = conn.execute(select(WL.c.id).where(WL.c.business_id == biz["id"], WL.c.service_id == e["service_id"],
                                                            WL.c.day == e["day"], WL.c.status == "told",
                                                            WL.c.told_at > now - timedelta(minutes=NEXT_AFTER_MIN))).first()
                free = [] if recent else room(conn, biz, e, now)
                if not free:
                    continue
                if not conn.execute(update(WL).where(WL.c.id == e["id"], WL.c.status == "waiting")
                                    .values(status="told", told_at=now)).rowcount:
                    continue
                svc = conn.execute(select(db.booking_services.c.name).where(db.booking_services.c.id == e["service_id"])).scalar() or ""
                name = conn.execute(select(db.contacts.c.name).where(db.contacts.c.id == e["contact_id"])).scalar() or ""
            taken.add((e["service_id"], e["day"]))
            link = (f"{config.PUBLIC_URL()}/b/{biz['slug']}/{e['service_id']}?d={e['day'].isoformat()}"
                    + (f"&p={e['staff_id']}" if e["staff_id"] else ""))
            text = WAIT_OPEN.format(name=name.split(" ")[0], service=split_name(svc)[1].lower(), business=biz["name"], link=link,
                                    day=format_date(e["day"], "EEEE d 'de' MMMM", locale="es"))
            ch, _ = K._deliver(biz, "waitlist", e["contact_id"], re.sub(r"\s+", " ", text).replace("Hola ,", "Hola,"), http=http, now=now)
            with db.tx() as conn:
                conn.execute(update(WL).where(WL.c.id == e["id"]).values(channel=ch) if ch
                             else update(WL).where(WL.c.id == e["id"]).values(status="unreachable"))
            stats["waitlist_told" if ch else "unreachable"] += 1
    return stats
