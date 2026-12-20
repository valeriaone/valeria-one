"""cafe01 (v0.76.0): a café's own admin, in the café's own look (De Pinta con Valé first). Switched on per business
(features.cafe_admin); everyone else never sees it.

/cafe          Pedidos  — the queue: nuevo → preparando → listo → entregado; charge it; WhatsApp the customer (tap to send)
/cafe/caja     Caja     — the register on a phone: tap item → size, hot/cold, extras → cash, card or transfer
/cafe/menu     Menú     — owner: categories, items (sizes, hot/cold, extras, photo, on/off, order), extras, how people order
/cafe/corte    Corte    — the day by method; the employee counts the drawer without seeing what it should hold; owner voids
Public (the café's website):  /c/<slug>/menu.json · /c/foto/<id> · POST /c/<slug>/pedido
"""
from __future__ import annotations

import json
from uuid import UUID

from datetime import timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select

from .. import config, db, money, packs
from ..services import Invalid, NotFound
from ..services import cafe as CF
from ..services import pos as POS
from . import _ctx, _flash, _form, _go, _guard, _lang, _limit, _multi_form, render

router = APIRouter(include_in_schema=False)
_order_hits: dict = {}

W = {
    "es": {"pedidos": "Pedidos", "caja": "Caja", "menu": "Menú", "corte": "Corte", "lang": "EN", "signout": "Salir",
           "nuevo": "Nuevo", "preparando": "Preparando", "listo": "Listo", "entregado": "Entregado", "cancelado": "Cancelado",
           "llevar": "Para llevar", "sala": "En La Sala", "entrega": "Entrega", "efectivo": "Efectivo", "tarjeta": "Tarjeta",
           "transferencia": "Transferencia", "paid": "Cobrado", "unpaid": "Sin cobrar", "charge": "Cobrar", "next": "Siguiente paso",
           "cancel": "Cancelar", "wa": "WhatsApp", "wa_ready": "Avisar que está listo", "no_orders": "No hay pedidos abiertos.",
           "free": "gratis", "fee": "Entrega", "ref": "Centavos de referencia", "total": "Total", "pays_with": "Paga con",
           "check_bank": "Revise en SU banco que llegó exactamente este monto — nunca por captura.",
           "new_sale": "Nueva venta", "tap": "Toque un producto", "cart_empty": "Sin productos todavía", "pay": "Cobrar",
           "cash_given": "Pagó con", "change": "Cambio", "done_sale": "Venta lista", "receipt": "Ver recibo",
           "cats": "Categorías", "items": "Productos", "extras": "Extras", "add": "Agregar", "save": "Guardar", "delete": "Borrar",
           "name": "Nombre", "name_en": "Nombre en inglés", "desc": "Descripción", "desc_en": "Descripción en inglés",
           "food": "Es comida (activa el americano gratis)", "kind": "Tipo", "k_drink": "Bebida", "k_food": "Comida", "k_snack": "Antojo",
           "k_drink_h": "gana sellos", "k_snack_h": "sin americano gratis ni sellos", "cat": "Categoría", "sizes": "Tamaños y precios",
           "size": "Tamaño", "price": "Precio", "temp": "Temperatura", "t_none": "No aplica", "t_hot": "Caliente", "t_cold": "Frío",
           "t_both": "Caliente o frío", "free_food": "Gratis con comida (americano regular)", "on": "En el menú", "off": "Oculto",
           "photo": "Foto", "up": "Subir", "down": "Bajar", "show": "Mostrar", "hide": "Ocultar", "edit": "Editar",
           "orders_cfg": "Cómo pueden pedir", "pickup": "Para llevar", "lounge": "En La Sala (QR de mesa)", "delivery": "Entrega",
           "zones": "Zonas de entrega", "zone": "Zona", "zone_fee": "Costo", "zone_min": "Mínimo", "transfer": "Datos para transferencia",
           "transfer_help": "Su banco, a nombre de quién y su cuenta o CLABE. Se manda al cliente por WhatsApp cuando paga por transferencia.",
           "cafe_wa": "WhatsApp del café", "cafe_wa_help": "El número donde sus clientes le mandan su pedido desde la página. Vacío = el botón no aparece.",
           "today": "Hoy", "by_method": "Por forma de pago", "sales": "Ventas", "net": "Neto del día", "float": "Fondo de caja",
           "counted": "Contado en caja", "expected": "Debe haber", "difference": "Diferencia", "do_close": "Hacer el corte",
           "closes": "Cortes hechos", "count_blind": "Cuente el efectivo y escriba cuánto hay. La dueña ve si cuadra.",
           "void": "Anular", "why": "Motivo", "voided": "Anulada", "number": "#", "when": "Hora", "owner_only": "Solo la dueña · Owner only",
           "public_menu": "Su menú en la web", "pending": "Pendientes de cobro", "cash": "Efectivo", "card": "Tarjeta", "other": "Transferencia",
           "link": "Link de pago", "empty_menu": "Todavía no hay productos. Empiece con una categoría y luego sus productos.",
           "new_item": "Nuevo producto", "new_cat": "Nueva categoría", "new_extra": "Nuevo extra", "item_extras": "Extras que acepta",
           "hint_sizes": "Deje vacío el precio de los tamaños que no use.", "count_saved": "Corte guardado."},
    "en": {"pedidos": "Orders", "caja": "Register", "menu": "Menu", "corte": "Day close", "lang": "ES", "signout": "Sign out",
           "nuevo": "New", "preparando": "Making", "listo": "Ready", "entregado": "Picked up", "cancelado": "Cancelled",
           "llevar": "To go", "sala": "In La Sala", "entrega": "Delivery", "efectivo": "Cash", "tarjeta": "Card",
           "transferencia": "Transfer", "paid": "Paid", "unpaid": "Not paid", "charge": "Charge", "next": "Next step",
           "cancel": "Cancel", "wa": "WhatsApp", "wa_ready": "Tell them it's ready", "no_orders": "No open orders.",
           "free": "free", "fee": "Delivery", "ref": "Reference cents", "total": "Total", "pays_with": "Pays with",
           "check_bank": "Check in YOUR bank that exactly this amount arrived — never from a screenshot.",
           "new_sale": "New sale", "tap": "Tap an item", "cart_empty": "No items yet", "pay": "Charge",
           "cash_given": "Paid with", "change": "Change", "done_sale": "Sale done", "receipt": "See receipt",
           "cats": "Categories", "items": "Items", "extras": "Extras", "add": "Add", "save": "Save", "delete": "Delete",
           "name": "Name", "name_en": "Name in English", "desc": "Description", "desc_en": "Description in English",
           "food": "It's food (unlocks the free Americano)", "kind": "Type", "k_drink": "Drink", "k_food": "Food", "k_snack": "Treat",
           "k_drink_h": "earns stamps", "k_snack_h": "no free Americano, no stamps", "cat": "Category", "sizes": "Sizes and prices",
           "size": "Size", "price": "Price", "temp": "Temperature", "t_none": "Doesn't apply", "t_hot": "Hot", "t_cold": "Iced",
           "t_both": "Hot or iced", "free_food": "Free with food (regular Americano)", "on": "On the menu", "off": "Hidden",
           "photo": "Photo", "up": "Up", "down": "Down", "show": "Show", "hide": "Hide", "edit": "Edit",
           "orders_cfg": "How people can order", "pickup": "To go", "lounge": "In La Sala (table QR)", "delivery": "Delivery",
           "zones": "Delivery zones", "zone": "Zone", "zone_fee": "Fee", "zone_min": "Minimum", "transfer": "Transfer details",
           "transfer_help": "Your bank, the account holder and account or CLABE. Sent to the customer on WhatsApp when they pay by transfer.",
           "cafe_wa": "The café's WhatsApp", "cafe_wa_help": "The number your customers send their order to from the website. Empty = the button doesn't show.",
           "today": "Today", "by_method": "By payment", "sales": "Sales", "net": "Day's net", "float": "Starting cash",
           "counted": "Counted in drawer", "expected": "Should be", "difference": "Difference", "do_close": "Close the day",
           "closes": "Closes done", "count_blind": "Count the cash and write how much there is. The owner sees if it matches.",
           "void": "Void", "why": "Reason", "voided": "Voided", "number": "#", "when": "Time", "owner_only": "Owner only",
           "public_menu": "Your menu on the web", "pending": "Waiting to be charged", "cash": "Cash", "card": "Card", "other": "Transfer",
           "link": "Pay link", "empty_menu": "No items yet. Start with a category, then its items.",
           "new_item": "New item", "new_cat": "New category", "new_extra": "New extra", "item_extras": "Extras it takes",
           "hint_sizes": "Leave the price blank for sizes you don't use.", "count_saved": "Day close saved."},
}


def _l(request: Request, biz: dict) -> str:
    return "en" if _lang(request, biz).startswith("en") else "es"


def _need(request: Request, owner: bool = False) -> dict:
    ctx = _ctx(request)
    if not CF.enabled(ctx["biz"]):
        raise NotFound("page")
    if owner and ctx.get("role") != "owner":
        from . import _Redirect
        _flash(request, "x", "warn", raw=W["es"]["owner_only"])
        raise _Redirect("/cafe")
    return ctx


def _fm(biz: dict, lang: str):
    loc = "es_MX" if lang == "es" else "en_US"
    return lambda m: money.fmt(int(m), biz["currency"], locale=loc) if m is not None else ""


def _page(request: Request, ctx: dict, name: str, page: str, **kw):
    lang = _l(request, ctx["biz"])
    return render(request, name, ctx, page=page, role=ctx.get("role"), T=W[lang], lang=lang, fm=_fm(ctx["biz"], lang), **kw)


def _uid(ctx: dict):
    u = ctx.get("user")
    return u["id"] if u else None


# ---------------------------------------------------------------- Pedidos
@router.get("/cafe")
@_guard
async def pedidos(request: Request):
    ctx = _need(request)
    biz = ctx["biz"]
    lang = _l(request, biz)
    with db.tx() as conn:
        rows = CF.orders(conn, biz["id"])
        m = CF.menu(conn, biz["id"])
    for o in rows:
        o["wa_pay"] = CF.wa_link(o["phone"], CF.wa_text(biz, o, m["orders"].get("transfer") or "", lang))
        o["wa_ready"] = CF.wa_link(o["phone"], CF.ready_text(biz, o, lang))
        o["next"] = CF.FLOW[CF.FLOW.index(o["status"]) + 1] if o["status"] in CF.FLOW[:-1] else None
    return _page(request, ctx, "cafe_pedidos.html", "cafe_pedidos", orders=rows)


@router.post("/cafe/pedido/{oid}")
@_guard
async def pedido_post(request: Request, oid: UUID):
    ctx = _need(request)
    f = await _form(request)
    biz, act = ctx["biz"], str(f.get("act") or "")
    if act == "charge":
        given = CF.price(biz, f.get("cash"), "cash", allow_blank=True)
        CF.charge(biz, ctx["actor"], oid, user_id=_uid(ctx), cash_given_minor=given)
    else:
        with db.tx() as conn:
            CF.advance(conn, biz, ctx["actor"], oid, act)
    return _go("/cafe")


# ---------------------------------------------------------------- Caja
@router.get("/cafe/caja")
@_guard
async def caja(request: Request):
    ctx = _need(request)
    biz = ctx["biz"]
    with db.tx() as conn:
        pub = CF.public(biz, CF.menu(conn, biz["id"]), "")
    return _page(request, ctx, "cafe_caja.html", "cafe_caja", menu=pub["categories"], plans=pub["passes"], lo=pub["loyalty"])


@router.post("/cafe/caja")
@_guard
async def caja_post(request: Request):
    ctx = _need(request)
    f = await _form(request)
    biz = ctx["biz"]
    lang = _l(request, biz)
    try:
        picks = json.loads(str(f.get("picks") or "[]"))
        given = CF.price(biz, f.get("cash"), "cash", allow_blank=True)
        sale = CF.ring(biz, ctx["actor"], picks, str(f.get("pay") or ""), cash_given_minor=given, user_id=_uid(ctx), lang=lang,
                       phone=str(f.get("phone") or ""), use_pass=f.get("use_pass") == "1", redeem=f.get("redeem") == "1")
    except (Invalid, NotFound, ValueError) as e:
        return JSONResponse({"error": str(e) if isinstance(e, Invalid) else "pedido inválido · bad order"}, status_code=400)
    fm = _fm(biz, lang)
    return JSONResponse({"ok": True, "number": sale["number"], "total": fm(sale["total_minor"]),
                         "change": fm(sale["change_minor"]) if sale.get("change_minor") is not None else None,
                         "receipt": POS.url(sale), "cafe": {k: v for k, v in (sale.get("cafe") or {}).items() if k != "notes"}})


# ---------------------------------------------------------------- Menú (owner)
@router.get("/cafe/menu")
@_guard
async def menu_page(request: Request, edit: str | None = None):
    ctx = _need(request, owner=True)
    biz = ctx["biz"]
    with db.tx() as conn:
        m = CF.menu(conn, biz["id"])
    cur = next((i for i in m["items"] if i["id"] == edit), None) if edit else None
    base = config.PUBLIC_URL()
    return _page(request, ctx, "cafe_menu.html", "cafe_menu", m=m, cur=cur, base=base, isnew=edit == "new" and bool(m["cats"]),
                 cats={c["id"]: c for c in m["cats"]}, ext={x["id"]: x for x in m["extras"]},
                 menu_url=f"{base}/c/{biz['slug']}/menu.json" if biz.get("slug") else None)


@router.post("/cafe/menu/{what}")
@_guard
async def menu_post(request: Request, what: str):
    ctx = _need(request, owner=True)
    biz, actor = ctx["biz"], ctx["actor"]
    if what == "foto":
        f = await _multi_form(request)
        up = f.get("photo")
        raw = await up.read() if hasattr(up, "read") else b""
        iid = str(f.get("id") or "")
        with db.tx() as conn:
            CF.set_photo(conn, biz, actor, iid, raw)
        return _go(f"/cafe/menu?edit={iid}#item")
    f = await _form(request)
    sid = str(f.get("id") or "") or None
    back = "/cafe/menu"
    with db.tx() as conn:
        if what == "cat":
            CF.save_cat(conn, biz, actor, f, sid)
            back += "#cats"
        elif what == "cat_del":
            CF.del_cat(conn, biz, actor, sid or "")
            back += "#cats"
        elif what == "extra":
            CF.save_extra(conn, biz, actor, f, sid)
            back += "#extras"
        elif what == "extra_del":
            CF.del_extra(conn, biz, actor, sid or "")
            back += "#extras"
        elif what == "item":
            form = await request.form()
            data = dict(f)
            data["extras"] = form.getlist("extras")
            m = CF.save_item(conn, biz, actor, data, sid)
            new = sid or m["items"][-1]["id"]
            back = f"/cafe/menu?edit={new}#item"
        elif what == "item_on":
            CF.toggle_item(conn, biz, actor, sid or "")
            back += "#items"
        elif what in ("item_up", "item_down"):
            CF.move_item(conn, biz, actor, sid or "", -1 if what == "item_up" else 1)
            back += "#items"
        elif what == "item_del":
            CF.del_item(conn, biz, actor, sid or "")
            back += "#items"
        elif what == "orders":
            CF.save_orders(conn, biz, actor, f)
            back += "#orders"
        else:
            raise NotFound("page")
    return _go(back)


# ---------------------------------------------------------------- Corte
@router.get("/cafe/corte")
@_guard
async def corte(request: Request):
    ctx = _need(request)
    biz = ctx["biz"]
    owner = ctx.get("role") == "owner"
    day = POS.today_of(biz)
    with db.tx() as conn:
        s = POS.day_summary(conn, biz, day)
        sales = POS.list_(conn, biz["id"], day=day, limit=300) if owner else []
        closes = POS.closes(conn, biz["id"], day=day) if owner else []
        dm = CF.day_money(conn, biz, day) if owner else None
    return _page(request, ctx, "cafe_corte.html", "cafe_corte", s=s, sales=sales, closes=closes, owner=owner, day=day, dm=dm)


@router.post("/cafe/corte")
@_guard
async def corte_post(request: Request):
    ctx = _need(request)
    f = await _form(request)
    biz = ctx["biz"]
    fl = CF.price(biz, f.get("float") or "0", "float")
    cnt = CF.price(biz, f.get("counted"), "counted")
    with db.tx() as conn:
        CF.close_day(conn, biz, ctx["actor"], POS.today_of(biz), float_minor=fl, counted_minor=cnt, note=str(f.get("note") or ""))
    _flash(request, "x", "ok", raw=W[_l(request, biz)]["count_saved"])
    return _go("/cafe/corte")


@router.post("/cafe/venta/{sid}/anular")
@_guard
async def anular(request: Request, sid: UUID):
    ctx = _need(request, owner=True)
    f = await _form(request)
    with db.tx() as conn:
        POS.void(conn, ctx["biz"], ctx["actor"], sid, str(f.get("why") or ""))
    return _go("/cafe/corte")


# ---------------------------------------------------------------- public: the café's website
_CORS = {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
         "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Max-Age": "600"}


def _cafe(slug: str) -> dict:
    with db.tx() as conn:
        r = conn.execute(select(db.businesses).where(db.businesses.c.slug == (slug or "").lower()[:60])).mappings().first()
    if not r or not CF.enabled(dict(r)):
        raise NotFound("cafe")
    return dict(r)


@router.get("/c/{slug}/menu.json")
async def menu_json(request: Request, slug: str):
    try:
        biz = _cafe(slug)
    except NotFound:
        return JSONResponse({"error": "not found"}, status_code=404, headers=_CORS)
    with db.tx() as conn:
        m = CF.menu(conn, biz["id"])
    return JSONResponse(CF.public(biz, m, config.PUBLIC_URL()), headers={**_CORS, "Cache-Control": "public, max-age=30"})


@router.get("/c/foto/{pid}")
async def menu_photo(pid: UUID):
    try:
        with db.tx() as conn:
            data, mime, bid = CF.photo(conn, pid)
            b = conn.execute(select(db.businesses).where(db.businesses.c.id == bid)).mappings().first()
        if not b or not CF.enabled(dict(b)):
            raise NotFound("photo")
    except NotFound:
        return Response("Not found", status_code=404)
    return Response(data, media_type=mime, headers={"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff",
                                                   "Access-Control-Allow-Origin": "*"})


@router.options("/c/{slug}/pedido")
async def pedido_cors(slug: str):
    return Response(status_code=204, headers=_CORS)


@router.post("/c/{slug}/pedido")
async def pedido_public(request: Request, slug: str):
    """The website's order (JSON). Prices are the menu's; the order waits in the café's queue."""
    try:
        biz = _cafe(slug)
    except NotFound:
        return JSONResponse({"error": "not found"}, status_code=404, headers=_CORS)
    if not _limit(_order_hits, request, 12):
        return JSONResponse({"error": "demasiados pedidos desde esta conexión, intente más tarde · too many orders, try later"},
                            status_code=429, headers=_CORS)
    raw = await request.body()
    if len(raw) > 20_000:
        return JSONResponse({"error": "too large"}, status_code=413, headers=_CORS)
    try:
        data = json.loads(raw or b"{}")
        if not isinstance(data, dict):
            raise ValueError
    except ValueError:
        return JSONResponse({"error": "bad json"}, status_code=400, headers=_CORS)
    lang = "en" if str(data.get("lang") or "") == "en" else "es"
    try:
        o = CF.place(biz, data, source="web", lang=lang)
    except (Invalid, NotFound) as e:
        return JSONResponse({"error": str(e) if isinstance(e, Invalid) else "not found"}, status_code=400, headers=_CORS)
    with db.tx() as conn:
        transfer = CF.menu(conn, biz["id"])["orders"].get("transfer") or ""
    loc = packs.country(biz["country"]).locale
    with db.tx() as conn:
        cafe_wa = CF.menu(conn, biz["id"])["orders"].get("wa") or ""
    return JSONResponse({"ok": True, "id": str(o["id"]), "number": o["number"], "total_minor": o["total_minor"],
                         "total": money.fmt(o["total_minor"], biz["currency"], locale=loc),
                         "free_minor": o["free_minor"], "fee_minor": o["fee_minor"], "pay": o["pay"], "mode": o["mode"],
                         "transfer": transfer if o["pay"] == "transferencia" else "",
                         "wa": CF.wa_link(cafe_wa, CF.to_cafe_text(biz, o, lang)) if cafe_wa else ""}, headers=_CORS)


_status_hits: dict = {}


@router.get("/c/{slug}/pedido/{oid}")
async def pedido_estado(request: Request, slug: str, oid: UUID):
    """cafe06: the customer's page asks how their order is going (the order id is the secret)."""
    if not _limit(_status_hits, request, 600):
        return JSONResponse({"error": "too many"}, status_code=429, headers=_CORS)
    try:
        biz = _cafe(slug)
        with db.tx() as conn:
            st = CF.status_public(conn, biz["id"], oid)
    except NotFound:
        return JSONResponse({"error": "not found"}, status_code=404, headers=_CORS)
    return JSONResponse(st, headers={**_CORS, "Cache-Control": "no-store"})


# ---------------------------------------------------------------- Equipo (owner): the employee's own sign-in
W["es"].update({"equipo": "Equipo", "person": "Nombre", "username": "Usuario", "password": "Contraseña (10 o más)",
                "give_login": "Darle acceso", "remove_login": "Quitar acceso", "signs_in": "Entra como",
                "team_help": "Su empleada entra con su usuario y contraseña y ve Pedidos, Caja y el conteo del corte — no el menú, "
                             "los totales ni las anulaciones.", "saved": "Guardado."})
W["en"].update({"equipo": "Team", "person": "Name", "username": "Username", "password": "Password (10 or more)",
                "give_login": "Give access", "remove_login": "Remove access", "signs_in": "Signs in as",
                "team_help": "Your employee signs in with their username and password and sees Orders, Register and the day-close "
                             "count — not the menu, totals or voids.", "saved": "Saved."})


@router.get("/cafe/equipo")
@_guard
async def equipo(request: Request):
    from ..services import salon as SA
    ctx = _need(request, owner=True)
    with db.tx() as conn:
        people = SA.team(conn, ctx["biz"]["id"])
        lg = SA.logins(conn, ctx["biz"]["id"])
    return _page(request, ctx, "cafe_equipo.html", "cafe_equipo", people=people, lg=lg, host=SA.login_host(ctx["biz"]))


@router.post("/cafe/equipo")
@_guard
async def equipo_post(request: Request):
    from ..services import salon as SA
    from ..services import staff as SF
    ctx = _need(request, owner=True)
    f = await _form(request)
    biz, actor, do = ctx["biz"], ctx["actor"], str(f.get("do") or "")
    try:
        with db.tx() as conn:
            if do == "add":
                p = SF.add_member(conn, biz, actor, {"name": str(f.get("name") or "").strip()[:80]})
                if str(f.get("username") or "").strip():
                    SA.set_login(conn, biz, actor, p["id"], str(f.get("username") or ""), str(f.get("password") or ""))
            elif do == "login":
                SA.set_login(conn, biz, actor, UUID(str(f.get("id"))), str(f.get("username") or ""), str(f.get("password") or ""))
            elif do == "nologin":
                SA.remove_login(conn, biz, actor, UUID(str(f.get("id"))))
        _flash(request, "x", "ok", raw=W[_l(request, biz)]["saved"])
    except (Invalid, NotFound, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/cafe/equipo")



# ---------------------------------------------------------------- cafe03 (v0.77.0): passes and loyalty
W["es"].update({"clientes": "Clientes", "passes": "Pases", "sell_pass": "Vender pase", "plan": "Plan", "customer": "Cliente",
                "phone_lbl": "Celular del cliente", "find": "Buscar", "use_pass": "Usar pase", "redeem": "Canjear bebida gratis",
                "stamps": "Sellos", "until": "Vence", "free_now": "Americano gratis disponible", "wait": "Próximo americano gratis en",
                "min": "min", "no_pass": "Sin pase vigente", "photo_opt": "Foto (opcional, para que no se preste)", "sold": "Pase vendido",
                "active": "Pases vigentes", "soon": "Vencen pronto", "renew_wa": "Avisar por WhatsApp", "top": "Sellos por cliente",
                "plans": "Planes de pase", "days": "Días", "free_reg": "Incluye americano regular gratis", "discount": "Descuento en lo demás (%)",
                "cooldown": "Min. entre gratis", "loyalty": "Lealtad", "loyal_on": "Activar sellos (una bebida = un sello)",
                "need": "Sellos para una bebida gratis", "new_plan": "Nuevo plan", "none": "Nada por ahora.", "left": "días"})
W["en"].update({"clientes": "Customers", "passes": "Passes", "sell_pass": "Sell a pass", "plan": "Plan", "customer": "Customer",
                "phone_lbl": "Customer's phone", "find": "Look up", "use_pass": "Use pass", "redeem": "Redeem free drink",
                "stamps": "Stamps", "until": "Until", "free_now": "Free Americano available", "wait": "Next free Americano in",
                "min": "min", "no_pass": "No active pass", "photo_opt": "Photo (optional, so it isn't shared)", "sold": "Pass sold",
                "active": "Active passes", "soon": "Ending soon", "renew_wa": "Remind on WhatsApp", "top": "Stamps by customer",
                "plans": "Pass plans", "days": "Days", "free_reg": "Includes a free regular Americano", "discount": "Discount on the rest (%)",
                "cooldown": "Min. between free", "loyalty": "Loyalty", "loyal_on": "Turn stamps on (one drink = one stamp)",
                "need": "Stamps for a free drink", "new_plan": "New plan", "none": "Nothing yet.", "left": "days"})
_stamp_hits: dict = {}


@router.get("/cafe/cliente")
@_guard
async def cliente(request: Request, tel: str = ""):
    ctx = _need(request)
    try:
        with db.tx() as conn:
            c = CF.customer(conn, ctx["biz"], tel)
    except Invalid as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    return JSONResponse(c)


@router.post("/cafe/pase")
@_guard
async def pase(request: Request):
    ctx = _need(request)
    f = await _multi_form(request)
    biz = ctx["biz"]
    up = f.get("photo")
    raw = await up.read() if hasattr(up, "read") else b""
    try:
        given = CF.price(biz, f.get("cash"), "cash", allow_blank=True)
        row = CF.sell_pass(biz, ctx["actor"], str(f.get("plan") or ""), name=str(f.get("name") or ""), phone=str(f.get("phone") or ""),
                           pay=str(f.get("pay") or ""), photo=raw or None, cash_given_minor=given, user_id=_uid(ctx))
    except (Invalid, NotFound) as e:
        return JSONResponse({"error": str(e) if isinstance(e, Invalid) else "plan"}, status_code=400)
    fm = _fm(biz, _l(request, biz))
    return JSONResponse({"ok": True, "plan": row["plan_name"], "until": row["ends_on"].isoformat(), "total": fm(row["sale"]["total_minor"]),
                         "change": fm(row["sale"]["change_minor"]) if row["sale"].get("change_minor") is not None else None,
                         "receipt": POS.url(row["sale"])})


@router.get("/cafe/pase/{pid}/foto")
@_guard
async def pase_foto(request: Request, pid: UUID):
    ctx = _need(request)
    with db.tx() as conn:
        data = CF.pass_photo(conn, ctx["biz"]["id"], pid)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=600", "X-Content-Type-Options": "nosniff"})


@router.get("/cafe/clientes")
@_guard
async def clientes(request: Request):
    ctx = _need(request)
    biz = ctx["biz"]
    lang = _l(request, biz)
    with db.tx() as conn:
        d = CF.passes(conn, biz)
        m = CF.menu(conn, biz["id"])
    for r in d["soon"]:
        r["wa"] = CF.wa_link(r["phone"], CF.renew_text(biz, r, lang))
    return _page(request, ctx, "cafe_clientes.html", "cafe_clientes", d=d, plans=CF.plans(m), lo=CF.loyalty(m))


@router.post("/cafe/clientes/{what}")
@_guard
async def clientes_post(request: Request, what: str):
    ctx = _need(request, owner=True)
    f = await _form(request)
    with db.tx() as conn:
        if what == "plan":
            CF.save_plan(conn, ctx["biz"], ctx["actor"], f, str(f.get("id") or "") or None)
        elif what == "loyalty":
            CF.save_loyalty(conn, ctx["biz"], ctx["actor"], f)
        else:
            raise NotFound("page")
    _flash(request, "x", "ok", raw=W[_l(request, ctx["biz"])]["saved"])
    return _go("/cafe/clientes#ajustes")


@router.get("/c/{slug}/sellos")
async def sellos_public(request: Request, slug: str, tel: str = ""):
    """The website's «how many stamps do I have»: just the count, for the phone typed (rate-limited)."""
    try:
        biz = _cafe(slug)
    except NotFound:
        return JSONResponse({"error": "not found"}, status_code=404, headers=_CORS)
    if not _limit(_stamp_hits, request, 30):
        return JSONResponse({"error": "too many"}, status_code=429, headers=_CORS)
    try:
        with db.tx() as conn:
            ph = CF.norm_phone(biz, tel)
            lo = CF.loyalty(CF.menu(conn, biz["id"]))
            n = CF.stamps(conn, biz["id"], ph) if lo["on"] else 0
    except Invalid as e:
        return JSONResponse({"error": str(e)}, status_code=400, headers=_CORS)
    return JSONResponse({"on": lo["on"], "stamps": n, "need": lo["need"]}, headers={**_CORS, "Cache-Control": "no-store"})



# ---------------------------------------------------------------- cafe05 (v0.78.0): Gastos and Turnos
W["es"].update({"gastos": "Gastos", "turnos": "Turnos", "add_exp": "Anotar gasto", "category": "Categoría", "amount": "Monto",
                "drawer": "Lo saqué de la caja (efectivo)", "receipt": "Foto del recibo (opcional)", "what": "¿Qué fue?",
                "c_stock": "Insumos (leche, café, pan)", "c_supplies": "Desechables (vasos, tapas, popotes)", "c_rent": "Renta",
                "c_staff": "Sueldos", "c_utilities": "Luz, agua, gas, internet", "c_marketing": "Publicidad", "c_transport": "Transporte y envíos",
                "c_fees": "Comisiones", "c_taxes": "Impuestos", "c_other": "Otros", "today_exp": "Gastos de hoy", "month": "Este mes",
                "sales_m": "Ventas", "exp_m": "Gastos", "profit": "Utilidad", "by_cat": "Por categoría", "from_drawer": "de la caja",
                "drawer_today": "Pagado de la caja hoy", "acct": "Para su contador, no es un cálculo de impuestos.",
                "clock_in": "Entrar al turno", "clock_out": "Salir del turno", "on_shift": "En turno desde", "off_shift": "Fuera de turno",
                "no_staff": "Su usuario no está en el equipo: pídale a la dueña que le dé acceso en Equipo.", "week": "Esta semana",
                "hours": "Horas", "days_w": "Días", "forgot": "Olvidó salir", "fix": "Corregir", "reason": "Motivo (obligatorio)",
                "in_at": "Entrada", "out_at": "Salida", "void_e": "Anular registro", "add_hours": "Anotar horas olvidadas", "person": "Persona",
                "open": "abierto", "my_week": "Mis turnos esta semana", "paid_how": "¿Cómo se pagó?", "day_lbl": "Día"})
W["en"].update({"gastos": "Expenses", "turnos": "Shifts", "add_exp": "Add expense", "category": "Category", "amount": "Amount",
                "drawer": "Taken from the drawer (cash)", "receipt": "Receipt photo (optional)", "what": "What was it?",
                "c_stock": "Supplies (milk, coffee, bread)", "c_supplies": "Disposables (cups, lids, straws)", "c_rent": "Rent",
                "c_staff": "Wages", "c_utilities": "Power, water, gas, internet", "c_marketing": "Advertising", "c_transport": "Transport & delivery",
                "c_fees": "Fees", "c_taxes": "Taxes", "c_other": "Other", "today_exp": "Today's expenses", "month": "This month",
                "sales_m": "Sales", "exp_m": "Expenses", "profit": "Profit", "by_cat": "By category", "from_drawer": "from the drawer",
                "drawer_today": "Paid from the drawer today", "acct": "For your accountant; not a tax calculation.",
                "clock_in": "Clock in", "clock_out": "Clock out", "on_shift": "On shift since", "off_shift": "Off shift",
                "no_staff": "Your sign-in isn't on the team: ask the owner to give you access in Team.", "week": "This week",
                "hours": "Hours", "days_w": "Days", "forgot": "Forgot to clock out", "fix": "Fix", "reason": "Reason (required)",
                "in_at": "In", "out_at": "Out", "void_e": "Void entry", "add_hours": "Add forgotten hours", "person": "Person",
                "open": "open", "my_week": "My shifts this week", "paid_how": "How was it paid?", "day_lbl": "Day"})


@router.get("/cafe/gastos")
@_guard
async def gastos(request: Request):
    from ..services import books as BK
    ctx = _need(request)
    biz = ctx["biz"]
    owner = ctx.get("role") == "owner"
    d = CF.today(biz)
    with db.tx() as conn:
        rows = CF.expenses(conn, biz, d.replace(day=1) if owner else d, d)
        mon = BK.month(conn, biz, d.year, d.month) if owner else None
        dm = CF.day_money(conn, biz, d) if owner else None
    return _page(request, ctx, "cafe_gastos.html", "cafe_gastos", rows=rows, mon=mon, dm=dm, owner=owner, cats=CF.EXP_CATS, d=d)


@router.post("/cafe/gastos")
@_guard
async def gastos_post(request: Request):
    ctx = _need(request)
    f = await _multi_form(request)
    up = f.get("receipt")
    raw = await up.read() if hasattr(up, "read") else b""
    try:
        with db.tx() as conn:
            CF.add_expense(conn, ctx["biz"], ctx["actor"], dict(f), receipt=raw or None, mime=getattr(up, "content_type", "") or "")
        _flash(request, "x", "ok", raw=W[_l(request, ctx["biz"])]["saved"])
    except Invalid as e:
        _flash(request, "x", "warn", raw=str(e))
    return _go("/cafe/gastos")


@router.post("/cafe/gastos/{eid}/anular")
@_guard
async def gasto_anular(request: Request, eid: UUID):
    from ..services import books as BK
    ctx = _need(request, owner=True)
    f = await _form(request)
    with db.tx() as conn:
        BK.void(conn, ctx["biz"], ctx["actor"], eid, str(f.get("why") or ""))
    return _go("/cafe/gastos")


@router.get("/cafe/gasto/{eid}/foto")
@_guard
async def gasto_foto(request: Request, eid: UUID):
    from ..services import books as BK
    from ..services import files as FL
    ctx = _need(request)
    with db.tx() as conn:
        e = BK.entry(conn, ctx["biz"]["id"], eid)
        if not e["file_id"]:
            raise NotFound("photo")
        data, mime = FL.content(conn, ctx["biz"]["id"], e["file_id"])
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=600", "X-Content-Type-Options": "nosniff"})


@router.get("/cafe/turnos")
@_guard
async def turnos(request: Request):
    from ..services import staff as SF
    ctx = _need(request)
    biz = ctx["biz"]
    owner = ctx.get("role") == "owner"
    d = CF.today(biz)
    start = d - timedelta(days=d.weekday())
    with db.tx() as conn:
        me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
        cur = SF.open_entry(conn, biz["id"], me["id"]) if me else None
        mine = SF.entries(conn, biz, start, d, staff_id=me["id"]) if me else []
        sh = CF.shifts(conn, biz, start, d) if owner else None
        team = SF.members(conn, biz["id"]) if owner else []
    for e in mine:
        e["minutes"] = SF.minutes(e)
    tz = ZoneInfo(biz["timezone"])
    return _page(request, ctx, "cafe_turnos.html", "cafe_turnos", me=me, cur=cur, mine=mine, sh=sh, team=team, owner=owner,
                 local=lambda t: t.astimezone(tz) if t else None)


@router.post("/cafe/turnos/{what}")
@_guard
async def turnos_post(request: Request, what: str):
    from ..services import staff as SF
    ctx = _need(request, owner=what != "clock")
    f = await _form(request)
    biz = ctx["biz"]
    try:
        with db.tx() as conn:
            if what == "clock":
                me = SF.for_user(conn, biz["id"], _uid(ctx)) if _uid(ctx) else None
                if not me:
                    raise Invalid(W[_l(request, biz)]["no_staff"], "staff")
                SF.clock(conn, biz, ctx["actor"], me["id"])
            elif what == "fix":
                SF.fix_entry(conn, biz, ctx["actor"], UUID(str(f.get("id"))), in_at=f.get("in_at") or None, out_at=f.get("out_at") or None,
                             void=f.get("void") == "1", note=str(f.get("note") or ""))
            elif what == "add":
                SF.add_entry(conn, biz, ctx["actor"], UUID(str(f.get("staff"))), f.get("in_at"), f.get("out_at"), str(f.get("note") or ""))
            else:
                raise NotFound("page")
    except (Invalid, ValueError) as e:
        _flash(request, "x", "warn", raw=str(e) if isinstance(e, Invalid) else "Revise los datos · Check the details")
    return _go("/cafe/turnos")
