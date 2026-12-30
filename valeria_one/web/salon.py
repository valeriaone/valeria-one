"""salon70 (v0.70): the salon's own admin screens, in the salon's own look (its name, colour, Italiana + Jost).

/salon            Hoy        — today by hour: client, service, stylist, llegó / cobrar / no vino, warnings, the day's money
/salon/agenda     Agenda     — day: a column per stylist; week: one stylist; book a free slot, drag to move, block time off
/salon/caja       Caja       — charge a visit (services + shelf products, a stylist per line, tips per stylist), the day close
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, time, timedelta
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, update

from .. import db, money
from ..services import Invalid, NotFound
from ..services import inventory as INV
from ..services import salon as SA
from ..services import salonplus as SP4
from ..services import salonkids as KS
from . import _ctx, _flash, _form, _go, _guard, _lang, render

router = APIRouter(include_in_schema=False)

W = {
    "es": {"hoy": "Hoy", "agenda": "Agenda", "caja": "Caja", "coming": "Por llegar", "here": "Llegó", "done": "Terminada",
           "paid": "Cobrada", "no_show": "No vino", "arrived": "Llegó", "charge": "Cobrar", "noshow": "No vino",
           "today_sales": "Ventas de hoy", "tips": "Propinas", "visits": "Citas", "waiting": "Mensajes esperando",
           "nothing": "No hay citas hoy.", "skin_pending": "No ha contestado su cuestionario de piel", "day": "Día", "week": "Semana",
           "salon": "Salón", "book": "Agendar", "service": "Servicio", "client": "Clienta", "phone": "Teléfono (opcional)",
           "who": "Con quién", "anyone": "Sin asignar", "when": "Hora", "note": "Nota", "save": "Guardar", "cancel": "Cancelar",
           "block": "Bloquear tiempo", "until": "Hasta", "reason": "Motivo", "today": "Hoy", "prev": "Anterior", "next": "Siguiente",
           "new_sale": "Venta sin cita", "add_service": "Agregar servicio", "add_product": "Agregar producto", "price": "Precio",
           "qty": "Cant.", "discount": "Descuento", "tip_for": "Propina para", "method": "Forma de pago", "cash": "Efectivo",
           "card": "Tarjeta", "other": "Transferencia", "cash_given": "Pagó con", "total": "Total", "close": "Corte del día",
           "by_method": "Por forma de pago", "person": "Persona", "services": "Servicios", "products": "Productos",
           "commission": "Comisión", "float": "Fondo de caja", "counted": "Contado en caja", "expected": "Debe haber",
           "difference": "Diferencia", "do_close": "Hacer el corte", "closed": "Cortes hechos", "pick_product": "Elija un producto",
           "receipt": "Recibo", "charged": "Cobrado. Recibo listo.", "drag": "Arrastre una cita para moverla; toque un espacio libre para agendar.",
           "lang": "EN", "signout": "Salir"},
    "en": {"hoy": "Today", "agenda": "Calendar", "caja": "Register", "coming": "Coming", "here": "Here", "done": "Done",
           "paid": "Paid", "no_show": "No-show", "arrived": "Arrived", "charge": "Charge", "noshow": "No-show",
           "today_sales": "Today's sales", "tips": "Tips", "visits": "Appointments", "waiting": "Messages waiting",
           "nothing": "No appointments today.", "skin_pending": "Hasn't answered her skin questionnaire", "day": "Day", "week": "Week",
           "salon": "Salon", "book": "Book", "service": "Service", "client": "Client", "phone": "Phone (optional)",
           "who": "With", "anyone": "Unassigned", "when": "Time", "note": "Note", "save": "Save", "cancel": "Cancel",
           "block": "Block time", "until": "Until", "reason": "Reason", "today": "Today", "prev": "Previous", "next": "Next",
           "new_sale": "Sale without appointment", "add_service": "Add service", "add_product": "Add product", "price": "Price",
           "qty": "Qty", "discount": "Discount", "tip_for": "Tip for", "method": "Payment", "cash": "Cash",
           "card": "Card", "other": "Transfer", "cash_given": "Paid with", "total": "Total", "close": "Day close",
           "by_method": "By payment", "person": "Person", "services": "Services", "products": "Products",
           "commission": "Commission", "float": "Starting cash", "counted": "Counted in drawer", "expected": "Should be",
           "difference": "Difference", "do_close": "Close the day", "closed": "Closes done", "pick_product": "Pick a product",
           "receipt": "Receipt", "charged": "Charged. Receipt ready.", "drag": "Drag an appointment to move it; tap a free slot to book.",
           "lang": "ES", "signout": "Sign out"},
}


def _l(request: Request, biz: dict) -> str:
    return "en" if _lang(request, biz).startswith("en") else "es"


def _need(request: Request, owner: bool = False) -> dict:
    """salon71: stylists see the day, agenda, clients, caja and packages; pay, services, products, reports, the day close
    and settings are the owner's."""
    ctx = _ctx(request)
    if not SA.enabled(ctx["biz"]):
        raise NotFound("page")
    from ..services import salonmostrador as MO
    if MO.on(ctx["biz"]) and ctx["role"] != "owner":           # counter01: a stylist opens only what the owner lets her
        from . import _Redirect
        path = request.url.path
        with db.tx() as conn:
            ok = MO.allowed(conn, ctx["biz"], (ctx.get("user") or {}).get("id"), path)
        if not ok:
            _flash(request, "x", "warn", raw="Esa pantalla no está en su acceso · That screen isn't in your access")
            raise _Redirect("/salon/turnos" if path != "/salon/turnos" else "/mostrador")
        if owner and not MO.need_for(path)[1]:                 # a screen of the owner's that no permission opens
            _flash(request, "x", "warn", raw="Solo la dueña · Owner only")
            raise _Redirect("/salon/turnos")
        return ctx
    if owner and ctx["role"] != "owner":
        from . import _Redirect
        _flash(request, "x", "warn", raw="Solo la dueña · Owner only")
        raise _Redirect("/salon")
    return ctx


def _page(request: Request, ctx: dict, name: str, page: str, **kw):
    lang = _l(request, ctx["biz"])
    from ..services import salonmostrador as MO
    if MO.on(ctx["biz"]) and ctx.get("role") != "owner" and "nav_ok" not in kw:   # counter01: her menu = what she may open
        with db.tx() as conn:
            kw["nav_ok"] = MO.nav_ok(conn, ctx["biz"], (ctx.get("user") or {}).get("id"))
    kw.setdefault("counter", bool(request.session.get("counter")) and MO.on(ctx["biz"]))
    if kw["counter"]:
        with db.tx() as conn:
            st = MO.staff_of_user(conn, ctx["biz"]["id"], (ctx.get("user") or {}).get("id"))
        kw["counter_name"] = st["name"] if st else ""
    kw.setdefault("counter_on", MO.on(ctx["biz"]))
    return render(request, name, ctx, page=page, role=ctx.get("role"), T=W[lang], lang=lang, sc=(ctx["biz"].get("site") or {}).get("color") or "#384443",
                  fm=lambda m: money.fmt(int(m), ctx["biz"]["currency"], locale="es_MX" if lang == "es" else "en_US") if m is not None else "", **kw)


def _js(v) -> str:
    """Data for a <script>: real accents, and never a «</» that could end the script."""
    return json.dumps(v, ensure_ascii=False).replace("</", "<\\/")


def _day(v: str | None, biz: dict) -> date:
    try:
        return date.fromisoformat(v) if v else SA.today(biz)
    except ValueError:
        return SA.today(biz)


# ---------------------------------------------------------------- Hoy
@router.get("/salon")
@_guard
async def hoy(request: Request):
    ctx = _need(request)
    biz = ctx["biz"]
    d = _day(request.query_params.get("d"), biz)
    with db.tx() as conn:
        board = SA.day_board(conn, biz, d)
        pend = SP4.pending(conn, biz)                          # salon4: patch tests, trials, the waiting list
    tz = SA.tz(biz)
    for v in board["visits"]:
        v["hm"] = v["starts_at"].astimezone(tz).strftime("%H:%M")
        v["end"] = v["ends_at"].astimezone(tz).strftime("%H:%M")
    if KS.on(biz):                                             # kidsalon01: which child, their age and what to watch for
        with db.tx() as conn:
            kv = KS.visit_kids(conn, biz["id"], [v["id"] for v in board["visits"]])
        for v in board["visits"]:
            k = kv.get(v["id"])
            v["kid"] = k and {**k, "age": KS.age(k.get("birthday"), d)}
            v["first_cut"] = "primer corte" in (v.get("title") or "").lower()
    chk = None
    if PRL.on(biz):                                            # payroll01: visits not charged, no-shows marked, who's next for a walk-in
        with db.tx() as conn:
            chk = {"uncharged": PRL.uncharged(conn, biz, d), "off": PRL.marked_off(conn, biz, d) if ctx.get("role") == "owner" else [],
                   "walkin": PRL.walkin_order(conn, biz) if d == SA.today(biz) else [], "unpaid": PRL.unpaid_phone(conn, biz),
                   "gaps": PRL.gap_flags(conn, biz, d) if ctx.get("role") == "owner" else [],
                   "prod": PRL.productivity(conn, biz, d) if ctx.get("role") == "owner" else []}
            from ..services import salonmostrador as MOh
            chk["wk"] = MOh.walkin_flags(conn, biz, d) if (MOh.on(biz) and ctx.get("role") == "owner") else None
        for g in chk["gaps"]:
            g["a"], g["b"] = g["start"].astimezone(tz).strftime("%H:%M"), g["end"].astimezone(tz).strftime("%H:%M")
        for u in chk["uncharged"]:
            u["hm"] = u["at"].astimezone(tz).strftime("%H:%M")
        for o in chk["off"]:
            o["hm"] = o["starts_at"].astimezone(tz).strftime("%H:%M")
    from ..services import facial as FAh
    if FAh.enabled(biz):                                       # piel02: a facial visit shows her skin and opens her card
        with db.tx() as conn:
            tags = _piel_tags(conn, biz, [v["id"] for v in board["visits"]], _l(request, biz))
        for v in board["visits"]:
            v["skin"] = tags.get(v["id"])
    return _page(request, ctx, "salon_hoy.html", "salon_hoy", b=board, d=d, pend=pend, kids_on=KS.on(biz), chk=chk,
                 gapm=PRL.gap_minutes(biz) if chk else 60)


@router.post("/salon/cita/{appt_id}")
@_guard
async def cita_state(request: Request, appt_id: UUID):
    ctx = _need(request)
    f = await _form(request)
    from ..services import deals as D
    with db.tx() as conn:
        if f.get("do") == "arrived":
            SA.arrived(conn, ctx["biz"], appt_id)
        elif f.get("do") == "no_show":
            D.set_appointment_status(conn, ctx["biz"]["id"], ctx["actor"], appt_id, "no_show")
        elif f.get("do") == "cancel":
            D.set_appointment_status(conn, ctx["biz"]["id"], ctx["actor"], appt_id, "cancelled")
        if f.get("do") in ("no_show", "cancel"):
            SP4.release_cancelled(conn, ctx["biz"]["id"])        # salon4: her travel time is free again
    return _go(f.get("back") if (f.get("back") or "").startswith("/salon") else "/salon")


# ---------------------------------------------------------------- Agenda
@router.get("/salon/agenda")
@_guard
async def agenda(request: Request):
    ctx = _need(request)
    biz = ctx["biz"]
    d = _day(request.query_params.get("d"), biz)
    view = "week" if request.query_params.get("v") == "week" else "day"
    tz = SA.tz(biz)
    with db.tx() as conn:
        people = SA.team(conn, biz["id"])
        from ..services import booking as BK
        svcs = BK.services(conn, biz["id"], active_only=True)
        sid = request.query_params.get("s") or (str(people[0]["id"]) if people else "")
        if view == "week":
            start = d - timedelta(days=d.weekday())
            st, en = SA._span(biz, start, 7)
            vs = SA.visits(conn, biz, st, en, staff_id=UUID(sid) if sid else None)
            cols = [{"key": (start + timedelta(days=i)).isoformat(), "title": (start + timedelta(days=i)), "day": start + timedelta(days=i)} for i in range(7)]
        else:
            st, en = SA._span(biz, d)
            vs = SA.visits(conn, biz, st, en)
            cols = [{"key": str(p["id"]), "title": p["name"], "color": p["color"]} for p in people] + [{"key": "", "title": None}]
        trial = None                                           # salon4: «Agendar prueba» — the event's client, pre-filled
        tid = request.query_params.get("prueba")
        if tid:
            try:
                ev = conn.execute(select(db.appointments, db.contacts.c.name.label("client"), db.contacts.c.phone.label("phone"))
                                  .select_from(db.appointments.outerjoin(db.contacts, db.contacts.c.id == db.appointments.c.contact_id))
                                  .where(db.appointments.c.business_id == biz["id"], db.appointments.c.id == UUID(tid))).mappings().first()
            except ValueError:
                ev = None
            if ev:
                trial = {"id": str(ev["id"]), "client": ev["client"] or "", "phone": ev["phone"] or "", "title": ev["title"],
                         "when": ev["starts_at"].astimezone(tz).strftime("%d/%m %H:%M")}
        wl = [w for w in SP4.waiting(conn, biz, d) if w["day"] == d]
        sopts = SP4.opts(conn, biz["id"])
    a, b = SA.hours_of(biz, d)
    rows = []
    t = datetime.combine(d, a)
    while t.time() < b:
        rows.append(t.strftime("%H:%M"))
        t += timedelta(minutes=SA.SLOT)
    top = a.hour * 60 + a.minute
    blocks = []
    for v in vs:
        s_, e_ = v["starts_at"].astimezone(tz), v["ends_at"].astimezone(tz)
        col = s_.date().isoformat() if view == "week" else (str(v["staff_id"]) if v["staff_id"] else "")
        blocks.append({**{k: v[k] for k in ("id", "title", "client", "state", "category", "warnings", "skin_pending", "home", "patch",
                                            "needs_trial", "trial_for")},
                       "col": col, "top": (s_.hour * 60 + s_.minute - top) / SA.SLOT, "h": max(1, (e_ - s_).seconds / 60 / SA.SLOT),
                       "hm": s_.strftime("%H:%M"), "staff_id": str(v["staff_id"] or "")})
    homes = [str(s["id"]) for s in svcs if (sopts.get(s["id"]) or {}).get("home")]
    return _page(request, ctx, "salon_agenda.html", "salon_agenda", d=d, view=view, cols=cols, rows=rows, blocks=blocks,
                 people=people, svcs=svcs, sid=sid, trial=trial, wl=wl, homes=homes, prev=(d - timedelta(days=7 if view == "week" else 1)).isoformat(),
                 nxt=(d + timedelta(days=7 if view == "week" else 1)).isoformat(), today=SA.today(biz).isoformat(), kids_on=KS.on(biz))


def _at(biz: dict, day: str, hm: str) -> datetime:
    try:
        return datetime.combine(date.fromisoformat(day), time.fromisoformat(hm), SA.tz(biz))
    except ValueError:
        raise Invalid("fecha u hora · date or time", "start") from None


@router.post("/salon/agenda")
@_guard
async def agenda_post(request: Request):
    ctx = _need(request)
    f = await _form(request)
    biz = ctx["biz"]
    back = f"/salon/agenda?d={f.get('day', '')}" + ("&v=week&s=" + f.get("s", "") if f.get("v") == "week" else "")
    try:
        with db.tx() as conn:
            staff = UUID(f["staff"]) if f.get("staff") else None
            if f.get("do") == "block":
                SA.block_time(conn, biz, ctx["actor"], staff, _at(biz, f["day"], f["hm"]), _at(biz, f["day"], f["until"]), f.get("note", ""))
            elif f.get("do") == "wait":                        # salon4: the waiting list for a day
                SP4.join(conn, biz, ctx["actor"], service_id=UUID(f["service"]), day=f.get("day", ""), name=f.get("name", ""),
                         phone=f.get("phone", ""), staff_id=staff, part=f.get("part", ""))
                _flash(request, "x", "ok", raw=W[_l(request, biz)]["wl_added"])
            elif f.get("do") == "wait_remove":
                SP4.remove(conn, biz, ctx["actor"], UUID(f["id"]))
            else:
                home = f.get("home") == "1"
                if home and not " ".join(f.get("address", "").split()):
                    raise Invalid("Escriba la dirección · Write the address", "address")
                ap = SA.book(conn, biz, ctx["actor"], service_id=UUID(f["service"]), start=_at(biz, f["day"], f["hm"]), staff_id=staff,
                        name=f.get("name", ""), phone=f.get("phone", ""), note=f.get("note", ""),
                        home_address=f.get("address", "") if home else "",
                        travel_minor=_price(f.get("travel", ""), biz["currency"]) if home else None,
                        travel_minutes=(f.get("travel_minutes") or 0) if home else 0,
                        trial_of=UUID(f["trial_of"]) if f.get("trial_of") else None)
                if KS.on(biz) and (f.get("kid") or "").strip():      # kidsalon01: the child this visit is for
                    KS.visit_kid_named(conn, biz, ctx["actor"], ap, f["kid"])
    except (Invalid, NotFound, KeyError, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go(back)


@router.post("/salon/agenda/mover")
@_guard
async def agenda_move(request: Request):
    """Drag and drop: {csrf, id, day, hm, staff} → moved, or the reason it can't be."""
    ctx = _need(request)
    f = await _form(request)
    try:
        with db.tx() as conn:
            SA.move(conn, ctx["biz"], ctx["actor"], UUID(f["id"]), _at(ctx["biz"], f["day"], f["hm"]),
                    UUID(f["staff"]) if f.get("staff") else None)
    except (Invalid, NotFound, KeyError, ValueError) as e:
        return JSONResponse({"ok": False, "error": str(e) if isinstance(e, Invalid) else "no"}, status_code=400)
    return JSONResponse({"ok": True})


# ---------------------------------------------------------------- Caja
@router.get("/salon/caja")
@_guard
async def caja(request: Request):
    ctx = _need(request)
    biz = ctx["biz"]
    cid = request.query_params.get("cita")
    with db.tx() as conn:
        draft = SA.checkout_draft(conn, biz, UUID(cid) if cid else None)
        people = SA.team(conn, biz["id"])
        shelf = [i for i in INV.items(conn, biz["id"]) if i.get("price_minor") is not None]
        from ..services import booking as BK
        svcs = BK.services(conn, biz["id"], active_only=True)
        client, packs = None, []
        if draft["appt"] and draft["appt"]["contact_id"]:
            from ..services import facial as FA
            client = conn.execute(select(db.contacts.c.name).where(db.contacts.c.id == draft["appt"]["contact_id"])).scalar()
            packs = [{"id": str(p["id"]), "name": p["name"], "left": p["left"]} for p in FA.packages_of(conn, biz["id"], draft["appt"]["contact_id"])
                     if p["left"] > 0]
        kid, kcard = None, None
        if KS.on(biz) and draft["appt"]:                         # kidsalon01: the child + the parent's Club Kool card
            kid = KS.visit_kids(conn, biz["id"], [draft["appt"]["id"]]).get(draft["appt"]["id"])
            kcard = KS.card(conn, biz, draft["appt"]["contact_id"])
    with db.tx() as conn:
        from ..services import salonpay as SPx
        d0 = SA.today(biz)
        came = {"online": SPx.online(conn, biz, d0, d0), "mp": SPx.received(conn, biz, d0, d0)}
    from ..services import salonmostrador as MOx
    espera, cutphoto = None, None
    if MOx.on(biz):                                            # counterday01: charging a walk-in from the list; the cut's photo after
        with db.tx() as conn:
            if request.query_params.get("espera"):
                try:
                    espera = conn.execute(select(db.salon_walkins).where(db.salon_walkins.c.business_id == biz["id"],
                                                                         db.salon_walkins.c.id == UUID(request.query_params["espera"]))).mappings().first()
                except ValueError:
                    espera = None
            co_ = request.query_params.get("co")
            if co_:
                try:
                    c_ = conn.execute(select(db.salon_checkouts.c.id, db.salon_checkouts.c.contact_id, db.salon_checkouts.c.created_at).where(
                        db.salon_checkouts.c.business_id == biz["id"], db.salon_checkouts.c.id == UUID(co_))).first()
                except ValueError:
                    c_ = None
                if c_ and c_.contact_id:
                    n_ = conn.execute(select(func.count()).select_from(db.salon_photos).where(
                        db.salon_photos.c.business_id == biz["id"], db.salon_photos.c.contact_id == c_.contact_id,
                        db.salon_photos.c.created_at >= c_.created_at)).scalar()
                    cutphoto = {"co": str(c_.id), "done": bool(n_)}
    rc, walkin, phone_ok, pp, ppqr, ppwa = None, [], False, None, None, ""
    if PRL.on(biz):                                            # payroll01: the receipt of the sale just made; who's next for a walk-in;
        with db.tx() as conn:                                  # pay by phone (her own Mercado Pago) and the payment it waits for
            phone_ok = PRL.can_phone_pay(conn, biz)
            if not draft["appt"]:
                walkin = PRL.walkin_order(conn, biz)
            co = request.query_params.get("co")
            if co:
                rc = _receipt_view(conn, biz, co)
                try:
                    pp = PRL.phone_pay(conn, biz, UUID(co))
                except ValueError:
                    pp = None
        if pp and pp["status"] == "pending" and pp["url"]:
            from markupsafe import Markup
            from urllib.parse import quote
            from .. import qr
            ppqr = Markup(qr.svg(pp["url"]))
            digits = "".join(ch for ch in pp["phone"] if ch.isdigit())
            msg = (f"{biz['name']}: " + ("su total es " if _l(request, biz) == "es" else "your total is ")
                   + money.fmt(pp["sale"]["total_minor"], biz["currency"], locale="es_MX" if _l(request, biz) == "es" else "en_US") + (". Páguelo aquí: " if _l(request, biz) == "es" else ". Pay here: ") + pp["url"])
            ppwa = f"https://wa.me/{digits}?text={quote(msg)}" if digits else ""
    return _page(request, ctx, "salon_caja.html", "salon_caja", draft=draft, people=people, shelf=shelf, svcs=svcs, client=client, came=came,
                 rc=rc, walkin=walkin, phone_ok=phone_ok, pp=pp, ppqr=ppqr, ppwa=ppwa, espera=espera, cutphoto=cutphoto, walk_client=MOx.on(biz),
                 shelf_json=_js([{"id": str(i["id"]), "name": INV.label(i), "price": i["price_minor"], "stock": i.get("stock")} for i in shelf]),
                 svc_json=_js([{"name": s["name"], "price": s["price_minor"]} for s in svcs]),
                 sale=request.query_params.get("venta"), packs=packs, packs_json=_js(packs), kid=kid, kcard=kcard,
                 prize=KS.on(biz) and bool(request.query_params.get("venta")))


@router.post("/salon/caja")
@_guard
async def caja_post(request: Request):
    ctx = _need(request)
    f = await _form(request)
    biz = ctx["biz"]
    kidfree = KS.on(biz) and f.get("kidfree") == "1"
    try:
        data = json.loads(f.get("payload") or "{}")
        contact = None
        wk_id = None
        from ..services import salonmostrador as MOx
        if MOx.on(biz) and not f.get("cita"):                    # counterday01: a walk-in — from the list, or the parent's phone typed
            with db.tx() as conn:
                if f.get("espera"):
                    w = conn.execute(select(db.salon_walkins).where(db.salon_walkins.c.business_id == biz["id"],
                                                                    db.salon_walkins.c.id == UUID(f["espera"]))).mappings().first()
                    if w:
                        wk_id, contact = w["id"], w["contact_id"]
                if not contact and (f.get("cphone") or "").strip():
                    contact = SA.client_for(conn, biz, ctx["actor"], (f.get("cname") or "").strip() or "Cliente", f.get("cphone"))
        if KS.on(biz) and f.get("cita"):
            with db.tx() as conn:
                contact = conn.execute(select(db.appointments.c.contact_id).where(db.appointments.c.business_id == biz["id"],
                                                                               db.appointments.c.id == UUID(f["cita"]))).scalar()
        if kidfree:                                              # kidsalon01: Club Kool free cut — the card must be full and the
            cut = max([int(l.get("unit_minor") or 0) for l in (data.get("lines") or []) if l.get("kind") == "service"] or [0])
            with db.tx() as conn:                                # discount can't be more than the dearest service on the bill
                kc = KS.card(conn, biz, contact)
            if not kc or not kc["free"]:
                raise Invalid("Aún no junta los sellos · Not enough stamps yet", "redeem")
            if int(data.get("discount") or 0) > cut:
                raise Invalid("El corte gratis no puede ser más que el servicio · The free cut can't be more than the service", "redeem")
        from ..services import salonmostrador as MO
        disc = int(data.get("discount") or 0)
        if MO.on(biz) and ctx.get("role") != "owner" and disc > 0 and not kidfree:   # counter01: her discount, up to her cap
            with db.tx() as conn:
                st = MO.staff_of_user(conn, biz["id"], _uid(ctx))
                acc = MO.perms_of(conn, biz["id"], st["id"] if st else None)
            known = sum(int(l.get("unit_minor") or 0) * int(l.get("qty") or 1) for l in (data.get("lines") or []))
            cap = (known * acc["discount_bp"]) // 10_000 if "descuentos" in acc["perms"] else 0
            if disc > cap:
                raise Invalid(W[_l(request, biz)]["ct_disc_cap"], "discount")
        res = SA.charge(biz, ctx["actor"], lines=data.get("lines") or [], tips=data.get("tips") or [], method=f.get("method", "cash"),
                        appt_id=UUID(f["cita"]) if f.get("cita") else None, discount_minor=int(data.get("discount") or 0),
                        cash_given_minor=int(data["cash_given"]) if data.get("cash_given") else None,
                        user_id=(ctx.get("user") or {}).get("id"), gift_code=str(data.get("gift_code") or ""),
                        gift_minor=int(data.get("gift_minor") or 0), contact_id=contact if not f.get("cita") else None)
        if wk_id and res.get("checkout"):
            with db.tx() as conn:
                MOx.walkin_charged(conn, biz, wk_id, res["checkout"]["id"], ctx["actor"])
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e))
        return _go("/salon/caja" + (f"?cita={f['cita']}" if f.get("cita") else ""))
    if PRL.on(biz) and res.get("checkout"):                    # payroll01: the client's receipt is queued (the job sends it)
        with db.tx() as conn:
            PRL.queue_receipt(conn, biz, res["checkout"])
    if KS.on(biz) and contact:
        with db.tx() as conn:
            chk = (res.get("checkout") or {}).get("id")
            if kidfree:
                KS.redeem(conn, biz, contact, chk)
            elif (res.get("sale") or {}).get("total_minor", 1) > 0:
                KS.earn(conn, biz, contact, chk)
    from ..services import pos as POS
    _flash(request, "x", "ok", raw=W[_l(request, biz)]["charged"])
    co = (res.get("checkout") or {}).get("id")
    return _go(f"/salon/caja?venta={POS.url(res['sale'])}" + (f"&co={co}" if co and PRL.on(biz) else ""))


@router.get("/salon/caja/corte")
@_guard
async def corte(request: Request):
    ctx = _need(request, owner=True)
    biz = ctx["biz"]
    d = _day(request.query_params.get("d"), biz)
    with db.tx() as conn:
        c = SA.day_close(conn, biz, d)
        term = PRL.card_check(conn, biz, d) if PRL.on(biz) else None      # payroll01: the terminal's total vs «Tarjeta»
        rcs = PRL.receipts_day(conn, biz, d) if PRL.on(biz) else None
    return _page(request, ctx, "salon_corte.html", "salon_caja", c=c, d=d, term=term, rcs=rcs)


@router.post("/salon/caja/corte")
@_guard
async def corte_post(request: Request):
    ctx = _need(request, owner=True)
    f = await _form(request)
    biz = ctx["biz"]
    from ..services import pos as POS
    d = _day(f.get("d"), biz)
    try:
        with db.tx() as conn:
            close = PRL.close_day if PRL.on(biz) else POS.close_day     # payroll01: cash paid out of the drawer comes off
            close(conn, biz, ctx["actor"], d, float_minor=money.to_minor(f.get("float") or "0", biz["currency"]),
                  counted_minor=money.to_minor(f.get("counted") or "0", biz["currency"]), note=f.get("note", ""))
    except (Invalid, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go(f"/salon/caja/corte?d={d.isoformat()}")


# ---------------------------------------------------------------- salon71: Clientas, fichas, fotos, consentimientos
from fastapi.responses import HTMLResponse, Response   # noqa: E402

from ..services import salonclients as CL   # noqa: E402
from ..services import salonpay as SP   # noqa: E402
from . import _limit, _multi_form   # noqa: E402

W["es"].update({"clientas": "Clientas", "search": "Buscar por nombre o teléfono", "visits_n": "visitas", "last": "Última visita",
                "spent": "Ha gastado", "noshows": "No vino", "never": "Nunca", "profile": "Datos", "birthday": "Cumpleaños",
                "notes": "Notas", "history": "Historial", "warnings": "Alergias y reacciones", "packages": "Paquetes",
                "left": "quedan", "photos": "Fotos antes y después", "upload": "Subir foto", "before": "Antes", "after": "Después",
                "consents": "Consentimientos", "ask_sign": "Pedir firma", "signed": "Firmado", "pending": "Por firmar",
                "link": "Enlace para la clienta", "copy": "Copiar", "upcoming": "Próximas citas", "ficha": "Ficha",
                "no_clients": "Todavía no hay clientas.", "agree": "Leí y acepto", "full_name": "Su nombre completo",
                "sign": "Firmar", "thanks": "Gracias. Su consentimiento quedó firmado.", "print": "Imprimir",
                "c_pestanas": "Pestañas", "c_quimico": "Color / químico", "c_depilacion": "Depilación", "c_facial": "Facial"})
W["en"].update({"clientas": "Clients", "search": "Search by name or phone", "visits_n": "visits", "last": "Last visit",
                "spent": "Spent", "noshows": "No-shows", "never": "Never", "profile": "Details", "birthday": "Birthday",
                "notes": "Notes", "history": "History", "warnings": "Allergies and reactions", "packages": "Packages",
                "left": "left", "photos": "Before and after photos", "upload": "Upload photo", "before": "Before", "after": "After",
                "consents": "Consents", "ask_sign": "Ask to sign", "signed": "Signed", "pending": "To sign",
                "link": "Link for the client", "copy": "Copy", "upcoming": "Upcoming", "ficha": "Card",
                "no_clients": "No clients yet.", "agree": "I have read and agree", "full_name": "Your full name",
                "sign": "Sign", "thanks": "Thank you. Your consent is signed.", "print": "Print",
                "c_pestanas": "Lashes", "c_quimico": "Colour / chemical", "c_depilacion": "Waxing", "c_facial": "Facial"})
_firma_hits: dict = {}


@router.get("/salon/clientas")
@_guard
async def clientas(request: Request):
    ctx = _need(request)
    q = (request.query_params.get("q") or "")[:100]
    with db.tx() as conn:
        rows = CL.find(conn, ctx["biz"]["id"], q)
    return _page(request, ctx, "salon_clientas.html", "salon_clientas", rows=rows, q=q)


@router.get("/salon/clienta/{cid}")
@_guard
async def clienta(request: Request, cid: UUID):
    ctx = _need(request)
    with db.tx() as conn:
        r = CL.record(conn, ctx["biz"], cid)
        tests = SP4.patch_tests(conn, ctx["biz"]["id"], cid)    # salon4: allergy tests
        kids = KS.kids_of(conn, ctx["biz"]["id"], cid) if KS.on(ctx["biz"]) else []
        kcard = KS.card(conn, ctx["biz"], cid) if KS.on(ctx["biz"]) else None
    for k in kids:
        k["age"] = KS.age(k.get("birthday"), SA.today(ctx["biz"]))
    base = str(request.base_url).rstrip("/")
    return _page(request, ctx, "salon_clienta.html", "salon_clientas", r=r, kinds=list(CL.CONSENTS), base=base, tests=tests,
                 today=SA.today(ctx["biz"]).isoformat(), kids_on=KS.on(ctx["biz"]), kids=kids, kcard=kcard)


@router.post("/salon/clienta/{cid}")
@_guard
async def clienta_post(request: Request, cid: UUID):
    ctx = _need(request)
    f = await _form(request)
    try:
        with db.tx() as conn:
            if f.get("do") == "consent":
                CL.ask_consent(conn, ctx["biz"], cid, f.get("kind", ""))
            elif f.get("do") == "kid" and KS.on(ctx["biz"]):     # kidsalon01: a child under this parent
                KS.save_kid(conn, ctx["biz"], ctx["actor"], cid, kid_id=UUID(f["kid_id"]) if f.get("kid_id") else None,
                            name=f.get("kid_name", ""), birthday=f.get("kid_birthday", ""), likes=f.get("kid_likes", ""),
                            sensitivity=f.get("kid_sens", ""), allergies=f.get("kid_allergies", ""))
            elif f.get("do") == "kid_del" and KS.on(ctx["biz"]):
                KS.remove_kid(conn, ctx["biz"], ctx["actor"], cid, UUID(f["kid_id"]))
            elif f.get("do") == "patch":
                SP4.add_patch_test(conn, ctx["biz"], ctx["actor"], cid, done_on=f.get("done_on", ""), result=f.get("result", ""),
                                   product=f.get("product", ""))
            else:
                CL.save_profile(conn, ctx["biz"], ctx["actor"], cid, name=f.get("name", ""), phone=f.get("phone", ""),
                                birthday=f.get("birthday", ""), notes=f.get("notes", ""))
    except Invalid as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go(f"/salon/clienta/{cid}" + ("#pruebas" if f.get("do") == "patch" else "#ninos" if (f.get("do") or "").startswith("kid") else ""))


@router.post("/salon/clienta/{cid}/foto")
@_guard
async def clienta_foto(request: Request, cid: UUID):
    ctx = _need(request)
    f = await _multi_form(request)
    up = f.get("photo")
    raw = await up.read() if hasattr(up, "read") else b""
    try:
        with db.tx() as conn:
            CL.add_photo(conn, ctx["biz"], cid, raw, getattr(up, "content_type", "") or "", str(f.get("label") or ""))
    except Invalid as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go(f"/salon/clienta/{cid}#fotos")


@router.get("/salon/foto/{pid}")
@_guard
async def foto(request: Request, pid: UUID):
    ctx = _need(request)
    with db.tx() as conn:
        data, mime = CL.photo(conn, ctx["biz"]["id"], pid)
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"})


@router.get("/salon/consentimiento/{csid}")
@_guard
async def consent_print(request: Request, csid: UUID):
    """The signed (or pending) consent, printable, for the salon's file."""
    ctx = _need(request)
    with db.tx() as conn:
        c = conn.execute(select(db.salon_consents).where(db.salon_consents.c.business_id == ctx["biz"]["id"],
                                                         db.salon_consents.c.id == csid)).mappings().first()
        if not c:
            raise NotFound("consent")
        who = conn.execute(select(db.contacts.c.name).where(db.contacts.c.id == c["contact_id"])).scalar()
    return _page(request, ctx, "salon_firma.html", "salon_clientas", c=dict(c), who=who, staff=True)


def _pub(request: Request, biz: dict, **kw):
    lang = _l(request, biz)
    return render(request, "salon_firma.html", {"biz": biz, "user": None, "actor": "consent_page", "role": None, "businesses": []},
                  page="salon_firma", T=W[lang], lang=lang, sc=(biz.get("site") or {}).get("color") or "#384443", staff=False, **kw)


@router.get("/salon/firma/{token}")
@_guard
async def firma(request: Request, token: str):
    with db.tx() as conn:
        try:
            c = CL.consent_by_token(conn, token)
        except NotFound:
            return HTMLResponse("Not found", status_code=404)
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == c["business_id"])).mappings().one())
    return _pub(request, biz, c=c, token=token)


@router.post("/salon/firma/{token}")
@_guard
async def firma_post(request: Request, token: str):
    if not _limit(_firma_hits, request, 30):
        return HTMLResponse("Too many tries; try again in an hour.", status_code=429)
    f = await _form(request)
    try:
        with db.tx() as conn:
            CL.sign(conn, token, f.get("name", ""), f.get("agree") == "1", request.client.host if request.client else "")
    except NotFound:
        return HTMLResponse("Not found", status_code=404)
    except Invalid as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go(f"/salon/firma/{token}")


# ---------------------------------------------------------------- salon71: Equipo, Servicios y precios, Productos
W["es"].update({"equipo": "Equipo", "servicios": "Servicios y precios", "productos": "Productos", "pct_services": "% servicios",
                "pct_products": "% productos", "from": "Desde", "to": "Hasta", "owed": "A pagar", "n_services": "Servicios hechos",
                "add_person": "Agregar persona", "remove": "Quitar", "color": "Color", "pay": "Comisiones", "period": "Periodo",
                "minutes": "Minutos", "category": "Categoría", "add_svc": "Agregar servicio", "active": "Activo",
                "ask_price": "vacío = a cotizar", "anyone_does": "cualquiera", "stock": "En existencia", "low_at": "Avisar con",
                "cost": "Costo", "add_item": "Agregar producto", "received": "Llegaron", "damaged": "Se dañaron", "count": "Conteo: hay",
                "gift": "Tarjeta de regalo", "gift_code": "Código", "gift_use": "Monto a usar", "use_pack": "Usar sesión", "pack": "Paquete", "low_warn": "Por acabarse", "do": "Aplicar", "show": "Ver", "name": "Nombre", "search_p": "Buscar producto"})
W["en"].update({"equipo": "Team", "servicios": "Services & prices", "productos": "Products", "pct_services": "% services",
                "pct_products": "% products", "from": "From", "to": "To", "owed": "To pay", "n_services": "Services done",
                "add_person": "Add person", "remove": "Remove", "color": "Colour", "pay": "Commissions", "period": "Period",
                "minutes": "Minutes", "category": "Category", "add_svc": "Add service", "active": "Active",
                "ask_price": "blank = quote", "anyone_does": "anyone", "stock": "In stock", "low_at": "Warn at",
                "cost": "Cost", "add_item": "Add product", "received": "Received", "damaged": "Damaged", "count": "Count: there are",
                "gift": "Gift card", "gift_code": "Code", "gift_use": "Amount to use", "use_pack": "Use a session", "pack": "Package", "low_warn": "Running low", "do": "Apply", "show": "Show", "name": "Name", "search_p": "Search products"})


def _pct(v) -> int:
    try:
        x = round(float(str(v or "0").replace("%", "").replace(",", ".")) * 100)
    except ValueError:
        raise Invalid("Porcentaje · Percent", "pct") from None
    if not 0 <= x <= 10_000:
        raise Invalid("Porcentaje: de 0 a 100 · Percent: 0 to 100", "pct")
    return x


def _price(v: str, cur: str) -> int | None:
    v = (v or "").strip()
    return money.to_minor(v.replace("$", "").replace(",", ""), cur) if v else None


@router.get("/salon/equipo")
@_guard
async def equipo(request: Request):
    ctx = _need(request, owner=True)
    biz = ctx["biz"]
    t = SA.today(biz)
    a, b = _day(request.query_params.get("desde") or t.replace(day=1).isoformat(), biz), _day(request.query_params.get("hasta"), biz)
    if b < a:
        a, b = b, a
    with db.tx() as conn:
        rows = SA.earnings(conn, biz, a, b)
        daily = PRL.daily_of(conn, biz["id"]) if PRL.on(biz) else None   # payroll01: the fixed pay per day worked
    for r in rows:
        r["daily_minor"] = (daily or {}).get(UUID(str(r["id"])))
    from ..services import salonmostrador as MO_
    ct, devs = None, []
    if MO_.on(biz):                                            # counter01: each person's PIN + what she may open; the counter devices
        with db.tx() as conn:
            ct = {str(r["id"]): MO_.perms_of(conn, biz["id"], UUID(str(r["id"]))) for r in rows}
            devs = MO_.devices(conn, biz["id"])
    return _page(request, ctx, "salon_equipo.html", "salon_equipo", rows=rows, a=a, b=b, pay_on=daily is not None, ct=ct, devs=devs,
                 perms=MO_.PERMS)


@router.post("/salon/equipo")
@_guard
async def equipo_post(request: Request):
    ctx = _need(request, owner=True)
    f = await _multi_form(request)                             # counter01: several «perm» boxes
    biz = ctx["biz"]
    try:
        with db.tx() as conn:
            if f.get("do") == "add":
                SA.add_person(conn, biz, ctx["actor"], name=f.get("name", ""), phone=f.get("phone", ""), color=f.get("color", ""),
                              service_bp=_pct(f.get("sv")), product_bp=_pct(f.get("pr")))
            elif f.get("do") == "pay":
                SA.set_pay(conn, biz, UUID(f["id"]), _pct(f.get("sv")), _pct(f.get("pr")))
                if PRL.on(biz) and "daily" in f:
                    PRL.set_daily(conn, biz, ctx["actor"], UUID(f["id"]), _price(str(f.get("daily") or ""), biz["currency"]))
            elif f.get("do") == "remove":
                SA.remove_person(conn, biz, ctx["actor"], UUID(f["id"]))
            elif f.get("do") in ("pin", "access"):                 # counter01
                from ..services import salonmostrador as MO_
                if not MO_.on(biz):
                    raise NotFound("page")
                if f.get("do") == "pin":
                    MO_.set_pin(conn, biz, ctx["actor"], UUID(f["id"]), str(f.get("pin") or ""))
                else:
                    MO_.set_access(conn, biz, ctx["actor"], UUID(f["id"]), f.getlist("perm") if hasattr(f, "getlist") else [],
                                   _pct(f.get("disc") or "0"))
    except (Invalid, NotFound, KeyError, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/salon/equipo")


@router.get("/salon/servicios")
@_guard
async def servicios(request: Request):
    ctx = _need(request, owner=True)
    with db.tx() as conn:
        groups = SA.services_by_category(conn, ctx["biz"]["id"])
        people = SA.team(conn, ctx["biz"]["id"])
    return _page(request, ctx, "salon_servicios.html", "salon_servicios", groups=groups, people=people)


@router.post("/salon/servicios")
@_guard
async def servicios_post(request: Request):
    ctx = _need(request, owner=True)
    form = await request.form()
    f = await _form(request)
    biz = ctx["biz"]
    try:
        with db.tx() as conn:
            SA.save_service(conn, biz, ctx["actor"], UUID(f["id"]) if f.get("id") else None, category=f.get("category", ""),
                            name=f.get("name", ""), minutes=f.get("minutes"), price_minor=_price(f.get("price", ""), biz["currency"]),
                            staff_ids=[UUID(x) for x in form.getlist("staff") if x], active=f.get("active") == "1" or not f.get("id"),
                            flags={k: f.get(k) == "1" for k in SP4.FLAGS})
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/salon/servicios" + (f"#s-{f['id']}" if f.get("id") else ""))


@router.get("/salon/productos")
@_guard
async def productos(request: Request):
    ctx = _need(request)
    q = (request.query_params.get("q") or "")[:60]
    with db.tx() as conn:
        rows = INV.items(conn, ctx["biz"]["id"], q=q, low=request.query_params.get("bajo") == "1")
        low = INV.low(conn, ctx["biz"]["id"])
    return _page(request, ctx, "salon_productos.html", "salon_productos", rows=rows, low=low, q=q)


@router.post("/salon/productos")
@_guard
async def productos_post(request: Request):
    ctx = _need(request, owner=True)
    f = await _form(request)
    biz, cur = ctx["biz"], ctx["biz"]["currency"]
    try:
        with db.tx() as conn:
            if f.get("do") == "add":
                INV.add(conn, biz, ctx["actor"], {"name": f.get("name", ""), "price_minor": _price(f.get("price", ""), cur),
                                                  "cost_minor": _price(f.get("cost", ""), cur), "stock": f.get("stock") or None,
                                                  "low_at": f.get("low_at") or None})
            elif f.get("do") == "edit":
                INV.patch(conn, biz, ctx["actor"], UUID(f["id"]), {"name": f.get("name", ""), "price_minor": _price(f.get("price", ""), cur),
                                                                    "cost_minor": _price(f.get("cost", ""), cur), "low_at": f.get("low_at") or None})
            elif f.get("do") == "stock":
                INV.adjust(conn, biz, ctx["actor"], UUID(f["id"]), f.get("reason", ""), f.get("qty"))
    except (Invalid, NotFound, KeyError, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/salon/productos")


# ---------------------------------------------------------------- salon71: Paquetes y tarjetas de regalo
W["es"].update({"paquetes": "Paquetes y regalos", "sell_pack": "Vender paquete", "sessions": "Sesiones", "sell_gift": "Vender tarjeta de regalo",
                "amount": "Monto", "for_whom": "Para (nombre)", "buyer": "Quién la compra", "balance": "Saldo", "expires": "Vence",
                "active_packs": "Paquetes activos", "cards": "Tarjetas de regalo", "pack_name": "Nombre del paquete", "sold": "Vendido."})
W["en"].update({"paquetes": "Packages & gifts", "sell_pack": "Sell a package", "sessions": "Sessions", "sell_gift": "Sell a gift card",
                "amount": "Amount", "for_whom": "For (name)", "buyer": "Who buys it", "balance": "Balance", "expires": "Expires",
                "active_packs": "Active packages", "cards": "Gift cards", "pack_name": "Package name", "sold": "Sold."})


@router.get("/salon/paquetes")
@_guard
async def paquetes(request: Request):
    ctx = _need(request)
    from ..services import giftcards as GC
    bid = ctx["biz"]["id"]
    with db.tx() as conn:
        P, Cn = db.facial_packages, db.contacts
        packs = [dict(r) for r in conn.execute(select(P, Cn.c.name.label("client"), Cn.c.id.label("cid")).select_from(P.join(Cn, Cn.c.id == P.c.contact_id))
                                               .where(P.c.business_id == bid, P.c.sessions_used < P.c.sessions_total)
                                               .order_by(P.c.created_at.desc()).limit(300)).mappings()]
        cards = [c for c in GC.list_(conn, bid) if c["status"] in ("active", "pending")]
    for c in cards:
        c["pretty"] = GC.pretty(c["code"])
    return _page(request, ctx, "salon_paquetes.html", "salon_paquetes", packs=packs, cards=cards)


@router.post("/salon/paquetes")
@_guard
async def paquetes_post(request: Request):
    ctx = _need(request)
    f = await _form(request)
    biz = ctx["biz"]
    uid = (ctx.get("user") or {}).get("id")
    try:
        if f.get("do") == "gift":
            SA.sell_gift(biz, ctx["actor"], amount_minor=_price(f.get("amount", ""), biz["currency"]) or 0, recipient=f.get("recipient", ""),
                         buyer=f.get("name", ""), phone=f.get("phone", ""), method=f.get("method", "cash"), user_id=uid)
        else:
            SA.sell_package(biz, ctx["actor"], name=f.get("name", ""), phone=f.get("phone", ""), package=f.get("package", ""),
                            sessions=f.get("sessions"), price_minor=_price(f.get("price", ""), biz["currency"]) or 0,
                            method=f.get("method", "cash"), user_id=uid)
        _flash(request, "x", "ok", raw=W[_l(request, biz)]["sold"])
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/salon/paquetes")


# ---------------------------------------------------------------- salon71: Reportes
W["es"].update({"reportes": "Reportes", "collected": "Cobrado", "avg_ticket": "Ticket promedio", "by_day": "Por día", "by_cat": "Por categoría",
                "top_svc": "Servicios más pedidos", "prod_sold": "Productos vendidos", "new_cl": "Clientas nuevas", "ret_cl": "Regresaron",
                "noshow_rate": "No vinieron", "this_month": "Este mes", "last_month": "Mes pasado", "last7": "Últimos 7 días"})
W["en"].update({"reportes": "Reports", "collected": "Collected", "avg_ticket": "Average ticket", "by_day": "By day", "by_cat": "By category",
                "top_svc": "Most booked services", "prod_sold": "Products sold", "new_cl": "New clients", "ret_cl": "Came back",
                "noshow_rate": "No-shows", "this_month": "This month", "last_month": "Last month", "last7": "Last 7 days"})


@router.get("/salon/reportes")
@_guard
async def reportes(request: Request):
    ctx = _need(request, owner=True)
    biz = ctx["biz"]
    t = SA.today(biz)
    a, b = _day(request.query_params.get("desde") or t.replace(day=1).isoformat(), biz), _day(request.query_params.get("hasta"), biz)
    if b < a:
        a, b = b, a
    if (b - a).days > 366:
        a = b - timedelta(days=366)
    with db.tx() as conn:
        r = SA.report(conn, biz, a, b)
    lm_end = t.replace(day=1) - timedelta(days=1)
    quick = [(W[_l(request, biz)]["this_month"], t.replace(day=1), t), (W[_l(request, biz)]["last_month"], lm_end.replace(day=1), lm_end),
             (W[_l(request, biz)]["last7"], t - timedelta(days=6), t)]
    return _page(request, ctx, "salon_reportes.html", "salon_reportes", r=r, a=a, b=b, quick=quick)


# ---------------------------------------------------------------- salon71: WhatsApp, Reseñas, Mi página, Ajustes
W["es"].update({"whatsapp": "WhatsApp", "resenas": "Reseñas", "mipagina": "Mi página", "ajustes": "Ajustes", "needs_you": "Te necesita",
                "reply": "Responder", "send": "Enviar", "no_chats": "Todavía no hay conversaciones. Cuando conecte su WhatsApp, aquí llegan.",
                "ai": "Valeria", "you": "Salón", "window_closed": "Pasaron 24 h desde su último mensaje: WhatsApp solo deja mandar una plantilla aprobada.",
                "nps": "Satisfacción (0–10, 90 días)", "promoters": "Encantadas (9–10)", "detractors": "Molestas (0–6)", "review_link": "Enlace de reseñas en Google",
                "asked": "Pedidas", "clicked": "Abrieron el enlace", "ask_review": "Pedir reseña", "recent_done": "Vinieron hace poco",
                "low_recent": "Calificaron bajo esta semana — llámeles", "website": "Su página", "booking": "Reservar en línea", "menu": "Menú",
                "share": "Compartir", "hours": "Horario", "closed_day": "Cerrado", "logins": "Accesos del equipo", "username": "Usuario",
                "password": "Contraseña (10+)", "set_login": "Dar acceso", "change_pw": "Cambiar contraseña", "no_login": "Sin acceso",
                "my_pw": "Mi contraseña", "current_pw": "Contraseña actual", "new_pw": "Nueva contraseña (10+)", "saved": "Guardado.", "cobros": "Cobros con Mercado Pago", "mp_intro": "Sus clientas pagan el anticipo en su página y por WhatsApp con su propia cuenta de Mercado Pago; el dinero le llega a usted. Lo que cobre con su iPhone también aparece aquí.", "mp_how": "En Mercado Pago: Tu negocio › Configuración › Credenciales de producción › copie el «Access Token».", "mp_token": "Access Token (APP_USR-…)", "mp_secret": "Clave secreta de webhooks (opcional)", "connect": "Conectar", "connected": "Conectado", "disconnect": "Desconectar", "deposit": "Anticipo para apartar", "deposit_help": "Se pide al reservar en su página o por WhatsApp. Vacío = sin anticipo. Una visita de varios servicios paga uno solo.", "deposit_none": "Sin anticipo", "mp_first": "Primero conecte Mercado Pago para que el anticipo se pague en línea.", "dep_paid": "Anticipo pagado en línea", "dep_off": "se descuenta de la cuenta", "online": "En línea (anticipos y enlaces)", "mp_in": "Llegó a su Mercado Pago (iPhone, QR…)", "mp_match": "Compárelo con lo que cobró como «Tarjeta»: no se suma solo al total.", "came_today": "Pagado hoy en Mercado Pago", "k_credit_card": "Crédito", "k_debit_card": "Débito", "k_account_money": "Saldo MP", "k_bank_transfer": "Transferencia", "k_ticket": "Efectivo", "with_online": "incluye en línea",
                "mon": "Lunes", "tue": "Martes", "wed": "Miércoles", "thu": "Jueves", "fri": "Viernes", "sat": "Sábado", "sun": "Domingo",
                "staff_sees": "El equipo ve Hoy, Agenda, Clientas, Caja y Paquetes. Pagos, reportes y ajustes solo la dueña."})
W["en"].update({"whatsapp": "WhatsApp", "resenas": "Reviews", "mipagina": "My page", "ajustes": "Settings", "needs_you": "Needs you",
                "reply": "Reply", "send": "Send", "no_chats": "No conversations yet. Once your WhatsApp is connected, they arrive here.",
                "ai": "Valeria", "you": "Salon", "window_closed": "24 h since her last message: WhatsApp only allows an approved template.",
                "nps": "Satisfaction (0–10, 90 days)", "promoters": "Delighted (9–10)", "detractors": "Unhappy (0–6)", "review_link": "Google review link",
                "asked": "Asked", "clicked": "Opened the link", "ask_review": "Ask for a review", "recent_done": "Came in recently",
                "low_recent": "Scored low this week — call them", "website": "Your page", "booking": "Book online", "menu": "Menu",
                "share": "Share", "hours": "Hours", "closed_day": "Closed", "logins": "Team sign-ins", "username": "Username",
                "password": "Password (10+)", "set_login": "Give access", "change_pw": "Change password", "no_login": "No access",
                "my_pw": "My password", "current_pw": "Current password", "new_pw": "New password (10+)", "saved": "Saved.", "cobros": "Payments with Mercado Pago", "mp_intro": "Clients pay the deposit on your page and on WhatsApp with your own Mercado Pago account; the money goes to you. What you charge with your iPhone shows here too.", "mp_how": "In Mercado Pago: Your business › Settings › Production credentials › copy the «Access Token».", "mp_token": "Access Token (APP_USR-…)", "mp_secret": "Webhook secret key (optional)", "connect": "Connect", "connected": "Connected", "disconnect": "Disconnect", "deposit": "Deposit to hold the time", "deposit_help": "Asked when booking on your page or on WhatsApp. Blank = no deposit. A visit with several services pays one.", "deposit_none": "No deposit", "mp_first": "Connect Mercado Pago first so the deposit is paid online.", "dep_paid": "Deposit paid online", "dep_off": "comes off the bill", "online": "Online (deposits and links)", "mp_in": "Came into your Mercado Pago (iPhone, QR…)", "mp_match": "Match it against what you charged as «Card»: it is not added to the total by itself.", "came_today": "Paid today on Mercado Pago", "k_credit_card": "Credit", "k_debit_card": "Debit", "k_account_money": "MP balance", "k_bank_transfer": "Transfer", "k_ticket": "Cash", "with_online": "includes online",
                "mon": "Monday", "tue": "Tuesday", "wed": "Wednesday", "thu": "Thursday", "fri": "Friday", "sat": "Saturday", "sun": "Sunday",
                "staff_sees": "The team sees Today, Calendar, Clients, Register and Packages. Pay, reports and settings are the owner's."})


@router.get("/salon/whatsapp")
@_guard
async def wa(request: Request):
    ctx = _need(request)
    from ..services import inbox as X
    bid = ctx["biz"]["id"]
    with db.tx() as conn:
        convs = X.conversations(conn, bid, limit=60)
        cur = None
        c = request.query_params.get("c")
        if c:
            cur = X.conversation(conn, bid, UUID(c), limit=200)
            cur["contact"] = conn.execute(select(db.contacts.c.name, db.contacts.c.phone).where(db.contacts.c.id == cur["contact_id"])).mappings().first()
    open_ = bool(cur and cur["last_inbound_at"] and (datetime.now(cur["last_inbound_at"].tzinfo) - cur["last_inbound_at"]).total_seconds() < 86400)
    return _page(request, ctx, "salon_whatsapp.html", "salon_whatsapp", convs=convs, cur=cur, open_=open_)


@router.post("/salon/whatsapp")
@_guard
async def wa_post(request: Request):
    ctx = _need(request)
    f = await _form(request)
    from ..services import Blocked
    from ..services import inbox as X
    cid = f.get("c", "")
    try:
        with db.tx() as conn:
            cv = X.conversation(conn, ctx["biz"]["id"], UUID(cid), limit=1)
        X.send(ctx["biz"], ctx["actor"], contact_id=cv["contact_id"], body=(f.get("body") or "").strip()[:4000],
               channel_account_id=cv["channel_account_id"])
        with db.tx() as conn:
            conn.execute(update(db.conversations).where(db.conversations.c.id == cv["id"]).values(needs_human=False))
    except Blocked as e:
        _flash(request, "x", "warn", raw=str(e))
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "No se pudo enviar · Couldn't send")
    return _go(f"/salon/whatsapp?c={cid}")


@router.get("/salon/resenas")
@_guard
async def resenas(request: Request):
    ctx = _need(request)
    from ..services import nps as NP
    from ..services import reviews as RV
    biz = ctx["biz"]
    since = datetime.combine(SA.today(biz) - timedelta(days=14), time(0), SA.tz(biz))
    with db.tx() as conn:
        nps, st = NP.summary(conn, biz["id"]), RV.stats(conn, biz["id"])
        AP_, C_ = db.appointments, db.contacts
        recent = [dict(r) for r in conn.execute(select(C_.c.id, C_.c.name, func.max(AP_.c.starts_at).label("at")).join(C_, C_.c.id == AP_.c.contact_id)
                                                .where(AP_.c.business_id == biz["id"], AP_.c.status == "done", AP_.c.starts_at >= since)
                                                .group_by(C_.c.id, C_.c.name).order_by(func.max(AP_.c.starts_at).desc()).limit(40)).mappings()]
        for r in recent:
            r["asked"] = RV.recently_asked(conn, biz["id"], r["id"])
    rt = None
    if PRL.on(biz) and ctx.get("role") == "owner":              # payroll01: the clients' 1–5 ⭐ per stylist + every comment
        with db.tx() as conn:
            rt = PRL.ratings(conn, biz, SA.today(biz) - timedelta(days=29), SA.today(biz))
    return _page(request, ctx, "salon_resenas.html", "salon_resenas", nps=nps, st=st, recent=recent, rt=rt)


@router.post("/salon/resenas")
@_guard
async def resenas_post(request: Request):
    f = await _form(request)
    from ..services import Blocked
    from ..services import reviews as RV
    try:
        if f.get("do") == "link":
            ctx = _need(request, owner=True)
            with db.tx() as conn:
                RV.set_url(conn, ctx["biz"]["id"], ctx["actor"], f.get("url", ""))
        else:
            ctx = _need(request)
            RV.ask(ctx["biz"], ctx["actor"], UUID(f["contact"]))
        _flash(request, "x", "ok", raw=W[_l(request, ctx["biz"])]["saved"])
    except Blocked as e:
        _flash(request, "x", "warn", raw=str(e))
    except (Invalid, NotFound, KeyError, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "No se pudo · Couldn't")
    return _go("/salon/resenas")


@router.get("/salon/mi-pagina")
@_guard
async def mipagina(request: Request):
    ctx = _need(request, owner=True)
    biz = ctx["biz"]
    host = biz.get("studio_host")
    base = f"https://{host}" if host else str(request.base_url).rstrip("/")
    links = {"website": base + "/" if host else None, "booking": f"{base}/b/{biz['slug']}" if biz.get("slug") else None,
             "menu": f"{base}/b/{biz['slug']}/menu.json" if biz.get("slug") else None}
    from ..services import booking as BK
    return _page(request, ctx, "salon_mipagina.html", "salon_mipagina", links=links, days=BK.DAYS, hours=biz.get("hours") or {})


@router.post("/salon/mi-pagina")
@_guard
async def mipagina_post(request: Request):
    ctx = _need(request, owner=True)
    f = await _form(request)
    from ..services import booking as BK
    hours = {}
    try:
        for d in BK.DAYS:
            if f.get(f"{d}_on") == "1" and f.get(f"{d}_a") and f.get(f"{d}_b"):
                a, b = f[f"{d}_a"][:5], f[f"{d}_b"][:5]
                if time.fromisoformat(b) <= time.fromisoformat(a):
                    raise Invalid("La hora de cierre va después de la de apertura · Closing comes after opening", "hours")
                hours[d] = [[a, b]]
        with db.tx() as conn:
            BK.save_settings(conn, ctx["biz"], ctx["actor"], hours=hours)
        _flash(request, "x", "ok", raw=W[_l(request, ctx["biz"])]["saved"])
    except (Invalid, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise las horas · Check the hours")
    return _go("/salon/mi-pagina")


@router.get("/salon/ajustes")
@_guard
async def ajustes(request: Request):
    ctx = _need(request, owner=True)
    with db.tx() as conn:
        people = SA.team(conn, ctx["biz"]["id"])
        lg = SA.logins(conn, ctx["biz"]["id"])
        mp, dep = SP.account(conn, ctx["biz"]["id"]), SP.deposit(conn, ctx["biz"]["id"])
    return _page(request, ctx, "salon_ajustes.html", "salon_ajustes", people=people, lg=lg, host=SA.login_host(ctx["biz"]),
                 mp=mp, dep=dep, kids_on=KS.on(ctx["biz"]), kneed=KS.need(ctx["biz"]))


@router.post("/salon/ajustes")
@_guard
async def ajustes_post(request: Request):
    ctx = _need(request, owner=True)
    f = await _form(request)
    from ..services import users as US
    try:
        if f.get("do") == "mp":                                     # salonpay01: her own Mercado Pago
            SP.connect(ctx["biz"], ctx["actor"], f.get("token", ""), f.get("secret", ""))
            _flash(request, "x", "ok", raw="Mercado Pago conectado · Mercado Pago connected")
            return _go("/salon/ajustes#cobros")
        with db.tx() as conn:
            if f.get("do") == "nomp":
                SP.disconnect(conn, ctx["biz"], ctx["actor"])
            elif f.get("do") == "deposit":
                raw = (f.get("deposit") or "").strip()
                SP.set_deposit(conn, ctx["biz"], ctx["actor"], money.to_minor(raw, ctx["biz"]["currency"]) if raw else None)
            elif f.get("do") == "kidcard" and KS.on(ctx["biz"]):     # kidsalon01: stamps for a free cut (0 = off)
                KS.set_need(conn, ctx["biz"], ctx["actor"], f.get("need", "0"))
            elif f.get("do") == "login":
                SA.set_login(conn, ctx["biz"], ctx["actor"], UUID(f["id"]), f.get("username", ""), f.get("password", ""))
            elif f.get("do") == "nologin":
                SA.remove_login(conn, ctx["biz"], ctx["actor"], UUID(f["id"]))
            elif f.get("do") == "mypw":
                me = US.get(conn, ctx["user"]["id"])
                if not US._verify(me["password_hash"], f.get("current", "")):
                    raise Invalid("La contraseña actual no es correcta · Current password is wrong", "current")
                US.set_password(conn, me["id"], f.get("new", ""))
        if f.get("do") == "mypw":
            from . import _sign_in
            _sign_in(request, ctx["user"]["id"], ctx["biz"]["id"])         # keep this browser in; the others end
        _flash(request, "x", "ok", raw=W[_l(request, ctx["biz"])]["saved"])
    except (Invalid, NotFound, KeyError, ValueError, ArithmeticError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/salon/ajustes" + ("#cobros" if f.get("do") in ("mp", "nomp", "deposit") else "#clubkool" if f.get("do") == "kidcard" else ""))


# ---------------------------------------------------------------- Documentos (saldocs01, v0.73.0)
from urllib.parse import quote as _quote   # noqa: E402

from ..services import salondocs as DOC   # noqa: E402

W["es"].update({"documentos": "Documentos", "f_protocolos": "Protocolos", "f_proveedores": "Proveedores y facturas",
                "f_equipo": "Equipo", "f_clientas": "Clientas", "f_otros": "Otros", "doc_add": "Agregar documento",
                "doc_file": "Archivo", "doc_link": "Enlace", "doc_title": "Nombre", "doc_folder": "Carpeta", "doc_who": "Quién lo ve",
                "doc_team": "Todo el equipo", "doc_me": "Solo yo", "doc_upload": "Subir", "doc_open": "Abrir", "doc_dl": "Descargar",
                "doc_edit": "Cambiar", "doc_del": "Borrar", "doc_none": "Todavía no hay documentos aquí.",
                "doc_types": "PDF, Word, Excel, PowerPoint o una foto · hasta 15 MB",
                "doc_intro": "Protocolos, proveedores, reglas del equipo, formatos. «Todo el equipo» lo ve quien tiene usuario; «Solo yo», solo usted.",
                "doc_intro_staff": "Los documentos que la dueña comparte con el equipo.", "doc_del_q": "¿Borrar este documento?"})
W["en"].update({"documentos": "Documents", "f_protocolos": "Protocols", "f_proveedores": "Suppliers & invoices",
                "f_equipo": "Team", "f_clientas": "Clients", "f_otros": "Other", "doc_add": "Add a document",
                "doc_file": "File", "doc_link": "Link", "doc_title": "Name", "doc_folder": "Folder", "doc_who": "Who sees it",
                "doc_team": "Whole team", "doc_me": "Only me", "doc_upload": "Upload", "doc_open": "Open", "doc_dl": "Download",
                "doc_edit": "Change", "doc_del": "Delete", "doc_none": "No documents here yet.",
                "doc_types": "PDF, Word, Excel, PowerPoint or a photo · up to 15 MB",
                "doc_intro": "Protocols, suppliers, team rules, forms. «Whole team» = everyone with a sign-in; «Only me» = just you.",
                "doc_intro_staff": "The documents the owner shares with the team.", "doc_del_q": "Delete this document?"})


@router.get("/salon/documentos")
@_guard
async def documentos(request: Request):
    ctx = _need(request)
    owner = ctx["role"] == "owner"
    with db.tx() as conn:
        docs = DOC.listing(conn, ctx["biz"]["id"], owner)
    by = {f: [d for d in docs if d["folder"] == f] for f in DOC.FOLDERS}
    return _page(request, ctx, "salon_docs.html", "salon_docs", by=by, folders=DOC.FOLDERS, owner=owner, n=len(docs),
                 sz=lambda b: f"{b / 1048576:.1f} MB" if b >= 1048576 else f"{max(1, -(-b // 1024))} KB")


@router.post("/salon/documentos")
@_guard
async def documentos_post(request: Request):
    ctx = _need(request, owner=True)
    f = await _multi_form(request)
    team = f.get("team") == "1"
    try:
        with db.tx() as conn:
            do = f.get("do")
            if do == "file":
                up = f.get("file")
                raw = await up.read(DOC.MAX + 1) if hasattr(up, "read") else b""
                DOC.add_file(conn, ctx["biz"], ctx["actor"], folder=str(f.get("folder", "")), title=str(f.get("title") or ""),
                             team=team, raw=raw, filename=getattr(up, "filename", "") or "")
            elif do == "link":
                DOC.add_link(conn, ctx["biz"], ctx["actor"], folder=str(f.get("folder", "")), title=str(f.get("title") or ""),
                             team=team, url=str(f.get("url") or ""))
            elif do == "edit":
                DOC.edit(conn, ctx["biz"], ctx["actor"], UUID(str(f.get("id"))), folder=str(f.get("folder", "")),
                         title=str(f.get("title") or ""), team=team)
            elif do == "del":
                DOC.remove(conn, ctx["biz"], ctx["actor"], UUID(str(f.get("id"))))
        _flash(request, "x", "ok", raw=W[_l(request, ctx["biz"])]["saved"])
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/salon/documentos" + (f"#f-{f.get('folder')}" if f.get("folder") in DOC.FOLDERS else ""))


@router.get("/salon/documento/{did}")
@_guard
async def documento(request: Request, did: UUID):
    ctx = _need(request)
    with db.tx() as conn:
        d = DOC.get(conn, ctx["biz"]["id"], did, ctx["role"] == "owner")
    if d["url"]:
        return _go(d["url"])
    inline = d["mime"] in DOC.INLINE and request.query_params.get("dl") != "1"
    safe = "".join(c if c.isascii() and (c.isalnum() or c in " ._-") else "_" for c in d["filename"]) or "documento"
    disp = f"{'inline' if inline else 'attachment'}; filename=\"{safe}\"; filename*=UTF-8''{_quote(d['filename'])}"
    return Response(d["data"], media_type=d["mime"], headers={
        "Content-Disposition": disp, "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store",
        **({} if d["mime"] == "application/pdf" else {"Content-Security-Policy": "sandbox"})})   # Chrome won't show a PDF under sandbox


# ---------------------------------------------------------------- salon4 (v0.74): patch test, at her place, trial, waiting list
W["es"].update({"pend": "Pendientes", "pend_patch": "Prueba de alergia", "pend_trial": "Falta la prueba", "pend_wait": "Lista de espera",
                "patch_missing": "Falta la prueba de alergia (48 h antes)", "patch_too_late": "Sin prueba de alergia y ya no da tiempo para 48 h",
                "patch_reaccion": "Reaccionó a una prueba de alergia: revise antes de aplicar", "patch_ok": "Prueba de alergia ✓",
                "needs_trial": "Falta agendar la prueba antes del evento", "book_trial": "Agendar prueba", "is_trial": "Prueba para",
                "home": "A domicilio", "address": "Dirección", "travel": "Traslado (precio)", "travel_min": "Minutos de camino (ida)",
                "wait": "Lista de espera", "wait_add": "Anotar en lista de espera", "part": "Horario", "any_time": "Cualquier hora",
                "morning": "Mañana", "afternoon": "Tarde", "wl_added": "Anotada. Le avisamos en cuanto se abra un lugar ese día.",
                "wl_told": "Avisada", "wl_unreachable": "No se pudo avisar — llámele", "wl_waiting": "Esperando",
                "tests": "Pruebas de alergia", "test_add": "Anotar prueba", "test_date": "Fecha", "test_product": "Producto (tinte, adhesivo…)",
                "res_ok": "Sin reacción", "res_reaccion": "Reaccionó", "map": "Mapa",
                "f_patch": "Pide prueba de alergia 48 h antes", "f_home": "Se puede a domicilio", "f_trial": "Lleva prueba antes (novias, eventos)",
                "nothing_pend": "Nada pendiente.", "result": "Resultado", "trial_short": "Prueba"})
W["en"].update({"pend": "To sort out", "pend_patch": "Patch test", "pend_trial": "Trial missing", "pend_wait": "Waiting list",
                "patch_missing": "Patch test missing (48 h before)", "patch_too_late": "No patch test and no time left for 48 h",
                "patch_reaccion": "Reacted to a patch test: check before applying", "patch_ok": "Patch test ✓",
                "needs_trial": "Book the trial before the event", "book_trial": "Book trial", "is_trial": "Trial for",
                "home": "At her place", "address": "Address", "travel": "Travel (price)", "travel_min": "Travel minutes (one way)",
                "wait": "Waiting list", "wait_add": "Add to waiting list", "part": "Time of day", "any_time": "Any time",
                "morning": "Morning", "afternoon": "Afternoon", "wl_added": "Added. She hears the moment a spot opens that day.",
                "wl_told": "Told", "wl_unreachable": "Couldn't reach her — call her", "wl_waiting": "Waiting",
                "tests": "Patch tests", "test_add": "Add test", "test_date": "Date", "test_product": "Product (dye, glue…)",
                "res_ok": "No reaction", "res_reaccion": "Reacted", "map": "Map",
                "f_patch": "Needs a patch test 48 h before", "f_home": "Can be done at her place", "f_trial": "Needs a trial first (brides, events)",
                "nothing_pend": "Nothing to sort out.", "result": "Result", "trial_short": "Trial"})


@router.post("/b/{slug}/{service_id}/espera")
@_guard
async def espera_public(request: Request, slug: str, service_id: UUID):
    """salon4: a client puts herself on the waiting list for a day, from the salon's booking page."""
    from . import _pub
    ctx, svcs = _pub(request, slug)
    biz = ctx["biz"]
    svc = next((x for x in svcs if x["id"] == service_id), None)
    if not svc or not SA.enabled(biz):
        raise NotFound("service")
    f = await _form(request)
    if f.get("website"):                                       # the bot field
        return _go(f"/b/{slug}/{service_id}")
    try:
        staff = UUID(f["staff"]) if f.get("staff") else None
        with db.tx() as conn:
            row = SP4.join(conn, biz, "booking_page", service_id=service_id, day=f.get("day", ""), name=f.get("name", ""),
                           phone=f.get("phone", ""), staff_id=staff, part=f.get("part", ""))
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
        return _go(f"/b/{slug}/{service_id}#espera")
    return render(request, "book.html", ctx, step="espera", svc=svc, slug=slug, wday=row["day"])


# ---------------------------------------------------------------- kidsalon01 (v0.80.0): a kids' salon — children, diploma, Club Kool
W["es"].update({"kid": "Niño o niña", "kids": "Niños", "kid_name": "Nombre", "kid_birthday": "Nacimiento", "kid_age": "años",
                "kid_likes": "Cómo le gusta su corte", "kid_sens": "Cuidado con… (miedo a la máquina, sensible al ruido…)",
                "kid_allergies": "Alergias", "kid_add": "Agregar niño o niña", "kid_save": "Guardar", "kid_del": "Quitar",
                "kid_del_q": "¿Quitar a este niño o niña?", "kid_none": "Todavía no hay niños en esta familia.",
                "diploma": "Diploma", "diploma_t": "Diploma del primer corte", "print": "Imprimir", "kid_age1": "año",
                "kidcard": "Tarjeta Club Kool", "kidcard_n": "sellos", "kidcard_free": "¡Le toca un corte gratis!",
                "kidcard_use": "Canjear corte gratis", "kidcard_need": "Sellos para un corte gratis (0 = apagada)",
                "kidcard_intro": "Un sello por cada visita pagada, en el celular de la familia. Al juntarlos, la siguiente es gratis.",
                "prize": "🎁 ¡No olvide su premio del cofre del tesoro!", "first_cut": "Primer corte"})
W["en"].update({"kid": "Child", "kids": "Children", "kid_name": "Name", "kid_birthday": "Birthday", "kid_age": "years",
                "kid_likes": "How they like their cut", "kid_sens": "Careful with… (afraid of the clippers, sensitive to noise…)",
                "kid_allergies": "Allergies", "kid_add": "Add a child", "kid_save": "Save", "kid_del": "Remove",
                "kid_del_q": "Remove this child?", "kid_none": "No children in this family yet.",
                "diploma": "Diploma", "diploma_t": "First haircut diploma", "print": "Print", "kid_age1": "year",
                "kidcard": "Club Kool card", "kidcard_n": "stamps", "kidcard_free": "Their next cut is free!",
                "kidcard_use": "Redeem free cut", "kidcard_need": "Stamps for a free cut (0 = off)",
                "kidcard_intro": "One stamp per paid visit, on the family's phone. When they have them all, the next one is free.",
                "prize": "🎁 Don't forget their treasure-chest prize!", "first_cut": "First haircut"})


@router.get("/salon/diploma/{appt_id}")
@_guard
async def diploma(request: Request, appt_id: UUID):
    """kidsalon01: the first-haircut diploma — the child's name, the date, the stylist — to print and hand over."""
    ctx = _need(request)
    if not KS.on(ctx["biz"]):
        raise NotFound("diploma")
    with db.tx() as conn:
        dp = KS.diploma(conn, ctx["biz"], appt_id)
    d = dp["appt"]["starts_at"].astimezone(SA.tz(ctx["biz"])).date()
    MES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]
    dp["date"] = (f"{d.day} de {MES[d.month - 1]} de {d.year}" if _l(request, ctx["biz"]) == "es" else d.strftime("%B %-d, %Y"))
    return _page(request, ctx, "salon_diploma.html", "salon_hoy", dp=dp)


# ---------------------------------------------------------------- redes01: «Redes sociales» — post once, out to all
from ..services import posts as PO          # noqa: E402
from ..services import salonsocial as SOC  # noqa: E402

REDES_AUTO = ("facebook", "instagram")
REDES_HAND = ("whatsapp", "tiktok")
W["es"].update({"redes": "Redes sociales"})
W["en"].update({"redes": "Social media"})
W["es"].update({'rl_title': 'Enlaces de Meta y Google', 'rl_g1': '1 · La dueña le pasa las cuentas', 'rl_access': 'Acceso a la página de Facebook (la dueña lo agrega con control total)', 'rl_igedit': 'Instagram: cambiar contraseña y correo', 'rl_g2': '2 · Su portafolio KOOL KIDZ', 'rl_portfolio': 'Crear el portafolio de negocio', 'rl_pages': 'Agregar la página de Facebook', 'rl_ig': 'Agregar el Instagram', 'rl_sys': 'Usuarios del sistema (sacar el código para «Cuentas»)', 'rl_g3': '3 · Día a día', 'rl_inbox': 'Mensajes de Facebook e Instagram', 'rl_auto': 'Respuestas automáticas', 'rl_planner': 'Calendario de publicaciones de Meta', 'rl_insights': 'Estadísticas', 'rl_g4': '4 · WhatsApp y Google', 'rl_wa': 'WhatsApp Manager (número 999 406 0262)', 'rl_google': 'Ficha de Google Maps', 'rl_book': 'Enlace para el botón «Reservar», la bio de Instagram y los QR:', 'rl_note': 'si Meta abre otro portafolio, elija KOOL KIDZ arriba a la izquierda.'})   # redes03: the links card
W["en"].update({'rl_title': 'Meta and Google links', 'rl_g1': '1 · The owner hands over the accounts', 'rl_access': 'Facebook page access (the owner adds you with full control)', 'rl_igedit': 'Instagram: change password and email', 'rl_g2': '2 · Your KOOL KIDZ portfolio', 'rl_portfolio': 'Create the business portfolio', 'rl_pages': 'Add the Facebook page', 'rl_ig': 'Add the Instagram', 'rl_sys': 'System users (get the code for «Accounts»)', 'rl_g3': '3 · Day to day', 'rl_inbox': 'Facebook and Instagram messages', 'rl_auto': 'Automatic replies', 'rl_planner': "Meta's post calendar", 'rl_insights': 'Insights', 'rl_g4': '4 · WhatsApp and Google', 'rl_wa': 'WhatsApp Manager (number 999 406 0262)', 'rl_google': 'Google Maps listing', 'rl_book': 'Link for the «Book» button, the Instagram bio and the QR codes:', 'rl_note': 'if Meta opens another portfolio, pick KOOL KIDZ at the top left.'})
W["es"].update({'rd_intro': 'Publique una vez y sale en Facebook e Instagram. WhatsApp Estado y TikTok le llegan como recordatorio con el texto listo.', 'rd_accounts': 'Cuentas', 'rd_reperm': 'Falta el permiso para publicar: vuelva a pegar el código.', 'rd_ig_unlinked': 'No está ligado a la página de Facebook', 'rd_not': 'Sin conectar', 'rd_change': 'Cambiar o volver a conectar', 'rd_connect_t': 'Conectar Facebook e Instagram', 'rd_h1': 'En <b>business.facebook.com</b> abra el portafolio <b>KOOL KIDZ</b> (con la página de Facebook y el Instagram ya agregados).', 'rd_h2': 'Configuración del negocio → <b>Usuarios del sistema</b> → agregue uno (Administrador) → <b>Asignar activos</b>: la página de Facebook y el Instagram, control total.', 'rd_h3': '<b>Generar token</b> → caducidad <b>Nunca</b> → permisos:', 'rd_h4': 'Copie el código y péguelo aquí. Encontramos su página y su Instagram solos.', 'rd_token': 'Código de acceso de Meta', 'rd_connect': 'Conectar', 'rd_q_disc': '¿Desconectar Facebook e Instagram?', 'rd_disc': 'Desconectar', 'rd_review': 'Revise y publique', 'rd_rem': '(recordatorio)', 'rd_notrem': '(sin conectar: recordatorio)', 'rd_now': 'Publicar ahora', 'rd_or': 'O programar', 'rd_sched': 'Programar', 'rd_save': 'Guardar', 'rd_new': 'Nueva publicación', 'rd_media': '📷 Fotos (hasta 10) o un video', 'rd_media_h': 'fotos del celular (JPG/PNG) de hasta 25 MB · video MP4/MOV de hasta 100 MB', 'rd_text': 'Texto (o escriba la idea y Valeria lo redacta)', 'rd_ph': 'Ej.: Promo de diciembre: corte + trenza navideña. Aparte su cita en koolkidz.valai.mx/reservar', 'rd_consent': 'Los papás de los niños que salen en las fotos o el video <b>dieron permiso de publicarlas</b>. (Nunca ponga el nombre completo del niño.)', 'rd_write': '✨ Que Valeria lo escriba', 'rd_posts': 'Publicaciones', 'rd_st_sched': 'Programada · ', 'rd_st_draft': 'Borrador', 'rd_st_pub': 'Publicando…', 'rd_photos': ' fotos', 'rd_byyou': ': publíquelo usted', 'rd_you': ' (usted)', 'rd_copied': 'Copiado ✓', 'rd_copy': 'Copiar texto ', 'rd_openwa': 'Abrir WhatsApp', 'rd_posted': 'Ya lo publiqué en ', 'rd_retry': 'Reintentar', 'rd_edit': 'Editar', 'rd_q_cancel': '¿Cancelar esta publicación?', 'rd_cancel': 'Cancelar', 'rd_none': 'Todavía no hay publicaciones.', 'rd_wa': 'WhatsApp Estado'})   # redes02: every word of the screen, in both languages
W["en"].update({'rd_intro': 'Post once and it goes out on Facebook and Instagram. WhatsApp Status and TikTok come to you as a reminder with the words ready.', 'rd_accounts': 'Accounts', 'rd_reperm': 'Posting permission is missing: paste the code again.', 'rd_ig_unlinked': 'Not linked to the Facebook page', 'rd_not': 'Not connected', 'rd_change': 'Change or reconnect', 'rd_connect_t': 'Connect Facebook and Instagram', 'rd_h1': 'On <b>business.facebook.com</b> open the <b>KOOL KIDZ</b> portfolio (with the Facebook page and the Instagram already added).', 'rd_h2': 'Business settings → <b>System users</b> → add one (Admin) → <b>Assign assets</b>: the Facebook page and the Instagram, full control.', 'rd_h3': '<b>Generate token</b> → expiration <b>Never</b> → permissions:', 'rd_h4': 'Copy the code and paste it here. We find your page and your Instagram ourselves.', 'rd_token': 'Meta access code', 'rd_connect': 'Connect', 'rd_q_disc': 'Disconnect Facebook and Instagram?', 'rd_disc': 'Disconnect', 'rd_review': 'Review and publish', 'rd_rem': '(reminder)', 'rd_notrem': '(not connected: reminder)', 'rd_now': 'Publish now', 'rd_or': 'Or schedule', 'rd_sched': 'Schedule', 'rd_save': 'Save', 'rd_new': 'New post', 'rd_media': '📷 Photos (up to 10) or one video', 'rd_media_h': 'phone photos (JPG/PNG) up to 25 MB · MP4/MOV video up to 100 MB', 'rd_text': 'Text (or write the idea and Valeria writes it)', 'rd_ph': 'E.g.: December promo: haircut + Christmas braid. Book at koolkidz.valai.mx/reservar', 'rd_consent': "The parents of the children in the photos or video <b>said yes to posting them</b>. (Never write the child's full name.)", 'rd_write': '✨ Let Valeria write it', 'rd_posts': 'Posts', 'rd_st_sched': 'Scheduled · ', 'rd_st_draft': 'Draft', 'rd_st_pub': 'Publishing…', 'rd_photos': ' photos', 'rd_byyou': ': post it yourself', 'rd_you': ' (you)', 'rd_copied': 'Copied ✓', 'rd_copy': 'Copy text ', 'rd_openwa': 'Open WhatsApp', 'rd_posted': 'I posted it on ', 'rd_retry': 'Try again', 'rd_edit': 'Edit', 'rd_q_cancel': 'Cancel this post?', 'rd_cancel': 'Cancel', 'rd_none': 'No posts yet.', 'rd_wa': 'WhatsApp Status'})


_ES_MSG = {                                  # redes02: the posting engine speaks English; the owner may read Spanish
    "pick at least one network": "Elija al menos una red",
    "Instagram needs a picture: add one, or leave Instagram out": "Instagram necesita una foto: agréguela o quite Instagram",
    "a published post can't be changed here": "Una publicación que ya salió no se cambia aquí",
    "this post is already approved": "Esta publicación ya está aprobada",
    "only a post that failed can be tried again": "Solo se reintenta una publicación que falló",
    "only a scheduled post goes back to draft": "Solo una publicación programada vuelve a borrador",
    "it is already out; remove it on the network itself": "Ya salió; bórrela en la red misma",
    "up to one year ahead": "Hasta un año adelante", "pick a date and time": "Elija fecha y hora",
}


def _bi(lang: str, msg: str) -> str:
    """«Spanish · English» → only the reader's language; the engine's English → Spanish where we know it."""
    msg = str(msg or "")
    if " · " in msg:
        es, en = msg.split(" · ", 1)
        return en if lang == "en" else es
    if lang == "es":
        if msg in _ES_MSG:
            return _ES_MSG[msg]
        m = re.match(r"write the text for (.+)$", msg)
        if m:
            return "Escriba el texto para " + m.group(1)
        m = re.match(r"connect (\w+) first", msg)
        if m:
            return f"Conecte {m.group(1)} primero (Cuentas) o márquelo como recordatorio"
    return msg


def redes_on(biz: dict) -> bool:
    return (biz.get("features") or {}).get("salon_social") is True


def _redes_need(request: Request) -> dict:
    ctx = _need(request, owner=True)
    if not redes_on(ctx["biz"]):
        raise NotFound("page")
    return ctx


def _redes_when(biz: dict, v: str) -> datetime | None:
    v = (v or "").strip()
    if not v:
        return None
    try:
        return datetime.fromisoformat(v).replace(tzinfo=SA.tz(biz))
    except ValueError:
        raise Invalid("Elija fecha y hora · Pick a date and time", "when") from None


def _redes_view(p: dict, now: datetime) -> dict:
    """One post for the list: its media (signed addresses the owner's browser can open) and each network's state."""
    med = p.get("media") or ([{"id": str(p["file_id"]), "type": "image"}] if p.get("file_id") else [])
    nets = []
    for n in p["networks"]:
        r = (p["results"] or {}).get(n) or {}
        if r.get("hand"):
            st = "done" if r.get("done_at") else "hand"
        elif r.get("id"):
            st = "ok"
        elif r.get("error"):
            st = "err"
        else:
            st = "wait"
        nets.append({"net": n, "st": st, "url": r.get("url"), "err": r.get("error"), "text": (p["texts"] or {}).get(n, "")})
    return {**p, "med": [{**m, "url": PO.signed_url(m["id"], now)} for m in med], "nets": nets}


@router.get("/salon/redes")
@_guard
async def redes(request: Request):
    ctx = _redes_need(request)
    biz, now = ctx["biz"], datetime.now(SA.tz(ctx["biz"]))
    with db.tx() as conn:
        accs = {n["network"]: n for n in PO.networks(conn, biz)}
        posts = [_redes_view(p, now) for p in PO.list_(conn, biz["id"], limit=40)]
        edit = None
        pid = request.query_params.get("p")
        if pid:
            try:
                edit = _redes_view(PO.get(conn, biz["id"], UUID(pid)), now)
            except (NotFound, ValueError):
                edit = None
    return _page(request, ctx, "salon_redes.html", "salon_redes", accs=accs, posts=posts, edit=edit, kids=KS.on(biz),
                 auto=REDES_AUTO, hand=REDES_HAND, today=now.strftime("%Y-%m-%dT%H:%M"), tz=SA.tz(biz))


async def _redes_media(request: Request, conn, biz: dict, actor: str, files) -> list[str]:
    files = [u for u in files if hasattr(u, "read") and getattr(u, "filename", "")]
    if len(files) > PO.MAX_PHOTOS:                          # checked before anything is read into memory
        raise Invalid(f"Hasta {PO.MAX_PHOTOS} fotos o un video · Up to {PO.MAX_PHOTOS} photos or one video", "file")
    total, ids = 0, []
    for up in files:
        if not hasattr(up, "read") or not getattr(up, "filename", ""):
            continue
        raw = await up.read(PO.MAX_VIDEO + 1)
        if not raw:
            continue
        total += len(raw)
        if total > PO.MAX_VIDEO + PO.MAX_PHOTOS * 1024 * 1024:   # one video, or 10 phone photos
            raise Invalid("Demasiado grande: un video de hasta 100 MB o hasta 10 fotos · Too big", "file")
        ct = (getattr(up, "content_type", "") or "").lower()
        from ..services import files as FL
        if ct.startswith("video/") or FL._video_ok(raw):
            ids.append(str(PO.save_video(conn, biz, actor, raw, up.filename)["id"]))
        else:
            ids.append(str(PO.save_picture(conn, biz, actor, raw, ct, up.filename)["id"]))
    return ids


@router.post("/salon/redes")
@_guard
async def redes_post(request: Request):
    ctx = _redes_need(request)
    biz, actor = ctx["biz"], ctx["actor"]
    lang = _l(request, biz)

    def say(kind: str, msg: str) -> None:                  # redes02: one language, the reader's
        _flash(request, "x", kind, raw=_bi(lang, msg))
    form = await _multi_form(request)
    do, act = str(form.get("do") or ""), str(form.get("act") or "")
    back = "/salon/redes"
    try:
        if do == "connect":
            from starlette.concurrency import run_in_threadpool
            page = await run_in_threadpool(SOC.find_page, str(form.get("token") or ""))
            with db.tx() as conn:
                got = SOC.connect(conn, biz, actor, page)
            ig = got["instagram"]
            msg = (f"Conectado: Facebook «{got['page']}»" + (f" e Instagram @{ig}" if ig else ", sin Instagram ligado a esa página")
                   + (" — faltan permisos: " + ", ".join(got["missing"]) if got["missing"] else "")
                   + f" · Connected: Facebook «{got['page']}»" + (f" and Instagram @{ig}" if ig else ", no Instagram linked to that page")
                   + (" — missing permissions: " + ", ".join(got["missing"]) if got["missing"] else ""))
            say("ok" if not got["missing"] else "warn", msg)
        elif do == "disconnect":
            with db.tx() as conn:
                SOC.disconnect(conn, biz, actor)
            say("ok", "Cuentas desconectadas · Accounts disconnected")
        elif do in ("new", "edit"):
            nets = [n for n in (*REDES_AUTO, *REDES_HAND) if form.get(f"net_{n}") == "1"]
            if not nets:
                raise Invalid("Elija al menos una red · Pick at least one network", "networks")
            with db.tx() as conn:
                accs = {n["network"]: n for n in PO.networks(conn, biz)}
            hand = [n for n in nets if n in REDES_HAND or not accs.get(n, {}).get("connected")]
            with db.tx() as conn:
                if do == "new":
                    ids = await _redes_media(request, conn, biz, actor, form.getlist("media"))
                    if ids and KS.on(biz) and form.get("consent") != "1":
                        raise Invalid("Confirme que los papás de los niños que salen dieron permiso · Confirm the parents said yes",
                                      "consent")
                    text = str(form.get("text") or "").strip()
                    p = PO.create(conn, biz, actor, idea=text, nets=nets, texts={n: text for n in nets} if text else {},
                                  by_hand=hand, media=ids)
                    if ids and KS.on(biz):
                        from ..services import log
                        log(conn, biz["id"], "redes.consent", actor, p["id"], {"photos": len(ids)})
                else:
                    p = PO.get(conn, biz["id"], UUID(str(form.get("post"))))
                    got = {n: str(form.get(f"text_{n}") or "").strip() for n in nets}
                    any_t = next((t for t in got.values() if t), "") or next((t for t in (p["texts"] or {}).values() if t), "")
                    p = PO.save(conn, biz, actor, p["id"], nets=nets, by_hand=hand,
                                texts={n: got[n] or any_t for n in nets})   # a network ticked now takes the words already there
            pid = p["id"]
            if act == "write":                              # Valeria writes it, the owner reviews before anything goes out
                from starlette.concurrency import run_in_threadpool
                from ..services import ai as AI
                idea = str(form.get("text") or "") or p["idea"] or "una publicación de la semana del salón"
                try:
                    texts = await run_in_threadpool(lambda: PO.draft(biz, actor, kind="idea", idea=idea, nets=[n for n in nets if n in PO.NETWORKS]))
                except AI.AIError:
                    texts = {}
                    say("warn", "Valeria está ocupada; escriba el texto usted · Valeria is busy, write it yourself")
                with db.tx() as conn:
                    full = {n: texts.get(n) or texts.get("instagram") or texts.get("facebook") or "" for n in nets}
                    conn.execute(update(db.posts).where(db.posts.c.id == pid).values(texts={k: v for k, v in full.items() if v},
                                                                                     by_ai=bool(texts)))
                return _go(f"/salon/redes?p={pid}#editar")
            if act == "save":
                say("ok", "Guardado · Saved")
                return _go(f"/salon/redes?p={pid}#editar")
            if act == "schedule":
                when = _redes_when(biz, str(form.get("when") or ""))
                if not when:
                    raise Invalid("Elija fecha y hora · Pick a date and time", "when")
                with db.tx() as conn:
                    PO.approve(conn, biz, actor, pid, when)
                say("ok", "Programada ✓ · Scheduled")
            elif act == "now":
                with db.tx() as conn:
                    q = PO.get(conn, biz["id"], pid)
                video = any(m["type"] == "video" for m in (q.get("media") or []))
                if video:                                   # a reel takes minutes at Instagram: the job publishes it
                    with db.tx() as conn:
                        PO.approve(conn, biz, actor, pid, None)
                    say("ok", "Publicando el video… en 1–5 minutos queda en sus redes · Publishing the video… it shows on your networks in 1–5 minutes")
                else:
                    from starlette.concurrency import run_in_threadpool
                    q = await run_in_threadpool(PO.publish_now, biz, actor, pid)
                    ok = q["status"] == "published"
                    say("ok" if ok else "warn",
                           "¡Publicado! ✓ · Published! ✓" if ok else "Algo no salió: revise abajo y toque «Reintentar» · Something failed, see below")
            else:
                return _go(f"/salon/redes?p={pid}#editar")
        elif do in ("retry", "cancel", "posted"):
            pid = UUID(str(form.get("post")))
            with db.tx() as conn:
                if do == "retry":
                    PO.retry(conn, biz, actor, pid)
                elif do == "cancel":
                    PO.cancel(conn, biz, actor, pid)
                else:
                    PO.posted_by_hand(conn, biz, actor, pid, str(form.get("net") or ""))
            say("ok", {"retry": "Reintentando… · Trying again…", "cancel": "Cancelada · Cancelled",
                                            "posted": "Marcada como publicada ✓ · Marked as posted"}[do])
    except (Invalid, NotFound, ValueError) as e:
        say("warn", str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go(back)


# ---------------------------------------------------------------- payroll01 (v0.82.0): Turnos, Nómina, Gastos, Ganancias + the checks
from ..services import salonpayroll as PRL   # noqa: E402

W["es"].update({"turnos": "Turnos", "nomina": "Nómina", "gastos": "Gastos", "ganancias": "Ganancias",
                "clock_in": "Entrar al turno", "clock_out": "Salir del turno", "on_shift": "En turno desde", "off_shift": "Fuera de turno",
                "no_staff": "Su usuario no está en el equipo: pídale a la dueña que le dé acceso.", "my_week": "Mis turnos esta semana",
                "open_e": "abierto", "forgot": "Olvidó salir", "fix": "Corregir", "reason_req": "Motivo (obligatorio)", "in_at": "Entrada",
                "out_at": "Salida", "void_e": "Anular registro", "add_hours": "Anotar un turno olvidado", "none": "Nada todavía.",
                "p_hours": "Horas", "days_w": "días", "week_of": "Semana del", "prev_w": "Semana anterior", "next_w": "Semana siguiente",
                "days_worked": "Días", "per_day": "Por día", "services_rung": "Servicios cobrados", "commission_sv": "Comisión (solo servicios)",
                "advances": "Adelantos", "gross": "Total ganado", "p_net": "A pagar", "approve": "Aprobar", "approved": "Aprobada",
                "reopen": "Reabrir", "paid_lbl": "Pagada", "mark_paid": "Marcar pagada", "paid_how": "¿Cómo se pagó?",
                "from_drawer": "Salió de la caja (efectivo)", "days_change": "Días a pagar (si cambia, escriba el motivo)",
                "clocked_d": "marcó entrada", "draft": "Por aprobar", "give_adv": "Dar adelanto", "p_amount": "Monto", "note_o": "Nota (opcional)",
                "void_adv": "Anular", "nomina_help": "Días con entrada marcada × sueldo por día + su comisión sobre los servicios que se cobraron en Caja + propinas − adelantos. Lo que no se cobró en Caja no cuenta.",
                "p_history": "Nóminas anteriores", "daily_pay": "Sueldo por día", "add_exp": "Anotar gasto", "p_category": "Categoría",
                "what": "¿Qué fue?", "receipt_ph": "Foto del recibo (opcional)", "pay_how": "¿Cómo se pagó?", "drawer": "Lo saqué de la caja (efectivo)",
                "c_stock": "Insumos (shampoo, tintes, ligas)", "c_supplies": "Material (capas, toallas, desechables)", "c_rent": "Renta",
                "c_staff": "Sueldos y adelantos", "c_utilities": "Luz, agua, internet", "c_marketing": "Publicidad", "c_transport": "Transporte",
                "c_fees": "Comisiones (terminal, banco)", "c_taxes": "Impuestos", "c_other": "Otros", "today_exp": "Gastos de hoy", "month_exp": "Gastos del mes",
                "void_why": "Motivo para anular", "voided": "anulado", "sales_lbl": "Ventas (caja)", "online_lbl": "Anticipos en línea",
                "other_in": "Otros ingresos", "expenses": "Gastos", "profit": "Ganancia", "p_bycat": "Gastos por categoría",
                "owed_lbl": "Nóminas aprobadas sin pagar", "cash_diffs": "Diferencias de caja", "card_gaps": "Diferencias de terminal",
                "this_week": "Esta semana", "this_month": "Este mes", "last_month": "Mes pasado", "last7": "Últimos 7 días",
                "profit_help": "Ventas cobradas en Caja + anticipos en línea − todos los gastos (sueldos pagados, adelantos, renta, insumos…). Para su contador; no es un cálculo de impuestos.",
                "terminal": "Terminal (Clip)", "terminal_total": "Total que dice la terminal hoy", "register_card": "Caja dice «Tarjeta»",
                "gap": "Diferencia", "save_term": "Guardar", "term_ok": "Cuadra ✓", "term_help": "Abra su app de Clip, copie el total cobrado del día y anótelo aquí.",
                "uncharged": "Citas sin cobrar", "u_done": "marcada terminada sin cobrar", "u_here": "llegó y no se ha cobrado",
                "marked_off": "Marcadas «no vino» o canceladas hoy", "marked_by": "marcó", "next_walkin": "Siguiente sin cita",
                "walkin_n": "sin cita hoy", "busy": "ocupada", "not_clocked": "nadie ha marcado entrada",
                "rc_sent": "El recibo le llega al cliente por su canal.", "rc_none": "No hay canal para mandarle el recibo: mándelo por WhatsApp desde su teléfono.",
                "rc_wa": "Mandar recibo por WhatsApp", "rc_noclient": "Venta sin cliente: no se manda recibo.",
                "receipts_lbl": "Recibos de hoy", "rc_of": "de", "rc_reached": "llegaron",
                "rt_title": "¿Cómo nos fue?", "rt_pick": "Toque las estrellas (1 a 5)", "rt_comment": "¿Algo que quiera decirnos? (opcional)",
                "rt_send": "Enviar", "rt_thanks": "¡Gracias por calificarnos!", "rt_with": "con", "rt_google_ask": "¿Nos ayuda con una reseña en Google? Le toma un minuto.",
                "rt_google": "Déjenos una reseña en Google", "rt_box": "Calificaciones de clientes (30 días)", "rt_avg": "Promedio",
                "rt_n": "calificaciones", "rt_asked": "recibos con enlace", "rt_gclick": "fueron a Google", "rt_none": "Todavía no hay calificaciones.",
                "pp_link": "Pago con el celular", "link_help": "El cliente paga desde su teléfono con su Mercado Pago; el dinero le llega a la dueña, nadie lo toca.",
                "link_wait": "Esperando el pago del cliente", "link_scan": "Que lo escanee con la cámara de su teléfono.", "link_wa": "Mandar enlace de pago por WhatsApp",
                "link_waiting": "Esperando… se marca pagado solo.", "link_paid": "Pagado desde el celular. Recibo listo.",
                "unpaid_ph": "Cobros por celular sin pagar", "cancel_pp": "Cancelar este cobro", "cancel_why": "Motivo (pagó de otra forma, se fue…)",
                "prod_t": "Turno contra cobros", "prod_h": "en turno", "prod_n": "servicios", "prod_busy": "ocupada",
                "prod_help": "Ocupada = minutos de los servicios cobrados ÷ minutos en turno. 🚩 = menos de la mitad que la más ocupada del día.",
                "gaps": "Banderas rojas: tiempo en turno sin cobrar", "gap_now": "sigue", "gap_others": "el resto cobró", "gap_help": "Más de {m} min sin cobrar mientras está en turno. Compárelo con su cámara."})
W["en"].update({"turnos": "Shifts", "nomina": "Payroll", "gastos": "Expenses", "ganancias": "Profit",
                "clock_in": "Clock in", "clock_out": "Clock out", "on_shift": "On shift since", "off_shift": "Off shift",
                "no_staff": "Your sign-in isn't on the team: ask the owner to give you access.", "my_week": "My shifts this week",
                "open_e": "open", "forgot": "Forgot to clock out", "fix": "Fix", "reason_req": "Reason (required)", "in_at": "In",
                "out_at": "Out", "void_e": "Void entry", "add_hours": "Add a forgotten shift", "none": "Nothing yet.",
                "p_hours": "Hours", "days_w": "days", "week_of": "Week of", "prev_w": "Previous week", "next_w": "Next week",
                "days_worked": "Days", "per_day": "Per day", "services_rung": "Services charged", "commission_sv": "Commission (services only)",
                "advances": "Advances", "gross": "Total earned", "p_net": "To pay", "approve": "Approve", "approved": "Approved",
                "reopen": "Reopen", "paid_lbl": "Paid", "mark_paid": "Mark paid", "paid_how": "How was it paid?",
                "from_drawer": "Came out of the drawer (cash)", "days_change": "Days to pay (if you change it, write the reason)",
                "clocked_d": "clocked in", "draft": "To approve", "give_adv": "Give an advance", "p_amount": "Amount", "note_o": "Note (optional)",
                "void_adv": "Void", "nomina_help": "Days clocked in × daily pay + her commission on the services charged at the Register + tips − advances. What wasn't charged at the Register doesn't count.",
                "p_history": "Past payrolls", "daily_pay": "Daily pay", "add_exp": "Add expense", "p_category": "Category",
                "what": "What was it?", "receipt_ph": "Receipt photo (optional)", "pay_how": "How was it paid?", "drawer": "Taken from the drawer (cash)",
                "c_stock": "Supplies (shampoo, dye, hair ties)", "c_supplies": "Materials (capes, towels, disposables)", "c_rent": "Rent",
                "c_staff": "Wages and advances", "c_utilities": "Power, water, internet", "c_marketing": "Advertising", "c_transport": "Transport",
                "c_fees": "Fees (terminal, bank)", "c_taxes": "Taxes", "c_other": "Other", "today_exp": "Today's expenses", "month_exp": "This month's expenses",
                "void_why": "Reason to void", "voided": "voided", "sales_lbl": "Sales (register)", "online_lbl": "Online deposits",
                "other_in": "Other income", "expenses": "Expenses", "profit": "Profit", "p_bycat": "Expenses by category",
                "owed_lbl": "Approved payrolls not yet paid", "cash_diffs": "Drawer differences", "card_gaps": "Terminal differences",
                "this_week": "This week", "this_month": "This month", "last_month": "Last month", "last7": "Last 7 days",
                "profit_help": "Sales charged at the Register + online deposits − every expense (wages paid, advances, rent, supplies…). For your accountant; not a tax calculation.",
                "terminal": "Terminal (Clip)", "terminal_total": "Total the terminal shows today", "register_card": "Register says «Card»",
                "gap": "Difference", "save_term": "Save", "term_ok": "Matches ✓", "term_help": "Open your Clip app, copy the day's charged total and write it here.",
                "uncharged": "Visits not charged", "u_done": "marked done, not charged", "u_here": "arrived and not charged yet",
                "marked_off": "Marked «no-show» or cancelled today", "marked_by": "marked by", "next_walkin": "Next walk-in",
                "walkin_n": "walk-ins today", "busy": "busy", "not_clocked": "nobody has clocked in",
                "rc_sent": "The receipt goes to the client on their channel.", "rc_none": "No channel to send the receipt: send it by WhatsApp from your phone.",
                "rc_wa": "Send receipt by WhatsApp", "rc_noclient": "Sale with no client: no receipt is sent.",
                "receipts_lbl": "Today's receipts", "rc_of": "of", "rc_reached": "delivered",
                "rt_title": "How did we do?", "rt_pick": "Tap the stars (1 to 5)", "rt_comment": "Anything you'd like to tell us? (optional)",
                "rt_send": "Send", "rt_thanks": "Thank you for rating us!", "rt_with": "with", "rt_google_ask": "Would you help us with a Google review? It takes a minute.",
                "rt_google": "Leave us a Google review", "rt_box": "Client ratings (30 days)", "rt_avg": "Average",
                "rt_n": "ratings", "rt_asked": "receipts with the link", "rt_gclick": "went to Google", "rt_none": "No ratings yet.",
                "pp_link": "Pay by phone", "link_help": "The client pays from their phone with Mercado Pago; the money goes to the owner, nobody handles it.",
                "link_wait": "Waiting for the client's payment", "link_scan": "Have them scan it with their phone's camera.", "link_wa": "Send pay link by WhatsApp",
                "link_waiting": "Waiting… it marks itself paid.", "link_paid": "Paid by phone. Receipt ready.",
                "unpaid_ph": "Phone payments not paid", "cancel_pp": "Cancel this charge", "cancel_why": "Reason (paid another way, left…)",
                "prod_t": "Shift vs sales", "prod_h": "on shift", "prod_n": "services", "prod_busy": "busy",
                "prod_help": "Busy = minutes of the services charged ÷ minutes on shift. 🚩 = less than half of the busiest person that day.",
                "gaps": "Red flags: on shift with no sale", "gap_now": "ongoing", "gap_others": "the rest rang", "gap_help": "Over {m} min with no sale while clocked in. Check it against your camera."})


def _pr_need(request: Request, owner: bool = False) -> dict:
    ctx = _need(request, owner=owner)
    if not PRL.on(ctx["biz"]):
        raise NotFound("page")
    return ctx


def _uid(ctx: dict):
    return (ctx.get("user") or {}).get("id")


def _local(biz: dict):
    tz = SA.tz(biz)
    return lambda t: t.astimezone(tz) if t else None


def _turnos_need(request: Request, owner: bool = False) -> dict:
    """Turnos is on with the payroll (payroll01) or the counter (counter01)."""
    from ..services import salonmostrador as MO
    ctx = _need(request, owner=owner)
    if not (PRL.on(ctx["biz"]) or MO.on(ctx["biz"])):
        raise NotFound("page")
    return ctx


@router.get("/salon/turnos")
@_guard
async def turnos(request: Request):
    from ..services import salonmostrador as MO
    from ..services import staff as SF
    ctx = _turnos_need(request)
    biz = ctx["biz"]
    owner = ctx.get("role") == "owner"
    d = SA.today(biz)
    start = PRL.monday(d)
    with db.tx() as conn:
        me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
        cur = SF.open_entry(conn, biz["id"], me["id"]) if me else None
        mine = SF.entries(conn, biz, start, d, staff_id=me["id"]) if me else []
        sh = PRL.shifts(conn, biz, start, d) if owner else None
        people = SF.members(conn, biz["id"]) if owner else []
        pics = MO.photos_for(conn, biz["id"], [e["id"] for e in sh["entries"]]) if (owner and sh and MO.on(biz)) else {}
        brk = MO.open_break(conn, biz["id"], me["id"]) if (me and MO.on(biz)) else None
    for e in mine:
        e["minutes"] = SF.minutes(e)
    return _page(request, ctx, "salon_turnos.html", "salon_turnos", me=me, cur=cur, mine=mine, sh=sh, people=people, owner=owner,
                 local=_local(biz), photo_on=MO.on(biz), pics=pics, brk=brk)


@router.post("/salon/turnos/{what}")
@_guard
async def turnos_post(request: Request, what: str):
    from ..services import salonmostrador as MO
    from ..services import staff as SF
    ctx = _turnos_need(request, owner=what != "clock")
    f = await _multi_form(request)
    biz = ctx["biz"]
    try:
        raw = b""
        if what == "clock" and MO.on(biz):                     # counter01: a photo every time she clocks in or out
            up = f.get("photo")
            raw = await up.read() if hasattr(up, "read") else b""
            if not raw:
                raise Invalid(W[_l(request, biz)]["ct_need_photo"], "photo")
        with db.tx() as conn:
            if what == "clock":
                me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
                if not me:
                    raise Invalid(W[_l(request, biz)]["no_staff"], "staff")
                e = SF.clock(conn, biz, ctx["actor"], me["id"])
                if e.get("out_at") and MO.on(biz):                   # counterday01: going home ends a «pausa»
                    MO.close_breaks(conn, biz["id"], me["id"])
                if raw:
                    MO.save_photo(conn, biz, e["id"], "out" if e.get("out_at") else "in", raw)
            elif what == "fix":
                SF.fix_entry(conn, biz, ctx["actor"], UUID(str(f.get("id"))), in_at=f.get("in_at") or None, out_at=f.get("out_at") or None,
                             void=f.get("void") == "1", note=str(f.get("note") or ""))
            elif what == "add":
                SF.add_entry(conn, biz, ctx["actor"], UUID(str(f.get("staff"))), f.get("in_at"), f.get("out_at"), str(f.get("note") or ""))
            else:
                raise NotFound("page")
    except (Invalid, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/salon/turnos")


@router.get("/salon/nomina")
@_guard
async def nomina(request: Request):
    ctx = _pr_need(request, owner=True)
    biz = ctx["biz"]
    ws = PRL.monday(_day(request.query_params.get("semana"), biz))
    with db.tx() as conn:
        rows = PRL.sheet(conn, biz, ws)
        hist = PRL.history(conn, biz)
    this = PRL.monday(SA.today(biz))
    return _page(request, ctx, "salon_nomina.html", "salon_nomina", rows=rows, ws=ws, we=ws + timedelta(days=6), hist=hist,
                 prev=ws - timedelta(days=7), nxt=ws + timedelta(days=7) if ws < this else None, future=ws > this)


@router.post("/salon/nomina")
@_guard
async def nomina_post(request: Request):
    ctx = _pr_need(request, owner=True)
    f = await _form(request)
    biz = ctx["biz"]
    ws = PRL.monday(_day(f.get("semana"), biz))
    try:
        with db.tx() as conn:
            do = f.get("do")
            if do == "approve":
                days = f.get("days")
                PRL.approve(conn, biz, ctx["actor"], UUID(f["staff"]), ws, int(days) if str(days or "").strip() else None, f.get("reason", ""))
            elif do == "reopen":
                PRL.reopen(conn, biz, ctx["actor"], UUID(f["id"]))
            elif do == "paid":
                PRL.mark_paid(conn, biz, ctx["actor"], UUID(f["id"]), f.get("how", "cash"), from_drawer=f.get("drawer") == "1")
            elif do == "advance":
                PRL.add_advance(conn, biz, ctx["actor"], UUID(f["staff"]), money.to_minor(str(f.get("amount") or "0").replace("$", "").replace(",", ""),
                                                                                         biz["currency"]), f.get("note", ""), from_drawer=f.get("drawer") == "1")
            elif do == "void_advance":
                PRL.void_advance(conn, biz, ctx["actor"], UUID(f["id"]), f.get("why", ""))
            else:
                raise NotFound("page")
    except (Invalid, NotFound, KeyError, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go(f"/salon/nomina?semana={ws.isoformat()}")


@router.get("/salon/gastos")
@_guard
async def gastos(request: Request):
    from ..services import cafe as CF
    ctx = _pr_need(request)
    biz = ctx["biz"]
    owner = ctx.get("role") == "owner"
    d = SA.today(biz)
    with db.tx() as conn:
        rows = CF.expenses(conn, biz, d.replace(day=1) if owner else d, d)
    live = [r for r in rows if not r["voided_at"] and r["currency"] == biz["currency"]]
    return _page(request, ctx, "salon_gastos.html", "salon_gastos", rows=rows, owner=owner, cats=CF.EXP_CATS, d=d,
                 today_minor=sum(r["amount_minor"] for r in live if r["on_date"] == d), month_minor=sum(r["amount_minor"] for r in live))


@router.post("/salon/gastos")
@_guard
async def gastos_post(request: Request):
    from ..services import cafe as CF
    ctx = _pr_need(request)
    f = await _multi_form(request)
    up = f.get("receipt")
    raw = await up.read() if hasattr(up, "read") else b""
    try:
        with db.tx() as conn:
            CF.add_expense(conn, ctx["biz"], ctx["actor"], {k: f.get(k) for k in ("category", "amount", "description", "pay", "drawer")},
                           receipt=raw or None, mime=getattr(up, "content_type", "") or "")
        _flash(request, "x", "ok", raw=W[_l(request, ctx["biz"])]["saved"])
    except Invalid as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go("/salon/gastos")


@router.post("/salon/gastos/{eid}/anular")
@_guard
async def gasto_anular(request: Request, eid: UUID):
    from ..services import books as BK
    ctx = _pr_need(request, owner=True)
    f = await _form(request)
    try:
        with db.tx() as conn:
            if conn.execute(select(PRL.AD.c.id).where(PRL.AD.c.book_entry_id == eid)).first() or \
               conn.execute(select(PRL.PR.c.id).where(PRL.PR.c.book_entry_id == eid)).first():
                raise Invalid("Ese gasto es de la Nómina: anúlelo allí · That one belongs to Payroll: void it there", "entry")
            BK.void(conn, ctx["biz"], ctx["actor"], eid, str(f.get("why") or ""))
    except (Invalid, NotFound) as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go("/salon/gastos")


@router.get("/salon/gasto/{eid}/foto")
@_guard
async def gasto_foto(request: Request, eid: UUID):
    from ..services import books as BK
    from ..services import files as FL
    ctx = _pr_need(request)
    with db.tx() as conn:
        e = BK.entry(conn, ctx["biz"]["id"], eid)
        if not e["file_id"]:
            raise NotFound("photo")
        data, mime = FL.content(conn, ctx["biz"]["id"], e["file_id"])
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=600", "X-Content-Type-Options": "nosniff"})


@router.get("/salon/ganancias")
@_guard
async def ganancias(request: Request):
    ctx = _pr_need(request, owner=True)
    biz = ctx["biz"]
    t = SA.today(biz)
    a, b = _day(request.query_params.get("desde") or t.replace(day=1).isoformat(), biz), _day(request.query_params.get("hasta"), biz)
    if b < a:
        a, b = b, a
    if (b - a).days > 366:
        a = b - timedelta(days=366)
    with db.tx() as conn:
        p = PRL.profit(conn, biz, a, b)
    lm_end = t.replace(day=1) - timedelta(days=1)
    T = W[_l(request, biz)]
    quick = [(T["this_week"], PRL.monday(t), t), (T["this_month"], t.replace(day=1), t), (T["last_month"], lm_end.replace(day=1), lm_end)]
    return _page(request, ctx, "salon_ganancias.html", "salon_ganancias", p=p, a=a, b=b, quick=quick)


@router.post("/salon/caja/terminal")
@_guard
async def terminal_post(request: Request):
    ctx = _pr_need(request, owner=True)
    f = await _form(request)
    biz = ctx["biz"]
    d = _day(f.get("d"), biz)
    try:
        with db.tx() as conn:
            PRL.set_card(conn, biz, ctx["actor"], d, money.to_minor(str(f.get("terminal") or "").replace("$", "").replace(",", "") or "x",
                                                                   biz["currency"]), f.get("note", ""))
    except (Invalid, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise el monto · Check the amount")
    return _go(f"/salon/caja/corte?d={d.isoformat()}")


def _receipt_view(conn, biz: dict, co: str) -> dict | None:
    """payroll01: after a sale — is a receipt going to the client, and a WhatsApp tap with it when no channel can send it."""
    from urllib.parse import quote
    try:
        cid = UUID(co)
    except ValueError:
        return None
    r = conn.execute(select(PRL.RC).where(PRL.RC.c.business_id == biz["id"], PRL.RC.c.checkout_id == cid)).mappings().first()
    chk = conn.execute(select(db.salon_checkouts).where(db.salon_checkouts.c.business_id == biz["id"], db.salon_checkouts.c.id == cid)).mappings().first()
    if not r or not chk or not chk["sale_id"]:
        return None
    if not r["contact_id"]:
        return {"state": "noclient"}
    from ..services import owner as OW
    phone = conn.execute(select(db.contacts.c.phone).where(db.contacts.c.id == r["contact_id"])).scalar() or ""
    has_ch = bool(conn.execute(select(db.channel_accounts.c.id).where(db.channel_accounts.c.business_id == biz["id"],
                                                                     db.channel_accounts.c.active.is_(True)).limit(1)).first())
    sale = dict(conn.execute(select(db.pos_sales).where(db.pos_sales.c.id == chk["sale_id"])).mappings().one())
    digits = "".join(ch for ch in phone if ch.isdigit())
    wa = f"https://wa.me/{digits}?text={quote(PRL.receipt_text(conn, biz, dict(chk), sale, OW.lang_of(biz)))}" if digits else ""
    going = r["status"] == "sent" or (has_ch and r["status"] in ("pending", "sending"))
    return {"state": "sent" if going else "none", "wa": "" if r["status"] == "sent" else wa}


# ---------------------------------------------------------------- payroll01: «¿Cómo nos fue?» — the client's 1–5 ⭐ (public link on the receipt)
_rate_hits: dict = {}


def _rate_page(request: Request, biz: dict, **kw):
    lang = _l(request, biz)
    return render(request, "salon_calificar.html", {"biz": biz, "user": None, "actor": "rating_page", "role": None, "businesses": []},
                  page="salon_calificar", T=W[lang], lang=lang, sc=(biz.get("site") or {}).get("color") or "#384443", **kw)


@router.get("/calificar/{token}")
@_guard
async def calificar(request: Request, token: str):
    with db.tx() as conn:
        try:
            r, biz = PRL.rating_by_token(conn, token)
        except NotFound:
            return HTMLResponse("Not found", status_code=404)
        v = PRL.rating_view(conn, r, biz)
    return _rate_page(request, biz, v=v, token=token, done=r["stars"], google=bool((biz.get("review_url") or "").startswith("https://")))


@router.post("/calificar/{token}")
@_guard
async def calificar_post(request: Request, token: str):
    if not _limit(_rate_hits, request, 30):
        return HTMLResponse("Too many tries; try again in an hour.", status_code=429)
    f = await _form(request)
    with db.tx() as conn:
        try:
            r, biz = PRL.rating_by_token(conn, token)
        except NotFound:
            return HTMLResponse("Not found", status_code=404)
    try:
        with db.tx() as conn:
            PRL.rate(conn, token, f.get("stars"), str(f.get("comment") or ""))
    except Invalid as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go(f"/calificar/{token}")


@router.get("/calificar/{token}/google")
@_guard
async def calificar_google(request: Request, token: str):
    with db.tx() as conn:
        try:
            url = PRL.google_link(conn, token)
        except NotFound:
            return HTMLResponse("Not found", status_code=404)
    from fastapi.responses import RedirectResponse
    return RedirectResponse(url, status_code=302) if url else _go(f"/calificar/{token}")


# ---------------------------------------------------------------- payroll01: pay by phone — the waiting payment's status; the owner cancels one
@router.get("/salon/caja/pago/{co}")
@_guard
async def pago_estado(request: Request, co: UUID):
    ctx = _pr_need(request)
    with db.tx() as conn:
        p = PRL.phone_pay(conn, ctx["biz"], co)
    return JSONResponse({"status": p["status"] if p else "none"}, headers={"Cache-Control": "no-store"})


@router.post("/salon/caja/pago/{co}/cancelar")
@_guard
async def pago_cancelar(request: Request, co: UUID):
    ctx = _pr_need(request, owner=True)
    f = await _form(request)
    try:
        with db.tx() as conn:
            PRL.cancel_phone_pay(conn, ctx["biz"], ctx["actor"], co, str(f.get("why") or ""))
    except (Invalid, NotFound) as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go("/salon")


# ---------------------------------------------------------------- counter01 (v0.83.0): the counter («Mostrador») on a shared iPad
from ..services import salonmostrador as MO   # noqa: E402

W["es"].update({"midia": "Mi día", "mostrador": "Mostrador", "ct_who": "¿Quién eres?", "ct_pin": "Escribe tu PIN", "ct_enter": "Entrar",
                "ct_back": "← Nombres", "ct_done": "Listo", "ct_wrong": "PIN equivocado", "ct_locked": "Demasiados intentos: tu nombre queda bloqueado 15 minutos.",
                "ct_not_device": "Este equipo todavía no es el mostrador.",
                "ct_make": "Usar este equipo como mostrador", "ct_signin": "Entrar como dueña", "ct_none": "Todavía nadie tiene PIN: la dueña lo pone en Equipo.",
                "ct_need_photo": "Tome la foto para marcar su entrada o salida", "ct_take": "📷 Tomar foto y marcar",
                "ct_photo_help": "Se toma una foto cada vez que marca. Solo la dueña la ve.", "ct_nophoto": "sin foto",
                "ct_disc_cap": "Ese descuento es más de lo que tiene permitido · That discount is above your limit",
                "md_today": "En turno hoy", "md_week": "En turno esta semana", "md_rings": "Mis servicios de hoy", "md_pay": "Mi semana hasta ahora",
                "md_none": "Todavía no hay servicios cobrados hoy.", "md_comm": "Comisión", "md_days": "Días",
                "ct_access": "Mostrador y accesos", "ct_pin_set": "Poner PIN (4–6 números)", "ct_has_pin": "tiene PIN", "ct_no_pin": "sin PIN",
                "ct_perms": "Puede abrir además", "ct_disc": "Descuento máximo %", "ct_devices": "Equipos que son mostrador", "ct_revoke": "Quitar",
                "ct_never": "Nómina, ganancias, adelantos, anular cobros, ajustes, Mercado Pago y Clip: siempre solo la dueña.",
                "p_hoy": "Hoy", "p_agenda": "Agenda", "p_clientas": "Clientes", "p_productos": "Productos", "p_gastos": "Gastos", "p_paquetes": "Paquetes",
                "p_resenas": "Reseñas", "p_whatsapp": "WhatsApp", "p_docs": "Documentos", "p_corte": "Corte del día", "p_descuentos": "Descuentos",
                "ct_made": "Listo: este equipo ya es el mostrador.", "ct_owner_user": "Tu usuario de dueña (valeria)", "ct_owner_pw": "Tu contraseña de dueña",
                "ct_step1": "Paso 1 · Solo la dueña, una vez: activa este equipo como mostrador. Después cada estilista toca su nombre y pone su PIN aquí.",
                "ct_bad_owner": "Ese usuario y contraseña no son de la dueña · That username and password aren't the owner's"})
W["en"].update({"midia": "My day", "mostrador": "Counter", "ct_who": "Who are you?", "ct_pin": "Type your PIN", "ct_enter": "Enter",
                "ct_back": "← Names", "ct_done": "Done", "ct_wrong": "Wrong PIN", "ct_locked": "Too many tries: your name is locked for 15 minutes.",
                "ct_not_device": "This device isn't the counter yet.",
                "ct_make": "Use this device as the counter", "ct_signin": "Sign in as owner", "ct_none": "Nobody has a PIN yet: the owner sets them in Team.",
                "ct_need_photo": "Take the photo to clock in or out", "ct_take": "📷 Take photo and clock",
                "ct_photo_help": "A photo is taken each time you clock. Only the owner sees it.", "ct_nophoto": "no photo",
                "ct_disc_cap": "That discount is above your limit · Ese descuento es más de lo que tiene permitido",
                "md_today": "On shift today", "md_week": "On shift this week", "md_rings": "My services today", "md_pay": "My week so far",
                "md_none": "No services charged yet today.", "md_comm": "Commission", "md_days": "Days",
                "ct_access": "Counter and access", "ct_pin_set": "Set PIN (4–6 digits)", "ct_has_pin": "has a PIN", "ct_no_pin": "no PIN",
                "ct_perms": "Can also open", "ct_disc": "Max discount %", "ct_devices": "Devices that are the counter", "ct_revoke": "Remove",
                "ct_never": "Payroll, profit, advances, voiding sales, settings, Mercado Pago and Clip: always the owner's only.",
                "p_hoy": "Today", "p_agenda": "Calendar", "p_clientas": "Clients", "p_productos": "Products", "p_gastos": "Expenses", "p_paquetes": "Packages",
                "p_resenas": "Reviews", "p_whatsapp": "WhatsApp", "p_docs": "Documents", "p_corte": "Day close", "p_descuentos": "Discounts",
                "ct_made": "Done: this device is now the counter.", "ct_owner_user": "Your owner username (valeria)", "ct_owner_pw": "Your owner password",
                "ct_step1": "Step 1 · Owner only, once: turn this device into the counter. After that each stylist taps her name and types her PIN here.",
                "ct_bad_owner": "That username and password aren't the owner's · Ese usuario y contraseña no son de la dueña"})


def _counter_biz(request: Request) -> dict | None:
    """The business of this address (its own host), or the signed-in one."""
    from ..services import businesses as B
    bid = getattr(request.state, "studio_biz", None) or request.session.get("business_id")
    if not bid:
        return None
    with db.tx() as conn:
        try:
            biz = B.get(conn, UUID(str(bid)))
        except (NotFound, ValueError):
            return None
    return biz if MO.on(biz) else None


def _counter_page(request: Request, biz: dict, **kw):
    lang = _l(request, biz)
    return render(request, "salon_mostrador.html", {"biz": biz, "user": None, "actor": "counter", "role": None, "businesses": []},
                  page="salon_mostrador", T=W[lang], lang=lang, sc=(biz.get("site") or {}).get("color") or "#384443", **kw)


def _is_owner(request: Request, biz: dict) -> bool:
    from ..services import users as U
    uid = request.session.get("user_id")
    if not uid or request.session.get("business_id") != str(biz["id"]) or request.session.get("counter"):
        return False
    with db.tx() as conn:
        m = U.membership(conn, UUID(uid), biz["id"])
    return bool(m and m["role"] == "owner")


_pin_hits: dict = {}


@router.get("/mostrador")
@_guard
async def mostrador(request: Request):
    biz = _counter_biz(request)
    if not biz:
        raise NotFound("page")
    with db.tx() as conn:
        dev = MO.device(conn, biz, request.cookies.get(MO.COOKIE))
        people = MO.counter_people(conn, biz["id"]) if dev else []
    owner = _is_owner(request, biz)
    return _counter_page(request, biz, dev=dev, people=people, owner=owner, pick=request.query_params.get("p"))


@router.post("/mostrador/equipo")
@_guard
async def mostrador_equipo(request: Request):
    """The owner (signed in) makes this device the counter: a long secret in a cookie."""
    biz = _counter_biz(request)
    if not biz:
        raise NotFound("page")
    f = await _form(request)
    actor = f"user:{request.session.get('user_id')}"
    if not _is_owner(request, biz):                            # counterlogin01: the owner's username + password right on this page
        from ..services import users as U
        if not _limit(_pin_hits, request, 60, 600):
            return HTMLResponse("Too many tries; wait a few minutes.", status_code=429)
        who = (f.get("username") or "").strip()
        if who and "@" not in who:
            who = f"{who.lower()}@{(request.headers.get('host') or '').split(':')[0].lower()}"
        with db.tx() as conn:
            u = U.authenticate(conn, who, str(f.get("password") or "")) if who else None
            m = U.membership(conn, u["id"], biz["id"]) if u else None
        if not m or m["role"] != "owner":
            _flash(request, "x", "warn", raw=W[_l(request, biz)]["ct_bad_owner"])
            return _go("/mostrador")
        actor = f"user:{u['id']}"
    with db.tx() as conn:
        token = MO.new_device(conn, biz, actor, str(f.get("name") or "")[:80])
    request.session.clear()                                    # the owner steps out: the device is the counter now
    _flash(request, "x", "ok", raw=W[_l(request, biz)]["ct_made"])
    r = _go("/mostrador")
    r.set_cookie(MO.COOKIE, token, max_age=2 * 365 * 86400, httponly=True, secure=True, samesite="lax", path="/")
    return r


@router.post("/mostrador/entrar")
@_guard
async def mostrador_entrar(request: Request):
    from . import _sign_in
    biz = _counter_biz(request)
    if not biz:
        raise NotFound("page")
    if not _limit(_pin_hits, request, 60, 600):
        return HTMLResponse("Too many tries; wait a few minutes.", status_code=429)
    f = await _form(request)
    T = W[_l(request, biz)]
    with db.tx() as conn:
        if not MO.device(conn, biz, request.cookies.get(MO.COOKIE)):
            raise NotFound("page")
        try:
            sid = UUID(str(f.get("staff")))
        except ValueError:
            return _go("/mostrador")
        state, who = MO.check_pin(conn, biz, sid, str(f.get("pin") or ""))
    if state == "locked" and who and who.get("notice"):
        from ..services import owner as OW
        OW.run_now(biz, who["notice"])
    if state != "ok":
        _flash(request, "x", "warn", raw=T["ct_locked"] if state == "locked" else T["ct_wrong"])
        return _go(f"/mostrador?p={sid}" if state == "wrong" else "/mostrador")
    request.session.clear()
    _sign_in(request, who["user_id"], biz["id"])
    request.session["counter"] = 1
    return _go("/salon/turnos")


@router.get("/mostrador/salir")
@_guard
async def mostrador_salir(request: Request):
    """Back to the names: her session ends; the device stays the counter."""
    request.session.clear()
    return _go("/mostrador")


@router.post("/mostrador/quitar/{did}")
@_guard
async def mostrador_quitar(request: Request, did: UUID):
    ctx = _need(request, owner=True)
    await _form(request)
    with db.tx() as conn:
        MO.revoke(conn, ctx["biz"], ctx["actor"], did)
    return _go("/salon/equipo#mostrador")


@router.get("/salon/mi-dia")
@_guard
async def mi_dia(request: Request):
    from ..services import staff as SF
    ctx = _need(request)
    biz = ctx["biz"]
    if not MO.on(biz):
        raise NotFound("page")
    with db.tx() as conn:
        me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
        day = MO.my_day(conn, biz, me["id"]) if me else None
    return _page(request, ctx, "salon_midia.html", "salon_midia", me=me, day=day, local=_local(biz))


@router.get("/salon/turnos/foto/{pid}")
@_guard
async def turnos_foto(request: Request, pid: UUID):
    ctx = _need(request, owner=True)
    with db.tx() as conn:
        data, mime = MO.photo(conn, ctx["biz"]["id"], pid)
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=600", "X-Content-Type-Options": "nosniff"})


# ---------------------------------------------------------------- counterday01 (v0.84.0): the counter's day — walk-ins, breaks, the cut's photo, «se acabó»
W["es"].update({"espera": "Sin cita", "wk_add": "Llegó sin cita", "wk_child": "Nombre del niño o niña", "wk_phone": "Teléfono del papá o mamá (opcional)",
                "wk_take": "Lo atiendo yo", "wk_take_for": "Lo atiende", "wk_charge": "Cobrar", "wk_left": "Se fue", "wk_left_why": "¿Por qué se fue?",
                "wk_waiting": "Esperando", "wk_serving": "Atendiendo", "wk_done": "Cobrado", "wk_gone": "Se fue", "wk_none": "Nadie sin cita hoy todavía.",
                "wk_help": "Cada niño que llega sin cita se anota aquí. Se cobra desde aquí para que quede su sello y su recibo.",
                "wk_stuck": "lo tomó y no se ha cobrado", "cl_phone": "Teléfono del papá o mamá", "cl_name": "Nombre (opcional)",
                "cl_help": "Con el teléfono queda su sello Club Kool, su recibo y su calificación.",
                "brk_on": "☕ Pausa", "brk_off": "Regresé", "brk_now": "En pausa desde", "brk_help": "La pausa no cuenta como tiempo sin cobrar.",
                "cut_photo": "📷 Foto del corte terminado", "cut_saved": "Foto guardada en su ficha.", "cut_help": "Una foto del corte terminado queda en la ficha del niño.",
                "md_appts": "Mis citas de hoy", "md_appts_none": "No tienes citas hoy.", "md_stars": "Mis estrellas (30 días)", "md_stars_none": "Todavía no hay calificaciones.",
                "out_t": "¿Se acabó algo?", "out_what": "Qué se acabó (shampoo, ligas, capas…)", "out_send": "Avisar a la dueña", "out_sent": "Listo, la dueña ya sabe."})
W["en"].update({"espera": "Walk-ins", "wk_add": "Walked in", "wk_child": "Child's name", "wk_phone": "Parent's phone (optional)",
                "wk_take": "I'll take them", "wk_take_for": "Taken by", "wk_charge": "Charge", "wk_left": "Left", "wk_left_why": "Why did they leave?",
                "wk_waiting": "Waiting", "wk_serving": "With a stylist", "wk_done": "Charged", "wk_gone": "Left", "wk_none": "No walk-ins yet today.",
                "wk_help": "Every child who walks in is written down here. Charge from here so their stamp and receipt are kept.",
                "wk_stuck": "taken and not charged yet", "cl_phone": "Parent's phone", "cl_name": "Name (optional)",
                "cl_help": "With the phone, their Club Kool stamp, receipt and rating are kept.",
                "brk_on": "☕ Break", "brk_off": "I'm back", "brk_now": "On break since", "brk_help": "A break doesn't count as time without sales.",
                "cut_photo": "📷 Photo of the finished cut", "cut_saved": "Photo saved to their record.", "cut_help": "A photo of the finished cut goes on the child's record.",
                "md_appts": "My appointments today", "md_appts_none": "No appointments for you today.", "md_stars": "My stars (30 days)", "md_stars_none": "No ratings yet.",
                "out_t": "Did something run out?", "out_what": "What ran out (shampoo, hair ties, capes…)", "out_send": "Tell the owner", "out_sent": "Done, the owner knows."})


@router.get("/salon/espera")
@_guard
async def espera(request: Request):
    from ..services import staff as SF
    ctx = _need(request)
    biz = ctx["biz"]
    if not MO.on(biz):
        raise NotFound("page")
    with db.tx() as conn:
        rows = MO.walkins(conn, biz)
        me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
        people = SA.team(conn, biz["id"])
        order = PRL.walkin_order(conn, biz) if PRL.on(biz) else []
        wf = MO.walkin_flags(conn, biz)
    return _page(request, ctx, "salon_espera.html", "salon_espera", rows=rows, me=me, people=people, order=order,
                 stuck={w["id"] for w in wf["stuck"]}, local=_local(biz))


@router.post("/salon/espera")
@_guard
async def espera_post(request: Request):
    from ..services import staff as SF
    ctx = _need(request)
    biz = ctx["biz"]
    if not MO.on(biz):
        raise NotFound("page")
    f = await _form(request)
    try:
        with db.tx() as conn:
            do = f.get("do")
            if do == "add":
                MO.add_walkin(conn, biz, ctx["actor"], f.get("child", ""), f.get("phone", ""))
            elif do == "take":
                me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
                sid = UUID(f["staff"]) if (ctx.get("role") == "owner" and f.get("staff")) else (me["id"] if me else None)
                if not sid:
                    raise Invalid(W[_l(request, biz)]["no_staff"], "staff")
                MO.take_walkin(conn, biz, ctx["actor"], UUID(f["id"]), sid)
            elif do == "left":
                MO.left_walkin(conn, biz, ctx["actor"], UUID(f["id"]), f.get("why", ""))
            else:
                raise NotFound("page")
    except (Invalid, NotFound, KeyError, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/salon/espera")


@router.post("/salon/mi-dia/{what}")
@_guard
async def mi_dia_post(request: Request, what: str):
    from ..services import owner as OW
    from ..services import staff as SF
    ctx = _need(request)
    biz = ctx["biz"]
    if not MO.on(biz):
        raise NotFound("page")
    f = await _form(request)
    note = None
    try:
        with db.tx() as conn:
            me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
            if not me:
                raise Invalid(W[_l(request, biz)]["no_staff"], "staff")
            if what == "pausa":
                MO.toggle_break(conn, biz, ctx["actor"], me["id"])
            elif what == "seacabo":
                note = MO.tell_owner_out(conn, biz, ctx["actor"], me["name"], f.get("what", ""))
                _flash(request, "x", "ok", raw=W[_l(request, biz)]["out_sent"])
            else:
                raise NotFound("page")
    except (Invalid, NotFound) as e:
        _flash(request, "x", "warn", raw=str(e))
    if note:
        OW.run_now(biz, note["id"])
    back = f.get("back") or "/salon/mi-dia"
    return _go(back if back in ("/salon/mi-dia", "/salon/turnos") else "/salon/mi-dia")


@router.post("/salon/caja/foto/{co}")
@_guard
async def caja_foto(request: Request, co: UUID):
    ctx = _need(request)
    biz = ctx["biz"]
    if not MO.on(biz):
        raise NotFound("page")
    f = await _multi_form(request)
    up = f.get("photo")
    raw = await up.read() if hasattr(up, "read") else b""
    try:
        with db.tx() as conn:
            c = conn.execute(select(db.salon_checkouts).where(db.salon_checkouts.c.business_id == biz["id"],
                                                              db.salon_checkouts.c.id == co)).mappings().first()
            if not c or not c["contact_id"]:
                raise NotFound("checkout")
            CL.add_photo(conn, biz, c["contact_id"], raw, getattr(up, "content_type", "") or "image/jpeg", label="despues",
                         appointment_id=c["appointment_id"])
        _flash(request, "x", "ok", raw=W[_l(request, biz)]["cut_saved"])
    except (Invalid, NotFound) as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go(f"/salon/caja?co={co}")


# ---------------------------------------------------------------- piel02: skin cards in the salon office (the facial01 rules, not a second list)
# /salon/piel              today's facial clients (skin tag, open her card) · the protocol picker (skin type × problem × safety) · a walk-in facial
# /salon/piel/<appt>       her card in the salon's own look: flags, the 10 steps with the products, the tray, done → her record
# /salon/piel/sincita      a walk-in facial: name (+ phone) → a visit now → she answers the questionnaire on this device → her card
W["es"].update({"piel": "Piel", "piel_title": "Fichas de piel", "piel_intro": "Cada facial con su plan: los pasos y los productos según su piel.",
                "piel_today": "Faciales de hoy", "piel_none": "No hay faciales hoy.", "piel_noform": "Sin cuestionario",
                "piel_review": "Revisar", "piel_open": "Abrir ficha", "piel_pick": "Protocolo por tipo de piel",
                "piel_pick_d": "Sin clienta: toque el tipo de piel y lo que más le molesta; los pasos y productos salen abajo.",
                "piel_skin": "Tipo de piel", "piel_conc": "Lo que más le molesta", "piel_safe": "Seguridad (todo lo que aplique)",
                "piel_show": "Ver protocolo", "piel_clear": "Limpiar", "piel_walkin": "Facial sin cita",
                "piel_walkin_d": "Llega sin cita: escriba su nombre, elija el facial y ella contesta su cuestionario en este iPad. Su ficha sale en «Faciales de hoy».",
                "piel_name": "Nombre", "piel_phone": "WhatsApp (opcional)", "piel_service": "Facial", "piel_start": "Que conteste en este iPad",
                "piel_noservice": "No hay servicios de facial. Agregue uno en Servicios.", "piel_block": "Hoy no se hace facial",
                "piel_steps": "Pasos", "piel_products": "Productos", "piel_guide": "Guía, no consejo médico: revise siempre la piel antes de empezar.",
                "piel_tag": "Piel", "piel_answer_here": "Contestar en este iPad", "piel_back": "Fichas de piel",
                "piel_safe.cysts": "Granos profundos y dolorosos", "piel_safe.sunburn": "Quemadura de sol", "piel_safe.wound": "Herida o infección", "piel_safe.cold_sore": "Herpes labial activo",
                "piel_safe.rosacea": "Rosácea", "piel_safe.retinol": "Retinol o ácidos (5 días)", "piel_safe.isotretinoin": "Isotretinoína (6 meses)",
                "piel_safe.peel": "Peeling o láser reciente", "piel_safe.waxing": "Cera en la cara (3 días)", "piel_safe.aspirin": "Alergia a la aspirina",
                "piel_safe.fragrance": "Alergia a fragancias", "piel_safe.nuts": "Alergia a nueces", "piel_safe.pregnant": "Embarazo o lactancia",
                "piel_walkin_bad": "Escriba su nombre y elija el facial."})
W["en"].update({"piel": "Skin", "piel_title": "Skin cards", "piel_intro": "Every facial with its plan: the steps and products for her skin.",
                "piel_today": "Today's facials", "piel_none": "No facials today.", "piel_noform": "No questionnaire yet",
                "piel_review": "Review", "piel_open": "Open card", "piel_pick": "Protocol by skin type",
                "piel_pick_d": "No client: tap the skin type and what bothers her most; the steps and products show below.",
                "piel_skin": "Skin type", "piel_conc": "What bothers her most", "piel_safe": "Safety (all that apply)",
                "piel_show": "Show protocol", "piel_clear": "Clear", "piel_walkin": "Walk-in facial",
                "piel_walkin_d": "No appointment: write her name, pick the facial and she answers her questionnaire on this iPad. Her card shows in «Today's facials».",
                "piel_name": "Name", "piel_phone": "WhatsApp (optional)", "piel_service": "Facial", "piel_start": "Answer on this iPad",
                "piel_noservice": "No facial services yet. Add one in Services.", "piel_block": "No facial today",
                "piel_steps": "Steps", "piel_products": "Products", "piel_guide": "A guide, not medical advice: always check the skin before you start.",
                "piel_tag": "Skin", "piel_answer_here": "Answer on this iPad", "piel_back": "Skin cards",
                "piel_safe.cysts": "Deep, painful bumps", "piel_safe.sunburn": "Sunburn", "piel_safe.wound": "Wound or infection", "piel_safe.cold_sore": "Active cold sore",
                "piel_safe.rosacea": "Rosacea", "piel_safe.retinol": "Retinol or acids (5 days)", "piel_safe.isotretinoin": "Isotretinoin (6 months)",
                "piel_safe.peel": "Recent peel or laser", "piel_safe.waxing": "Facial waxing (3 days)", "piel_safe.aspirin": "Aspirin allergy",
                "piel_safe.fragrance": "Fragrance allergy", "piel_safe.nuts": "Nut allergy", "piel_safe.pregnant": "Pregnant or breastfeeding",
                "piel_walkin_bad": "Write her name and pick the facial."})
PIEL_SAFE = {"cysts": ("active_breakouts", "cysts"), "sunburn": ("skin_conditions", "sunburn"), "wound": ("skin_conditions", "infection_wound"), "cold_sore": ("skin_conditions", "cold_sore_now"),
             "rosacea": ("skin_conditions", "rosacea"), "retinol": ("medications", "retinoid_acids_5d"), "isotretinoin": ("medications", "isotretinoin_6m"),
             "peel": ("recent_procedures", "peel_laser_microneedling"), "waxing": ("recent_procedures", "facial_waxing_3d"),
             "aspirin": ("allergies", "aspirin"), "fragrance": ("allergies", "fragrance"), "nuts": ("allergies", "nuts"),
             "pregnant": ("health", "pregnant_breastfeeding")}


def _piel_on(ctx: dict) -> None:
    from ..services import facial as FA
    if not FA.enabled(ctx["biz"]):
        raise NotFound("page")


def _piel_opts(lang: str) -> tuple[list, list]:
    """Skin types and problems with the questionnaire's own words (one table: facial01's)."""
    from ..services import facial as FA
    q = {k: opts for k, _kind, _q, opts in FA.QUESTIONS}
    pick = lambda o: o[1] if lang == "es" else o[2]
    skins = [(o[0], pick(o).split(" (")[0]) for o in q["skin_type_self"]]
    concs = [(o[0], pick(o)) for o in q["concerns"]]
    return skins, concs


def piel_answers(skin: str, concern: str, safe) -> dict | None:
    """The picker as questionnaire answers, so the facial01 rules build the plan (health always wins over skin and focus)."""
    from ..services import facial as FA
    skins = [o[0] for k, _kind, _q, opts in FA.QUESTIONS if k == "skin_type_self" for o in opts]
    if skin not in skins or concern not in FA.CONCERNS:
        return None
    a = {"skin_type_self": skin, "concerns": [concern], "active_breakouts": "few" if concern == "acne" else "none",
         "reacts_to_products": "often" if skin == "sensitive" else "never", "visible_redness": "yes" if concern == "redness" else "no",
         "skin_conditions": [], "medications": [], "recent_procedures": [], "health": [], "allergies": []}
    for s in dict.fromkeys(safe or ()):
        if s in PIEL_SAFE:
            k, v = PIEL_SAFE[s]
            if k == "active_breakouts":                        # a one-answer question: deep, painful bumps
                a[k] = v
            else:
                a[k].append(v)
    for k in ("skin_conditions", "medications", "recent_procedures", "health", "allergies"):
        a[k] = a[k] or ["none"]
    return a


def _piel_today(conn, biz: dict, lang: str) -> list[dict]:
    """Today's facial visits (and the next hours) with her name and skin tag."""
    from ..services import facial as FA
    tz = SA.tz(biz)
    today = SA.today(biz)
    rows = [r for r in FA.upcoming(conn, biz, days=1) if r["starts_at"].astimezone(tz).date() == today]
    names = {}
    ids = [r["contact_id"] for r in rows if r.get("contact_id")]
    if ids:
        names = {r.id: r.name for r in conn.execute(select(db.contacts.c.id, db.contacts.c.name).where(db.contacts.c.id.in_(ids)))}
    tags = _piel_tags(conn, biz, [r["id"] for r in rows], lang)
    return [{**r, "hm": r["starts_at"].astimezone(tz).strftime("%H:%M"), "name": names.get(r.get("contact_id")) or "—",
             "tag": tags.get(r["id"])} for r in rows]


def _piel_tags(conn, biz: dict, appt_ids: list, lang: str) -> dict:
    """appt id → {"text": «Grasa · Acné», "state": ready|review|missing, "flags": n} for facial visits."""
    from .. import crypto
    from ..services import facial as FA
    if not appt_ids:
        return {}
    PP, SFm, AP = db.prep_plans, db.skin_forms, db.appointments
    q = (select(AP.c.id, AP.c.title, PP.c.status, PP.c.track, PP.c.plan, SFm.c.submitted_at)
         .select_from(AP.outerjoin(PP, PP.c.appointment_id == AP.c.id).outerjoin(SFm, SFm.c.appointment_id == AP.c.id))
         .where(AP.c.business_id == biz["id"], AP.c.id.in_(appt_ids)))
    _s, concs = _piel_opts(lang)
    cname = dict(concs)
    out = {}
    for r in conn.execute(q).mappings():
        if not (r["submitted_at"] or r["status"] or FA.is_facial(r["title"])):
            continue
        if not r["submitted_at"] or not r["plan"]:
            out[r["id"]] = {"text": W[lang]["piel_noform"], "state": "missing", "flags": 0}
            continue
        p = json.loads(crypto.open_text(r["plan"]))
        bits = [FA.t("track." + p["track"], lang)] + [cname.get(c, c) for c in p.get("concerns") or [] if c != p["track"]]   # «Acné», not «Acné · Acné o granitos»
        out[r["id"]] = {"text": " · ".join(bits), "state": "review" if r["status"] == "needs_review" else "ready",
                        "flags": sum(1 for f in p.get("flags") or [] if f["level"] in ("block", "change"))}
    return out


def _piel_view(c: dict, lang: str) -> dict:
    """facial01's card view, minus a problem that only repeats the track («Acné · Acné o granitos» → «Acné»)."""
    from .facial import _card_view
    v = _card_view(c, lang)
    t = v["track"].lower()
    v["concerns"] = [x for x in v["concerns"] if not x.lower().startswith(t)]
    return v


@router.get("/salon/piel")
@_guard
async def piel(request: Request):
    from ..services import facial as FA
    from .facial import _card_view
    ctx = _need(request)
    _piel_on(ctx)
    biz = ctx["biz"]
    lang = _l(request, biz)
    qp = request.query_params
    skin, conc, safe = qp.get("skin", ""), qp.get("c", ""), [s for s in qp.getlist("s") if s in PIEL_SAFE]
    a = piel_answers(skin, conc, safe)
    with db.tx() as conn:
        today = _piel_today(conn, biz, lang)
        v = _piel_view({"plan": FA.build_plan(a, FA.catalog(conn, biz["id"])), "answers": a}, lang) if a else None
        svcs = [dict(r) for r in conn.execute(select(db.booking_services.c.id, db.booking_services.c.name).where(
            db.booking_services.c.business_id == biz["id"], db.booking_services.c.active.is_(True)).order_by(db.booking_services.c.name)).mappings()
                if FA.is_facial(r["name"])]
    skins, concs = _piel_opts(lang)
    return _page(request, ctx, "salon_piel.html", "salon_piel", today=today, v=v, skins=skins, concs=concs, safes=list(PIEL_SAFE),
                 skin=skin, conc=conc, safe=set(safe), svcs=svcs, blocked=bool(v and any(f["level"] == "block" for f in v["flags"])))


@router.post("/salon/piel/sincita")
@_guard
async def piel_walkin(request: Request):
    from ..services import facial as FA
    from ..services import staff as SF
    ctx = _need(request)
    _piel_on(ctx)
    biz = ctx["biz"]
    f = await _form(request)
    lang = _l(request, biz)
    name = " ".join((f.get("name") or "").split())[:120]
    try:
        if not name or not f.get("service"):
            raise Invalid(W[lang]["piel_walkin_bad"], "name")
        with db.tx() as conn:
            svc = conn.execute(select(db.booking_services.c.name).where(db.booking_services.c.business_id == biz["id"],
                                                                         db.booking_services.c.id == UUID(f["service"]))).scalar()
            if not svc or not FA.is_facial(svc):
                raise Invalid(W[lang]["piel_walkin_bad"], "service")
            me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
            now = datetime.now(SA.tz(biz)).replace(second=0, microsecond=0)
            ap = SA.book(conn, biz, ctx["actor"], service_id=UUID(f["service"]), start=now, staff_id=me["id"] if me else None,
                         name=name, phone=f.get("phone", ""), note=("Sin cita" if lang == "es" else "Walk-in"))
            form = FA.form_for(conn, biz, ap)
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else W[lang]["piel_walkin_bad"])
        return _go("/salon/piel#sincita")
    return _go(f"/piel/{form['token']}?hl={lang}")


@router.get("/salon/piel/{appt_id}")
@_guard
async def piel_card(request: Request, appt_id: UUID):
    from ..services import facial as FA
    from ..services import servicenotes as SNS
    from .facial import L as FL, _card_view
    ctx = _need(request)
    _piel_on(ctx)
    biz = ctx["biz"]
    lang = _l(request, biz)
    with db.tx() as conn:
        c = FA.card(conn, biz, appt_id, user_id=_uid(ctx))
        warn = SNS.reactions(conn, biz["id"], c["appt"].get("contact_id"))
    link = f"{FA.base_url(biz)}/piel/{c['form']['token']}" if c["form"] else ""
    v = _piel_view(c, lang)
    return _page(request, ctx, "salon_piel_card.html", "salon_piel", c=c, v=v, L=FL[lang], link=link, warn=warn,
                 done_tray=set((c["row"] or {}).get("tray_done") or []), completed=(c["row"] or {}).get("completed_at"),
                 next_date=(c["row"] or {}).get("next_date"), hm=c["appt"]["starts_at"].astimezone(SA.tz(biz)).strftime("%H:%M"),
                 blocked=any(f["level"] == "block" for f in v["flags"]))


@router.post("/salon/piel/{appt_id}")
@_guard
async def piel_card_post(request: Request, appt_id: UUID):
    from ..services import facial as FA
    ctx = _need(request)
    _piel_on(ctx)
    biz = ctx["biz"]
    f = await _form(request)
    with db.tx() as conn:
        if f.get("tick"):
            FA.tick_tray(conn, biz, appt_id, f["tick"])
        elif f.get("link"):
            appt = conn.execute(db.appointments.select().where(db.appointments.c.business_id == biz["id"],
                                                               db.appointments.c.id == appt_id)).mappings().first()
            if not appt:
                raise NotFound("appointment")
            form = FA.form_for(conn, biz, dict(appt))
            if f.get("here"):
                return _go(f"/piel/{form['token']}?hl={_l(request, biz)}")
        elif f.get("complete"):
            w = f.get("weeks") or ""
            FA.complete(conn, biz, appt_id, notes=f.get("notes", ""), weeks=int(w) if w.isdigit() else None, user_id=_uid(ctx))
    return _go(f"/salon/piel/{appt_id}" + ("#tray" if f.get("tick") else ""))
