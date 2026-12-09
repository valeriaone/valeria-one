"""salon70 (v0.70): the salon's own admin screens, in the salon's own look (its name, colour, Italiana + Jost).

/salon            Hoy        — today by hour: client, service, stylist, llegó / cobrar / no vino, warnings, the day's money
/salon/agenda     Agenda     — day: a column per stylist; week: one stylist; book a free slot, drag to move, block time off
/salon/caja       Caja       — charge a visit (services + shelf products, a stylist per line, tips per stylist), the day close
"""
from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import select

from .. import db, money
from ..services import Invalid, NotFound
from ..services import inventory as INV
from ..services import salon as SA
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


def _need(request: Request) -> dict:
    ctx = _ctx(request)
    if not SA.enabled(ctx["biz"]):
        raise NotFound("page")
    return ctx


def _page(request: Request, ctx: dict, name: str, page: str, **kw):
    lang = _l(request, ctx["biz"])
    return render(request, name, ctx, page=page, T=W[lang], lang=lang, sc=(ctx["biz"].get("site") or {}).get("color") or "#384443",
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
    tz = SA.tz(biz)
    for v in board["visits"]:
        v["hm"] = v["starts_at"].astimezone(tz).strftime("%H:%M")
        v["end"] = v["ends_at"].astimezone(tz).strftime("%H:%M")
    return _page(request, ctx, "salon_hoy.html", "salon_hoy", b=board, d=d)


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
        blocks.append({**{k: v[k] for k in ("id", "title", "client", "state", "category", "warnings", "skin_pending")},
                       "col": col, "top": (s_.hour * 60 + s_.minute - top) / SA.SLOT, "h": max(1, (e_ - s_).seconds / 60 / SA.SLOT),
                       "hm": s_.strftime("%H:%M"), "staff_id": str(v["staff_id"] or "")})
    return _page(request, ctx, "salon_agenda.html", "salon_agenda", d=d, view=view, cols=cols, rows=rows, blocks=blocks,
                 people=people, svcs=svcs, sid=sid, prev=(d - timedelta(days=7 if view == "week" else 1)).isoformat(),
                 nxt=(d + timedelta(days=7 if view == "week" else 1)).isoformat(), today=SA.today(biz).isoformat())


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
            else:
                SA.book(conn, biz, ctx["actor"], service_id=UUID(f["service"]), start=_at(biz, f["day"], f["hm"]), staff_id=staff,
                        name=f.get("name", ""), phone=f.get("phone", ""), note=f.get("note", ""))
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
        client = None
        if draft["appt"] and draft["appt"]["contact_id"]:
            client = conn.execute(select(db.contacts.c.name).where(db.contacts.c.id == draft["appt"]["contact_id"])).scalar()
    return _page(request, ctx, "salon_caja.html", "salon_caja", draft=draft, people=people, shelf=shelf, svcs=svcs, client=client,
                 shelf_json=_js([{"id": str(i["id"]), "name": INV.label(i), "price": i["price_minor"], "stock": i.get("stock")} for i in shelf]),
                 svc_json=_js([{"name": s["name"], "price": s["price_minor"]} for s in svcs]),
                 sale=request.query_params.get("venta"))


@router.post("/salon/caja")
@_guard
async def caja_post(request: Request):
    ctx = _need(request)
    f = await _form(request)
    biz = ctx["biz"]
    try:
        data = json.loads(f.get("payload") or "{}")
        res = SA.charge(biz, ctx["actor"], lines=data.get("lines") or [], tips=data.get("tips") or [], method=f.get("method", "cash"),
                        appt_id=UUID(f["cita"]) if f.get("cita") else None, discount_minor=int(data.get("discount") or 0),
                        cash_given_minor=int(data["cash_given"]) if data.get("cash_given") else None,
                        user_id=(ctx.get("user") or {}).get("id"))
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e))
        return _go("/salon/caja" + (f"?cita={f['cita']}" if f.get("cita") else ""))
    from ..services import pos as POS
    _flash(request, "x", "ok", raw=W[_l(request, biz)]["charged"])
    return _go(f"/salon/caja?venta={POS.url(res['sale'])}")


@router.get("/salon/caja/corte")
@_guard
async def corte(request: Request):
    ctx = _need(request)
    biz = ctx["biz"]
    d = _day(request.query_params.get("d"), biz)
    with db.tx() as conn:
        c = SA.day_close(conn, biz, d)
    return _page(request, ctx, "salon_corte.html", "salon_caja", c=c, d=d)


@router.post("/salon/caja/corte")
@_guard
async def corte_post(request: Request):
    ctx = _need(request)
    f = await _form(request)
    biz = ctx["biz"]
    from ..services import pos as POS
    d = _day(f.get("d"), biz)
    try:
        with db.tx() as conn:
            POS.close_day(conn, biz, ctx["actor"], d, float_minor=money.to_minor(f.get("float") or "0", biz["currency"]),
                          counted_minor=money.to_minor(f.get("counted") or "0", biz["currency"]), note=f.get("note", ""))
    except (Invalid, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go(f"/salon/caja/corte?d={d.isoformat()}")
