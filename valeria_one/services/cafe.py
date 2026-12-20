"""cafe01 (v0.76.0): a café's own admin (Tad 2026-12-19 «usm go build the admin» — De Pinta con Valé, a student café).

The menu is ONE document per café (cafe_menus.data), edited only by the owner:
  cats    [{id, name, name_en, food, snack}]     food = buying one of these makes a regular Americano free;
                                                 snack (snack01, v0.79.1) = sold, but no free Americano and no stamps
                                                 (marquesitas); neither = a drink (stamps, can be the free drink)
  extras  [{id, name, name_en, price_minor, on}] oat milk +$10, extra shot +$15… reused on any item
  items   [{id, cat, name, name_en, desc, desc_en, photo, sizes:[{name, name_en, price_minor}], temp, extras:[ids],
            free_with_food, on}]                 temp: "" | hot | cold | both; on = false hides it everywhere
  orders  {pickup, sala, delivery, zones:[{id, name, name_en, fee_minor, min_minor}], transfer}   how people can order
The website (/c/<slug>/menu.json), the register and the orders read this one menu, so a price changes everywhere at once.
Every price is the server's: a picked line names the item, size, hot/cold and extras — never an amount. Free Americano:
one item marked free_with_food per food item in the same order, its base size price (extras are still paid).
The register is the business's own pos_sales (services/pos.py): cash, card (its own machine), transfer («other»);
voids, refunds and the day close are the register's. Orders from the website wait in the queue (nuevo → preparando →
listo → entregado) and become a sale when the money is in: cash at pickup, card, or a transfer the café confirmed in
its own bank (a transfer order gets 1–99 centavos off so its amount is unique and easy to find — never a screenshot).
"""
from __future__ import annotations

import io
import re
import secrets
from datetime import date, datetime, timedelta, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, insert, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection

from .. import db, money, packs, phones
from . import Invalid, NotFound, log

M, PH, O = db.cafe_menus, db.cafe_photos, db.cafe_orders
PS_, PU, ST = db.cafe_passes, db.cafe_pass_uses, db.cafe_stamps
TEMPS = ("", "hot", "cold", "both")
MODES = ("llevar", "sala", "entrega")
PAYS = ("efectivo", "tarjeta", "transferencia")
POS_METHOD = {"efectivo": "cash", "tarjeta": "card", "transferencia": "other"}
FLOW = ("nuevo", "preparando", "listo", "entregado")
MAX_ITEMS, MAX_CATS, MAX_EXTRAS, MAX_SIZES, MAX_ZONES = 200, 30, 40, 5, 6
MAX_LINES, MAX_QTY, MAX_OPEN = 30, 20, 300
PHOTO_MAX = 6 * 1024 * 1024
MAX_PRICE = 10_000_000                                       # MXN 100,000.00 in centavos: nothing on a café menu costs more


def enabled(biz: dict) -> bool:
    return not biz.get("suspended_at") and (biz.get("features") or {}).get("cafe_admin") is True


def today(biz: dict, now: datetime | None = None) -> date:
    return (now or datetime.now(timezone.utc)).astimezone(ZoneInfo(biz["timezone"])).date()


def _sid() -> str:
    return secrets.token_hex(4)


def _txt(v, n: int) -> str:
    return " ".join(str(v or "").split())[:n]


def price(biz: dict, v, field: str = "price", *, allow_blank: bool = False) -> int | None:
    """'45' / '45.50' / '$1,250' -> minor units; 0 is allowed (a free extra); blank -> None when allowed."""
    s = str(v or "").replace("$", "").replace(",", "").strip()
    if not s:
        if allow_blank:
            return None
        raise Invalid("precio · price", field)
    try:
        n = money.to_minor(s, biz["currency"])
    except (ValueError, ArithmeticError):
        raise Invalid("revise el precio · check the price", field) from None
    if not 0 <= n <= MAX_PRICE:
        raise Invalid("revise el precio · check the price", field)
    return n


# ---------------------------------------------------------------- the menu document
def _blank() -> dict:
    return {"cats": [], "extras": [], "items": [],
            "orders": {"pickup": True, "sala": True, "delivery": False, "zones": [], "transfer": "", "wa": ""}}


def _norm(d: dict | None) -> dict:
    out = _blank()
    d = d or {}
    for k in ("cats", "extras", "items"):
        if isinstance(d.get(k), list):
            out[k] = d[k]
    if isinstance(d.get("orders"), dict):
        out["orders"].update({k: v for k, v in d["orders"].items() if k in out["orders"]})
    if isinstance(d.get("passes"), list):                      # cafe03: pass plans + loyalty settings ride in the same document
        out["passes"] = d["passes"]
    if isinstance(d.get("loyalty"), dict):
        out["loyalty"] = d["loyalty"]
    return out


def menu(conn: Connection, business_id: UUID) -> dict:
    r = conn.execute(select(M.c.data).where(M.c.business_id == business_id)).scalar()
    return _norm(r)


def _save(conn: Connection, biz: dict, actor: str, m: dict, what: str) -> dict:
    m = _norm(m)
    st = pg_insert(M).values(business_id=biz["id"], data=m)
    conn.execute(st.on_conflict_do_update(index_elements=[M.c.business_id], set_={"data": m, "updated_at": func.now()}))
    log(conn, biz["id"], "cafe.menu", actor, biz["id"], {"what": what})
    return m


def _lock(conn: Connection, biz: dict) -> dict:
    """Read the menu for a change, one change at a time per café."""
    conn.execute(select(func.pg_advisory_xact_lock(func.hashtext("cafe:" + str(biz["id"])))))
    return menu(conn, biz["id"])


def _find(lst: list, sid: str, what: str) -> dict:
    for x in lst:
        if x.get("id") == sid:
            return x
    raise NotFound(what)


def _names(data: dict, n: int = 60) -> tuple[str, str]:
    name = _txt(data.get("name"), n)
    if not name:
        raise Invalid("ponga un nombre · add a name", "name")
    return name, _txt(data.get("name_en"), n)


def save_cat(conn: Connection, biz: dict, actor: str, data: dict, cat_id: str | None = None) -> dict:
    m = _lock(conn, biz)
    name, name_en = _names(data)
    kind = str(data.get("kind") or "")
    if kind not in ("drink", "food", "snack"):                 # old form: the ☕ checkbox only
        kind = "food" if str(data.get("food") or "") in ("1", "on", "true", "True") else "drink"
    food, snack = kind == "food", kind == "snack"
    if cat_id:
        c = _find(m["cats"], cat_id, "category")
        c.update(name=name, name_en=name_en, food=food, snack=snack)
    else:
        if len(m["cats"]) >= MAX_CATS:
            raise Invalid(f"hasta {MAX_CATS} categorías · up to {MAX_CATS} categories", "name")
        m["cats"].append({"id": _sid(), "name": name, "name_en": name_en, "food": food, "snack": snack})
    return _save(conn, biz, actor, m, "cat")


def del_cat(conn: Connection, biz: dict, actor: str, cat_id: str) -> dict:
    m = _lock(conn, biz)
    _find(m["cats"], cat_id, "category")
    if any(i.get("cat") == cat_id for i in m["items"]):
        raise Invalid("primero mueva o borre sus productos · move or delete its items first", "cat")
    m["cats"] = [c for c in m["cats"] if c["id"] != cat_id]
    return _save(conn, biz, actor, m, "cat_deleted")


def save_extra(conn: Connection, biz: dict, actor: str, data: dict, extra_id: str | None = None) -> dict:
    m = _lock(conn, biz)
    name, name_en = _names(data, 40)
    p = price(biz, data.get("price"))
    on = str(data.get("on", "1")) in ("1", "on", "true", "True")
    if extra_id:
        x = _find(m["extras"], extra_id, "extra")
        x.update(name=name, name_en=name_en, price_minor=p, on=on)
    else:
        if len(m["extras"]) >= MAX_EXTRAS:
            raise Invalid(f"hasta {MAX_EXTRAS} extras · up to {MAX_EXTRAS} extras", "name")
        m["extras"].append({"id": _sid(), "name": name, "name_en": name_en, "price_minor": p, "on": True})
    return _save(conn, biz, actor, m, "extra")


def del_extra(conn: Connection, biz: dict, actor: str, extra_id: str) -> dict:
    m = _lock(conn, biz)
    _find(m["extras"], extra_id, "extra")
    m["extras"] = [x for x in m["extras"] if x["id"] != extra_id]
    for it in m["items"]:
        it["extras"] = [e for e in it.get("extras", []) if e != extra_id]
    return _save(conn, biz, actor, m, "extra_deleted")


def _sizes(biz: dict, data: dict) -> list[dict]:
    """size_name_0 / size_name_en_0 / size_price_0 … up to 5; a row without a price is skipped; at least one."""
    out = []
    for i in range(MAX_SIZES):
        p = price(biz, data.get(f"size_price_{i}"), f"size_price_{i}", allow_blank=True)
        if p is None:
            continue
        out.append({"name": _txt(data.get(f"size_name_{i}"), 30), "name_en": _txt(data.get(f"size_name_en_{i}"), 30), "price_minor": p})
    if not out:
        raise Invalid("ponga al menos un precio · add at least one price", "size_price_0")
    if len(out) > 1 and any(not s["name"] for s in out):
        raise Invalid("con varios tamaños, ponga el nombre de cada uno · name each size", "size_name_0")
    return out


def save_item(conn: Connection, biz: dict, actor: str, data: dict, item_id: str | None = None) -> dict:
    m = _lock(conn, biz)
    name, name_en = _names(data)
    cat = str(data.get("cat") or "")
    _find(m["cats"], cat, "category")
    temp = str(data.get("temp") or "")
    if temp not in TEMPS:
        raise Invalid("caliente, frío o ambos · hot, cold or both", "temp")
    ext_ids = {x["id"] for x in m["extras"]}
    extras = [e for e in (data.get("extras") or []) if e in ext_ids][:MAX_EXTRAS]
    vals = {"cat": cat, "name": name, "name_en": name_en, "desc": _txt(data.get("desc"), 160), "desc_en": _txt(data.get("desc_en"), 160),
            "sizes": _sizes(biz, data), "temp": temp, "extras": extras,
            "free_with_food": str(data.get("free_with_food") or "") in ("1", "on", "true", "True"),
            "on": str(data.get("on", "1")) in ("1", "on", "true", "True")}
    if item_id:
        it = _find(m["items"], item_id, "item")
        it.update(vals)
    else:
        if len(m["items"]) >= MAX_ITEMS:
            raise Invalid(f"hasta {MAX_ITEMS} productos · up to {MAX_ITEMS} items", "name")
        m["items"].append({"id": _sid(), "photo": None, **vals})
    return _save(conn, biz, actor, m, "item")


def toggle_item(conn: Connection, biz: dict, actor: str, item_id: str) -> dict:
    m = _lock(conn, biz)
    it = _find(m["items"], item_id, "item")
    it["on"] = not it.get("on", True)
    return _save(conn, biz, actor, m, "item_on" if it["on"] else "item_off")


def move_item(conn: Connection, biz: dict, actor: str, item_id: str, step: int) -> dict:
    """Up or down among the items of its own category (the order the website, register and WhatsApp show)."""
    m = _lock(conn, biz)
    it = _find(m["items"], item_id, "item")
    same = [i for i, x in enumerate(m["items"]) if x.get("cat") == it["cat"]]
    pos = same.index(m["items"].index(it))
    to = pos + (1 if step > 0 else -1)
    if 0 <= to < len(same):
        a, b = same[pos], same[to]
        m["items"][a], m["items"][b] = m["items"][b], m["items"][a]
    return _save(conn, biz, actor, m, "item_moved")


def del_item(conn: Connection, biz: dict, actor: str, item_id: str) -> dict:
    m = _lock(conn, biz)
    it = _find(m["items"], item_id, "item")
    m["items"] = [x for x in m["items"] if x["id"] != item_id]
    if it.get("photo"):
        conn.execute(PH.delete().where(PH.c.business_id == biz["id"], PH.c.id == UUID(it["photo"])))
    return _save(conn, biz, actor, m, "item_deleted")


def set_photo(conn: Connection, biz: dict, actor: str, item_id: str, raw: bytes) -> dict:
    """Re-encoded (Pillow, JPEG, 1200 px) so only a picture is ever kept and served; the old one is removed."""
    from PIL import Image
    if not raw or len(raw) > PHOTO_MAX:
        raise Invalid("una foto de hasta 6 MB · a photo up to 6 MB", "photo")
    try:
        im = Image.open(io.BytesIO(raw))
        im.thumbnail((1200, 1200))
        out = io.BytesIO()
        im.convert("RGB").save(out, "JPEG", quality=84)
    except Exception:                                          # noqa: BLE001 — not a picture
        raise Invalid("eso no es una foto · that's not a photo", "photo") from None
    m = _lock(conn, biz)
    it = _find(m["items"], item_id, "item")
    new = conn.execute(insert(PH).values(business_id=biz["id"], mime="image/jpeg", data=out.getvalue()).returning(PH.c.id)).scalar()
    if it.get("photo"):
        conn.execute(PH.delete().where(PH.c.business_id == biz["id"], PH.c.id == UUID(it["photo"])))
    it["photo"] = str(new)
    return _save(conn, biz, actor, m, "photo")


def photo(conn: Connection, photo_id: UUID) -> tuple[bytes, str, UUID]:
    r = conn.execute(select(PH.c.data, PH.c.mime, PH.c.business_id).where(PH.c.id == photo_id)).first()
    if not r:
        raise NotFound("photo")
    return r.data, r.mime, r.business_id


def save_orders(conn: Connection, biz: dict, actor: str, data: dict) -> dict:
    """How people can order: to go, in the lounge, delivery zones (fee + minimum), the transfer account text."""
    m = _lock(conn, biz)
    zones = []
    for i in range(MAX_ZONES):
        nm = _txt(data.get(f"zone_name_{i}"), 40)
        if not nm:
            continue
        zones.append({"id": f"z{i}", "name": nm, "name_en": _txt(data.get(f"zone_name_en_{i}"), 40),
                      "fee_minor": price(biz, data.get(f"zone_fee_{i}") or "0", f"zone_fee_{i}"),
                      "min_minor": price(biz, data.get(f"zone_min_{i}") or "0", f"zone_min_{i}")})
    on = lambda k: str(data.get(k) or "") in ("1", "on", "true", "True")   # noqa: E731
    wa = ""
    if str(data.get("wa") or "").strip():                      # cafe06: the café's own WhatsApp (customers send their order there)
        try:
            wa = phones.e164(str(data.get("wa")), packs.country(biz["country"]))
        except phones.BadPhone:
            raise Invalid("el WhatsApp del café a 10 dígitos · the café's WhatsApp, 10 digits", "wa") from None
    m["orders"] = {"pickup": on("pickup"), "sala": on("sala"), "delivery": on("delivery") and bool(zones), "zones": zones,
                   "transfer": str(data.get("transfer") or "").strip()[:300], "wa": wa}
    return _save(conn, biz, actor, m, "orders")


# ---------------------------------------------------------------- what the website / register shows
def _photo_url(base: str, pid) -> str | None:
    return f"{base}/c/foto/{pid}" if pid else None


def public(biz: dict, m: dict, base: str) -> dict:
    """The menu as the website shows it: only items switched on, in categories that have some; never costs or ids of others."""
    loc = packs.country(biz["country"]).locale
    fm = lambda n: money.fmt(int(n), biz["currency"], locale=loc)        # noqa: E731
    ext = {x["id"]: x for x in m["extras"] if x.get("on", True)}
    cats = []
    for c in m["cats"]:
        its = [i for i in m["items"] if i.get("cat") == c["id"] and i.get("on", True)]
        if not its:
            continue
        cats.append({"id": c["id"], "name": c["name"], "name_en": c.get("name_en") or "", "food": bool(c.get("food")),
                     "items": [{"id": i["id"], "name": i["name"], "name_en": i.get("name_en") or "", "desc": i.get("desc") or "",
                                "desc_en": i.get("desc_en") or "", "photo": _photo_url(base, i.get("photo")), "temp": i.get("temp") or "",
                                "free_with_food": bool(i.get("free_with_food")),
                                "sizes": [{**s, "price": fm(s["price_minor"])} for s in i["sizes"]],
                                "extras": [{"id": e, "name": ext[e]["name"], "name_en": ext[e].get("name_en") or "",
                                            "price_minor": ext[e]["price_minor"], "price": fm(ext[e]["price_minor"])}
                                           for e in i.get("extras", []) if e in ext]} for i in its]})
    o = m["orders"]
    lo = loyalty(m)
    pls = [{"id": x["id"], "name": x["name"], "name_en": x["name_en"], "price_minor": x["price_minor"], "price": fm(x["price_minor"]),
            "days": x["days"], "free": x["free"], "discount_pct": x["discount_bp"] / 100, "cooldown_min": x["cooldown_min"]}
           for x in plans(m) if x["on"] and x["price_minor"]]
    return {"passes": pls, "loyalty": lo, "business": biz["name"], "slug": biz.get("slug"), "currency": biz["currency"], "categories": cats,
            "orders": {"pickup": bool(o.get("pickup")), "sala": bool(o.get("sala")), "delivery": bool(o.get("delivery")),
                       "transfer": bool(o.get("transfer")), "wa": re.sub(r"[^0-9]", "", o.get("wa") or ""),
                       "zones": [{"id": z["id"], "name": z["name"], "name_en": z.get("name_en") or "", "fee_minor": z["fee_minor"],
                                  "min_minor": z["min_minor"], "fee": fm(z["fee_minor"]), "min": fm(z["min_minor"])}
                                 for z in o.get("zones", [])]}}


def price_lines(m: dict, picks: list, lang: str = "es") -> dict:
    """picks = [{"item", "size", "temp", "extras": [ids], "qty"}] -> server-priced lines + the free Americanos.
    Anything not on the menu (or switched off) is refused, not guessed."""
    if not isinstance(picks, list) or not picks:
        raise Invalid("el pedido está vacío · the order is empty", "lines")
    if len(picks) > MAX_LINES:
        raise Invalid(f"hasta {MAX_LINES} renglones · up to {MAX_LINES} lines", "lines")
    items = {i["id"]: i for i in m["items"] if i.get("on", True)}
    cats = {c["id"]: c for c in m["cats"]}
    ext = {x["id"]: x for x in m["extras"] if x.get("on", True)}
    en = lang == "en"
    lines, food, free_cands = [], 0, []
    for p in picks:
        if not isinstance(p, dict):
            raise Invalid("pedido inválido · bad order", "lines")
        it = items.get(str(p.get("item") or ""))
        if not it:
            raise Invalid("un producto ya no está en el menú · an item is no longer on the menu", "lines")
        try:
            si, qty = int(p.get("size") or 0), int(p.get("qty") or 1)
        except (TypeError, ValueError):
            raise Invalid("pedido inválido · bad order", "lines") from None
        if not 0 <= si < len(it["sizes"]) or not 1 <= qty <= MAX_QTY:
            raise Invalid("pedido inválido · bad order", "lines")
        size = it["sizes"][si]
        temp = str(p.get("temp") or "")
        if it.get("temp") == "both":
            if temp not in ("hot", "cold"):
                temp = "hot"
        else:
            temp = it.get("temp") or ""
        picked, want = [], p.get("extras") or []
        if not isinstance(want, list):
            raise Invalid("pedido inválido · bad order", "lines")
        for e in want[:MAX_EXTRAS]:
            if e not in it.get("extras", []) or e not in ext:
                raise Invalid("un extra ya no está disponible · an extra is no longer available", "lines")
            if e not in picked:
                picked.append(e)
        unit = size["price_minor"] + sum(ext[e]["price_minor"] for e in picked)
        nm = (it.get("name_en") if en else "") or it["name"]
        bits = [((size.get("name_en") if en else "") or size.get("name") or "")] if len(it["sizes"]) > 1 else []
        if temp:
            bits.append({"hot": ("Hot" if en else "Caliente"), "cold": ("Iced" if en else "Frío")}[temp])
        bits += [((ext[e].get("name_en") if en else "") or ext[e]["name"]) for e in picked]
        desc = nm + (" (" + ", ".join(b for b in bits if b) + ")" if any(bits) else "")
        line = {"item": it["id"], "description": desc[:200], "qty": qty, "unit_minor": unit, "free_minor": 0,
                "base_minor": it["sizes"][0]["price_minor"], "drink": not (cats.get(it["cat"], {}).get("food") or cats.get(it["cat"], {}).get("snack")),
                "regular": bool(it.get("free_with_food"))}
        lines.append(line)
        if cats.get(it["cat"], {}).get("food"):
            food += qty
        if it.get("free_with_food"):
            free_cands.append((line, size["price_minor"]))
    free = 0
    for line, base in free_cands:                              # one free per food item, the base size price only
        if food <= 0:
            break
        n = min(line["qty"], food)
        food -= n
        line["free_minor"] = n * base
        line["free_n"] = n
        free += n * base
    subtotal = sum(ln["qty"] * ln["unit_minor"] for ln in lines)
    return {"lines": lines, "subtotal_minor": subtotal, "free_minor": free}


# ---------------------------------------------------------------- the register (the business's own pos_sales)
def _pos_lines(lines: list[dict], fee_minor: int, lang: str) -> list[dict]:
    out = [{"description": ln["description"], "qty": ln["qty"], "unit_minor": ln["unit_minor"]} for ln in lines if ln["unit_minor"] > 0]
    if fee_minor:
        out.append({"description": "Delivery" if lang == "en" else "Entrega", "qty": 1, "unit_minor": fee_minor})
    return out


def ring(biz: dict, actor: str, picks: list, pay: str, *, cash_given_minor: int | None = None, note: str = "",
         user_id: UUID | None = None, lang: str = "es", phone: str | None = None, use_pass: bool = False,
         redeem: bool = False) -> dict:
    """A sale at the counter: priced here, saved in the register (the day close counts it). -> the pos sale, with
    sale["cafe"] = what the pass and the stamps did. A customer's phone (optional) earns stamps; «use the pass» gives
    the pass's free regular Americano (smallest size, once per cooldown) and its % off the rest; «redeem» makes one
    drink free for `need` stamps. Every amount is worked out here, from the menu and the customer's own records."""
    from . import pos as POS
    if pay not in PAYS:
        raise Invalid("efectivo, tarjeta o transferencia · cash, card or transfer", "pay")
    ph = norm_phone(biz, phone) if (phone or "").strip() else None
    if (use_pass or redeem) and not ph:
        raise Invalid("escriba el celular del cliente · type the customer's phone", "phone")
    with db.tx() as conn:
        m = menu(conn, biz["id"])
        p = price_lines(m, picks, lang)
        perks = _perks(conn, biz, m, p, ph, use_pass, redeem)
    lines = _pos_lines(p["lines"], 0, lang)
    if not lines:
        raise Invalid("el pedido está vacío · the order is empty", "lines")
    disc = p["free_minor"] + perks["pass_free"] + perks["pass_disc"] + perks["loyal_free"]
    sale = POS.sell(biz, actor, lines=lines, method=POS_METHOD[pay], discount_minor=disc,
                    cash_given_minor=cash_given_minor if pay == "efectivo" else None, note=note[:300], user_id=user_id)
    if ph:
        try:
            with db.tx() as conn:
                _record(conn, biz, actor, sale, ph, perks, m)
        except Invalid:
            with db.tx() as conn:                              # the stamps were spent at the same moment: this sale is undone
                POS.void(conn, biz, actor, sale["id"], "sellos ya usados")
            raise
    left = None
    if ph:
        with db.tx() as conn:
            left = stamps(conn, biz["id"], ph)
    sale["cafe"] = {**{k: v for k, v in perks.items() if k != "pass_id"}, "phone": ph, "stamps": left, "need": loyalty(m)["need"]}
    return sale


# ---------------------------------------------------------------- orders (website, WhatsApp, the sofa)
def _num(conn: Connection, business_id: UUID) -> int:
    conn.execute(select(func.pg_advisory_xact_lock(func.hashtext("cafeord:" + str(business_id)))))
    return conn.execute(select(func.coalesce(func.max(O.c.number), 0) + 1).where(O.c.business_id == business_id)).scalar()


def place(biz: dict, data: dict, *, source: str = "web", lang: str = "es") -> dict:
    """A customer's order. Name + a phone are needed (we answer on WhatsApp); the mode must be one the café offers."""
    if source not in ("web", "whatsapp", "counter"):
        raise Invalid("origen · source", "source")
    name = _txt(data.get("name"), 120)
    if not name:
        raise Invalid("su nombre · your name", "name")
    raw = str(data.get("phone") or "")
    try:
        phone = phones.e164(raw, packs.country(biz["country"]))
    except phones.BadPhone:
        raise Invalid("su WhatsApp (10 dígitos) · your WhatsApp (10 digits)", "phone") from None
    mode, pay = str(data.get("mode") or ""), str(data.get("pay") or "")
    if pay not in PAYS:
        raise Invalid("efectivo, tarjeta o transferencia · cash, card or transfer", "pay")
    with db.tx() as conn:
        m = menu(conn, biz["id"])
        o = m["orders"]
        if mode not in MODES or (mode == "llevar" and not o.get("pickup")) or (mode == "sala" and not o.get("sala")) \
                or (mode == "entrega" and not o.get("delivery")):
            raise Invalid("esa forma de pedir no está disponible · that way of ordering isn't available", "mode")
        if pay == "transferencia" and not o.get("transfer"):
            raise Invalid("la transferencia todavía no está disponible · transfer isn't available yet", "pay")
        p = price_lines(m, data.get("lines"), lang)
        fee, detail = 0, _txt(data.get("detail"), 300)
        if mode == "entrega":
            z = next((z for z in o.get("zones", []) if z["id"] == str(data.get("zone") or "")), None)
            if not z:
                raise Invalid("elija la zona de entrega · pick the delivery zone", "zone")
            if p["subtotal_minor"] - p["free_minor"] < z["min_minor"]:
                raise Invalid("no llega al mínimo de esa zona · below that zone's minimum", "zone")
            fee = z["fee_minor"]
            detail = _txt(f"{z['name']} · {detail}", 300) if detail else z["name"]
        due = p["subtotal_minor"] - p["free_minor"] + fee
        ref = secrets.randbelow(99) + 1 if pay == "transferencia" and due > 99 else 0
        cash = None
        if pay == "efectivo" and str(data.get("cash") or "").strip():
            cash = price(biz, data.get("cash"), "cash")
            if cash < due:
                raise Invalid("con eso no alcanza · that doesn't cover it", "cash")
        open_n = conn.execute(select(func.count()).select_from(O).where(O.c.business_id == biz["id"],
                                                                       O.c.status.in_(("nuevo", "preparando", "listo")))).scalar()
        if open_n >= MAX_OPEN:
            raise Invalid("demasiados pedidos abiertos, intente en un momento · too many open orders, try again shortly", "lines")
        row = dict(conn.execute(insert(O).values(
            business_id=biz["id"], number=_num(conn, biz["id"]), source=source, mode=mode, pay=pay, name=name, phone=phone,
            detail=detail, lines=p["lines"], subtotal_minor=p["subtotal_minor"], free_minor=p["free_minor"], fee_minor=fee,
            ref_minor=ref, total_minor=due - ref, cash_given_minor=cash, note=_txt(data.get("note"), 300), day=today(biz)
        ).returning(O)).mappings().one())
        log(conn, biz["id"], "cafe.order", source, row["id"], {"number": row["number"], "total_minor": row["total_minor"], "mode": mode})
    try:
        from . import push
        push.notify(biz["id"], biz["name"], f"☕ #{row['number']} {name}: {money.to_major(row['total_minor'], biz['currency'])}", "/cafe")
    except Exception:                                          # noqa: BLE001 — a missed notice never loses the order
        pass
    return row


def orders(conn: Connection, business_id: UUID, *, open_only: bool = True, day: date | None = None, limit: int = 200) -> list[dict]:
    q = select(O).where(O.c.business_id == business_id)
    if open_only:
        q = q.where(O.c.status.in_(("nuevo", "preparando", "listo")) | ((O.c.status == "entregado") & O.c.paid.is_(False)))
    if day:
        q = q.where(O.c.day == day)
    return [dict(r) for r in conn.execute(q.order_by(O.c.number).limit(limit)).mappings()]


def get_order(conn: Connection, business_id: UUID, order_id: UUID, lock: bool = False) -> dict:
    q = select(O).where(O.c.business_id == business_id, O.c.id == order_id)
    r = conn.execute(q.with_for_update() if lock else q).mappings().first()
    if not r:
        raise NotFound("order")
    return dict(r)


def advance(conn: Connection, biz: dict, actor: str, order_id: UUID, to: str) -> dict:
    """nuevo → preparando → listo → entregado (forward only), or cancelado while nothing was charged."""
    o = get_order(conn, biz["id"], order_id, lock=True)
    if to == "cancelado":
        if o["paid"]:
            raise Invalid("ya está cobrado: anúlelo en el corte · already charged: void it in the day close", "status")
        if o["status"] in ("entregado", "cancelado"):
            raise Invalid("ya no se puede cancelar · can't cancel it now", "status")
    elif to not in FLOW or o["status"] not in FLOW or FLOW.index(to) <= FLOW.index(o["status"]):
        raise Invalid("ese paso no sigue · that step doesn't follow", "status")
    conn.execute(update(O).where(O.c.id == o["id"]).values(status=to, updated_at=func.now()))
    log(conn, biz["id"], "cafe.order_status", actor, o["id"], {"number": o["number"], "status": to})
    return get_order(conn, biz["id"], order_id)


def charge(biz: dict, actor: str, order_id: UUID, *, user_id: UUID | None = None, cash_given_minor: int | None = None) -> dict:
    """The money is in (cash collected, the card machine, a transfer the café saw in its OWN bank): the order becomes
    a sale in the register, once. -> the order."""
    from . import pos as POS
    with db.tx() as conn:
        o = get_order(conn, biz["id"], order_id)
    if o["paid"] or o["status"] == "cancelado":
        raise Invalid("ya está cobrado o cancelado · already charged or cancelled", "paid")
    lang = "es"
    lines = _pos_lines(o["lines"], o["fee_minor"], lang)
    given = cash_given_minor if cash_given_minor is not None else o["cash_given_minor"]
    sale = POS.sell(biz, actor, lines=lines, method=POS_METHOD[o["pay"]], discount_minor=o["free_minor"] + o["ref_minor"],
                    cash_given_minor=given if o["pay"] == "efectivo" else None, note=f"Pedido #{o['number']} · {o['name']}"[:300],
                    user_id=user_id)
    with db.tx() as conn:
        n = conn.execute(update(O).where(O.c.id == o["id"], O.c.paid.is_(False), O.c.status != "cancelado")
                         .values(paid=True, sale_id=sale["id"], updated_at=func.now())).rowcount
        if n == 1:
            log(conn, biz["id"], "cafe.order_paid", actor, o["id"], {"number": o["number"], "sale": sale["number"]})
            earn = _earned(o["lines"])
            if earn and o["phone"]:
                conn.execute(insert(ST).values(business_id=biz["id"], phone=o["phone"], delta=earn, sale_id=sale["id"], order_id=o["id"]))
            return get_order(conn, biz["id"], order_id)
    with db.tx() as conn:                                      # someone charged (or cancelled) it at the same moment: this sale
        POS.void(conn, biz, actor, sale["id"], "doble cobro del mismo pedido")   # is undone in its own transaction, then refused
    raise Invalid("ya estaba cobrado · it was already charged", "paid")


def wa_text(biz: dict, o: dict, transfer: str, lang: str = "es") -> str:
    """What the café sends the customer by WhatsApp (staff taps it; nothing is sent by itself)."""
    amt = money.fmt(o["total_minor"], biz["currency"], locale=packs.country(biz["country"]).locale)
    first = o["name"].split(" ")[0]
    if lang == "en":
        s = f"Hi {first}! Order #{o['number']} at {biz['name']}: {amt}."
        if o["pay"] == "transferencia" and transfer:
            s += f" Please transfer exactly {amt} to: {transfer}. The exact amount is how we find your payment."
        elif o["pay"] == "tarjeta":
            s += " You pay by card on our terminal " + ("on delivery." if o["mode"] == "entrega" else "at pickup.")
        return s
    s = f"¡Hola {first}! Pedido #{o['number']} en {biz['name']}: {amt}."
    if o["pay"] == "transferencia" and transfer:
        s += f" Transfiere exactamente {amt} a: {transfer}. Con el monto exacto encontramos tu pago."
    elif o["pay"] == "tarjeta":
        s += " Pagas con tarjeta en nuestra terminal al " + ("recibir." if o["mode"] == "entrega" else "recoger.")
    return s


def ready_text(biz: dict, o: dict, lang: str = "es") -> str:
    first = o["name"].split(" ")[0]
    if o["mode"] == "entrega":
        return f"{first}, your order #{o['number']} is on the way." if lang == "en" else f"{first}, tu pedido #{o['number']} va en camino."
    return f"{first}, your order #{o['number']} is ready." if lang == "en" else f"{first}, tu pedido #{o['number']} está listo."


def to_cafe_text(biz: dict, o: dict, lang: str = "es") -> str:
    """cafe06: what the CUSTOMER sends the café by WhatsApp after ordering on the website (their own tap, from their phone)."""
    amt = money.fmt(o["total_minor"], biz["currency"], locale=packs.country(biz["country"]).locale)
    en = lang == "en"
    how = {"llevar": ("To go", "Para llevar"), "sala": ("La Sala", "La Sala"), "entrega": ("Delivery", "Entrega")}[o["mode"]][0 if en else 1]
    pay = {"efectivo": ("cash", "efectivo"), "tarjeta": ("card", "tarjeta"), "transferencia": ("transfer", "transferencia")}[o["pay"]][0 if en else 1]
    items = "\n".join(f"{ln['qty']}× {ln['description']}" for ln in o["lines"])
    head = f"Hi! I'm {o['name']}, order #{o['number']}" if en else f"¡Hola! Soy {o['name']}, pedido #{o['number']}"
    tail = f"{how}{' · ' + o['detail'] if o['detail'] else ''} · {pay} · Total {amt}"
    return f"{head}\n{items}\n{tail}"


def status_public(conn: Connection, business_id: UUID, order_id: UUID) -> dict:
    """cafe06: what the customer's page shows while they wait (the order id is the secret; no name, no phone)."""
    o = get_order(conn, business_id, order_id)
    return {"number": o["number"], "status": o["status"], "paid": bool(o["paid"]), "mode": o["mode"], "pay": o["pay"]}


def wa_link(phone: str, text: str) -> str:
    from urllib.parse import quote
    return f"https://wa.me/{re.sub(r'[^0-9]', '', phone or '')}?text={quote(text)}"


# ---------------------------------------------------------------- cafe03 (v0.77.0): passes and loyalty
"""Plans live in the menu document (data["passes"]), edited by the owner: name, price, days, «includes the regular Americano»,
% off the rest, minutes between free Americanos, on/off. A pass sold keeps a SNAPSHOT of its plan (a later price or
perk change never changes a pass already paid). A renewal starts the day after the current one ends. Loyalty
(data["loyalty"] = {on, need}): every drink paid in full earns one stamp on the customer's phone; `need` stamps buy one
free drink (the dearest drink of that sale). Stamps are a ledger (+n / −need), never a counter that can drift."""
PLAN_MAX, NEED_MIN, NEED_MAX = 6, 3, 30


def _plan_norm(x: dict) -> dict:
    return {"id": str(x.get("id") or _sid())[:12], "name": _txt(x.get("name"), 40), "name_en": _txt(x.get("name_en"), 40),
            "price_minor": int(x.get("price_minor") or 0), "days": max(1, min(int(x.get("days") or 30), 366)),
            "free": bool(x.get("free")), "discount_bp": max(0, min(int(x.get("discount_bp") or 0), 10_000)),
            "cooldown_min": max(0, min(int(x.get("cooldown_min") if x.get("cooldown_min") is not None else 45), 1440)),
            "on": bool(x.get("on", True))}


def plans(m: dict) -> list[dict]:
    return [_plan_norm(x) for x in (m.get("passes") or []) if isinstance(x, dict)]


def loyalty(m: dict) -> dict:
    lo = m.get("loyalty") if isinstance(m.get("loyalty"), dict) else {}
    return {"on": bool(lo.get("on", False)), "need": max(NEED_MIN, min(int(lo.get("need") or 10), NEED_MAX))}


def save_plan(conn: Connection, biz: dict, actor: str, data: dict, plan_id: str | None = None) -> dict:
    m = _lock(conn, biz)
    pls = plans(m)
    name, name_en = _names(data, 40)
    try:
        days = int(str(data.get("days") or "30").strip())
        pct = float(str(data.get("discount") or "0").replace("%", "").strip() or 0)
        cool = int(str(data.get("cooldown") or "45").strip())
    except ValueError:
        raise Invalid("revise días, % y minutos · check days, % and minutes", "days") from None
    if not 1 <= days <= 366 or not 0 <= pct <= 100 or not 0 <= cool <= 1440:
        raise Invalid("días 1–366, descuento 0–100 %, minutos 0–1440 · days 1–366, 0–100 %, 0–1440 min", "days")
    vals = {"name": name, "name_en": name_en, "price_minor": price(biz, data.get("price")), "days": days,
            "free": str(data.get("free") or "") in ("1", "on", "true", "True"), "discount_bp": round(pct * 100), "cooldown_min": cool,
            "on": str(data.get("on", "1")) in ("1", "on", "true", "True")}
    if plan_id:
        cur = next((x for x in pls if x["id"] == plan_id), None)
        if not cur:
            raise NotFound("plan")
        cur.update(vals)
    else:
        if len(pls) >= PLAN_MAX:
            raise Invalid(f"hasta {PLAN_MAX} planes · up to {PLAN_MAX} plans", "name")
        pls.append(_plan_norm({"id": _sid(), **vals}))
    m["passes"] = pls
    return _save(conn, biz, actor, m, "pass_plan")


def save_loyalty(conn: Connection, biz: dict, actor: str, data: dict) -> dict:
    m = _lock(conn, biz)
    try:
        need = int(str(data.get("need") or "10").strip())
    except ValueError:
        raise Invalid(f"sellos: {NEED_MIN}–{NEED_MAX} · stamps: {NEED_MIN}–{NEED_MAX}", "need") from None
    if not NEED_MIN <= need <= NEED_MAX:
        raise Invalid(f"sellos: {NEED_MIN}–{NEED_MAX} · stamps: {NEED_MIN}–{NEED_MAX}", "need")
    m["loyalty"] = {"on": str(data.get("on") or "") in ("1", "on", "true", "True"), "need": need}
    return _save(conn, biz, actor, m, "loyalty")


def norm_phone(biz: dict, raw) -> str:
    try:
        return phones.e164(str(raw or ""), packs.country(biz["country"]))
    except phones.BadPhone:
        raise Invalid("celular a 10 dígitos · a 10-digit phone", "phone") from None


def stamps(conn: Connection, business_id: UUID, phone: str) -> int:
    return int(conn.execute(select(func.coalesce(func.sum(ST.c.delta), 0)).where(ST.c.business_id == business_id, ST.c.phone == phone)).scalar())


def active_pass(conn: Connection, biz: dict, phone: str, day: date | None = None) -> dict | None:
    d = day or today(biz)
    r = conn.execute(select(PS_).where(PS_.c.business_id == biz["id"], PS_.c.phone == phone, PS_.c.starts_on <= d, PS_.c.ends_on >= d)
                     .order_by(PS_.c.ends_on.desc())).mappings().first()
    return dict(r) if r else None


def _last_free(conn: Connection, pass_id: UUID):
    return conn.execute(select(func.max(PU.c.used_at)).where(PU.c.pass_id == pass_id, PU.c.kind == "free")).scalar()


def customer(conn: Connection, biz: dict, phone: str) -> dict:
    """What the register shows for a phone: the pass (photo, plan, until, can the free Americano be given now) and stamps."""
    ph = norm_phone(biz, phone)
    m = menu(conn, biz["id"])
    lo = loyalty(m)
    ps = active_pass(conn, biz, ph)
    out = {"phone": ph, "stamps": stamps(conn, biz["id"], ph), "need": lo["need"], "loyalty": lo["on"], "pass": None}
    out["can_redeem"] = lo["on"] and out["stamps"] >= lo["need"]
    if ps:
        last = _last_free(conn, ps["id"])
        wait = 0
        if ps["free"] and last is not None:
            left = ps["cooldown_min"] * 60 - (datetime.now(timezone.utc) - last).total_seconds()
            wait = max(0, int(left // 60) + (1 if left % 60 else 0))
        out["pass"] = {"id": str(ps["id"]), "plan": ps["plan_name"], "name": ps["name"], "ends_on": ps["ends_on"].isoformat(),
                       "free": ps["free"], "discount_bp": ps["discount_bp"], "wait_min": wait, "photo": bool(ps["photo"])}
    return out


def _perks(conn: Connection, biz: dict, m: dict, p: dict, ph: str | None, use_pass: bool, redeem: bool) -> dict:
    """The pass and the stamps on one sale, in this order: free regular Americano (smallest size, once per cooldown),
    % off what is still paid, then one free drink for `need` stamps (the dearest drink unit still paid)."""
    out = {"pass_id": None, "pass_free": 0, "pass_disc": 0, "loyal_free": 0, "redeemed": 0, "earn": 0, "notes": []}
    if not ph:
        return out
    paid_units = []                                            # (unit_minor, line) for each unit not already free with food
    for ln in p["lines"]:
        paid_units += [(ln["unit_minor"], ln)] * (ln["qty"] - min(ln.get("free_n", 0), ln["qty"]))
    disc_bp = 0
    if use_pass:
        ps = active_pass(conn, biz, ph)
        if not ps:
            raise Invalid("ese celular no tiene un pase vigente · no active pass for that phone", "phone")
        out["pass_id"] = ps["id"]
        if ps["free"]:
            last = _last_free(conn, ps["id"])
            ready = last is None or (datetime.now(timezone.utc) - last).total_seconds() >= ps["cooldown_min"] * 60
            k = next((i for i, (u, ln) in enumerate(paid_units) if ln.get("regular")), None)
            if k is not None and ready:
                u, ln = paid_units.pop(k)
                out["pass_free"] = min(u, ln["base_minor"])
                if u > ln["base_minor"]:                      # a bigger size or extras: they pay the difference
                    paid_units.append((u - ln["base_minor"], ln))
            elif k is not None:
                out["notes"].append("cooldown")
        disc_bp = ps["discount_bp"]
    lo = loyalty(m)
    if redeem:
        if not lo["on"]:
            raise Invalid("la lealtad está apagada · loyalty is off", "redeem")
        if stamps(conn, biz["id"], ph) < lo["need"]:
            raise Invalid("aún no junta los sellos · not enough stamps yet", "redeem")
        drinks = sorted([(u, ln) for u, ln in paid_units if ln.get("drink")], key=lambda x: -x[0])
        if not drinks:
            raise Invalid("agregue una bebida para canjear · add a drink to redeem", "redeem")
        u, ln = drinks[0]
        paid_units.remove((u, ln))
        out["loyal_free"], out["redeemed"] = u, lo["need"]
    if disc_bp:                                                # % off what is still paid (after the free drinks)
        out["pass_disc"] = money.part(sum(u for u, _ in paid_units), disc_bp)
    if lo["on"]:
        out["earn"] = sum(1 for u, ln in paid_units if ln.get("drink"))
    return out


def _record(conn: Connection, biz: dict, actor: str, sale: dict, ph: str, perks: dict, m: dict) -> None:
    if perks["redeemed"]:
        conn.execute(select(func.pg_advisory_xact_lock(func.hashtext("stamps:" + str(biz["id"]) + ph))))
        if stamps(conn, biz["id"], ph) < perks["redeemed"]:
            raise Invalid("esos sellos ya se usaron · those stamps were just used", "redeem")
        conn.execute(insert(ST).values(business_id=biz["id"], phone=ph, delta=-perks["redeemed"], sale_id=sale["id"]))
    if perks["earn"]:
        conn.execute(insert(ST).values(business_id=biz["id"], phone=ph, delta=min(perks["earn"], 100), sale_id=sale["id"]))
    for kind, amt in (("free", perks["pass_free"]), ("discount", perks["pass_disc"])):
        if amt and perks["pass_id"]:
            conn.execute(insert(PU).values(business_id=biz["id"], pass_id=perks["pass_id"], sale_id=sale["id"], kind=kind, amount_minor=amt))
    log(conn, biz["id"], "cafe.perks", actor, sale["id"], {k: perks[k] for k in ("pass_free", "pass_disc", "loyal_free", "earn", "redeemed")})


def _earned(lines: list) -> int:
    """Drinks paid in full on a web order (free ones don't earn)."""
    n = 0
    for ln in lines or []:
        if ln.get("drink"):
            n += max(0, ln["qty"] - ln.get("free_n", 0))
    return min(n, 100)


def sell_pass(biz: dict, actor: str, plan_id: str, *, name: str, phone: str, pay: str, photo: bytes | None = None,
              cash_given_minor: int | None = None, user_id: UUID | None = None) -> dict:
    """A pass at the register: one sale line, then the pass (renewal = the day after the current one ends). -> the pass."""
    from PIL import Image
    from . import pos as POS
    if pay not in PAYS:
        raise Invalid("efectivo, tarjeta o transferencia · cash, card or transfer", "pay")
    name = _txt(name, 120)
    if not name:
        raise Invalid("nombre del cliente · customer's name", "name")
    ph = norm_phone(biz, phone)
    pic = None
    if photo:
        if len(photo) > PHOTO_MAX:
            raise Invalid("una foto de hasta 6 MB · a photo up to 6 MB", "photo")
        try:
            im = Image.open(io.BytesIO(photo))
            im.thumbnail((600, 600))
            out = io.BytesIO()
            im.convert("RGB").save(out, "JPEG", quality=82)
            pic = out.getvalue()
        except Exception:                                      # noqa: BLE001
            raise Invalid("eso no es una foto · that's not a photo", "photo") from None
    with db.tx() as conn:
        pl = next((x for x in plans(menu(conn, biz["id"])) if x["id"] == plan_id and x["on"]), None)
        if not pl or not pl["price_minor"]:
            raise Invalid("elija un plan · pick a plan", "plan")
    sale = POS.sell(biz, actor, lines=[{"description": f"{pl['name']} ({pl['days']} días)", "qty": 1, "unit_minor": pl["price_minor"]}],
                    method=POS_METHOD[pay], cash_given_minor=cash_given_minor if pay == "efectivo" else None,
                    note=f"Pase · {name}"[:300], user_id=user_id)
    try:
        row = _new_pass(biz, actor, pl, name, ph, pic, sale)
    except BaseException:
        with db.tx() as conn:                                  # no pass, no sale: the payment is undone in the register
            POS.void(conn, biz, actor, sale["id"], "no se pudo guardar el pase")
        raise
    row["sale"] = sale
    return row


def _new_pass(biz: dict, actor: str, pl: dict, name: str, ph: str, pic: bytes | None, sale: dict) -> dict:
    with db.tx() as conn:
        conn.execute(select(func.pg_advisory_xact_lock(func.hashtext("pass:" + str(biz["id"]) + ph))))
        last_end = conn.execute(select(func.max(PS_.c.ends_on)).where(PS_.c.business_id == biz["id"], PS_.c.phone == ph)).scalar()
        start = today(biz) if not last_end or last_end < today(biz) else last_end + timedelta(days=1)
        if not pic:                                            # a renewal keeps the photo already on file
            pic = conn.execute(select(PS_.c.photo).where(PS_.c.business_id == biz["id"], PS_.c.phone == ph, PS_.c.photo.is_not(None))
                               .order_by(PS_.c.created_at.desc())).scalar()
        row = dict(conn.execute(insert(PS_).values(
            business_id=biz["id"], plan_id=pl["id"], plan_name=pl["name"], free=pl["free"], discount_bp=pl["discount_bp"],
            cooldown_min=pl["cooldown_min"], name=name, phone=ph, photo=pic, starts_on=start, ends_on=start + timedelta(days=pl["days"] - 1),
            price_minor=pl["price_minor"], sale_id=sale["id"]).returning(PS_)).mappings().one())
        log(conn, biz["id"], "cafe.pass_sold", actor, row["id"], {"plan": pl["name"], "ends_on": row["ends_on"].isoformat()})
    return row


def pass_photo(conn: Connection, business_id: UUID, pass_id: UUID) -> bytes:
    r = conn.execute(select(PS_.c.photo).where(PS_.c.business_id == business_id, PS_.c.id == pass_id)).scalar()
    if not r:
        raise NotFound("photo")
    return r


def passes(conn: Connection, biz: dict, *, soon_days: int = 3) -> dict:
    """Active passes (one row per phone: the latest), the ones ending in the next days, and the top stamp holders."""
    d = today(biz)
    rows = [dict(r) for r in conn.execute(select(PS_.c.id, PS_.c.name, PS_.c.phone, PS_.c.plan_name, PS_.c.starts_on, PS_.c.ends_on,
                                                 (PS_.c.photo.is_not(None)).label("has_photo"))
                                          .where(PS_.c.business_id == biz["id"], PS_.c.ends_on >= d).order_by(PS_.c.ends_on)).mappings()]
    latest: dict = {}
    for r in rows:
        latest[r["phone"]] = r if r["phone"] not in latest or r["ends_on"] > latest[r["phone"]]["ends_on"] else latest[r["phone"]]
    act = sorted(latest.values(), key=lambda r: r["ends_on"])
    for r in act:
        r["days_left"] = (r["ends_on"] - d).days
    top = [dict(r) for r in conn.execute(select(ST.c.phone, func.sum(ST.c.delta).label("n")).where(ST.c.business_id == biz["id"])
                                         .group_by(ST.c.phone).having(func.sum(ST.c.delta) > 0).order_by(func.sum(ST.c.delta).desc()).limit(30)).mappings()]
    return {"active": act, "soon": [r for r in act if r["days_left"] <= soon_days], "top": top}


def renew_text(biz: dict, r: dict, lang: str = "es") -> str:
    first = r["name"].split(" ")[0]
    if lang == "en":
        return f"Hi {first}! Your {r['plan_name']} at {biz['name']} ends on {r['ends_on'].strftime('%d/%m')}. Want to renew it?"
    return f"¡Hola {first}! Tu {r['plan_name']} en {biz['name']} vence el {r['ends_on'].strftime('%d/%m')}. ¿Lo renovamos?"


# ---------------------------------------------------------------- cafe05 (v0.78.0): expenses (Books) and the day's profit
"""Expenses are the business's Books entries (money out), written from the café admin by the owner or the employee, with
a receipt photo; only the owner voids one (kept, with the reason). Cash taken from the register's drawer is marked
(from_drawer), so the day close expects that much less cash. The day's and the month's profit come from Books: register
sales in, expenses out — read where they are, never copied."""
EXP_CATS = ("stock", "supplies", "rent", "staff", "utilities", "marketing", "transport", "fees", "taxes", "other")


def add_expense(conn: Connection, biz: dict, actor: str, data: dict, *, receipt: bytes | None = None, mime: str = "") -> dict:
    from . import books as BK
    from . import files as FL
    cat = str(data.get("category") or "")
    if cat not in EXP_CATS:
        raise Invalid("elija una categoría · pick a category", "category")
    amt = price(biz, data.get("amount"), "amount")
    if not amt:
        raise Invalid("monto mayor a 0 · amount above 0", "amount")
    pay = str(data.get("pay") or "efectivo")
    if pay not in PAYS:
        raise Invalid("efectivo, tarjeta o transferencia · cash, card or transfer", "pay")
    drawer = pay == "efectivo" and str(data.get("drawer") or "") in ("1", "on", "true", "True")
    fid = None
    if receipt:
        f = FL.save(conn, biz, actor, raw=receipt, mime=mime or "image/jpeg", name="recibo", kind="photo")
        fid = f["id"]
    desc = _txt(data.get("description"), 240)
    label = {"efectivo": "Efectivo", "tarjeta": "Tarjeta", "transferencia": "Transferencia"}[pay]
    row = BK.add(conn, biz, actor, direction="out", on_date=data.get("day") or today(biz), amount_minor=amt, category=cat,
                 description=f"{desc} · {label}" if desc else label, file_id=fid)
    if drawer:
        conn.execute(update(db.book_entries).where(db.book_entries.c.id == row["id"]).values(from_drawer=True))
        row["from_drawer"] = True
    return row


def expenses(conn: Connection, biz: dict, start: date, end: date) -> list[dict]:
    BE = db.book_entries
    return [dict(r) for r in conn.execute(select(BE).where(BE.c.business_id == biz["id"], BE.c.direction == "out",
                                                           BE.c.on_date >= start, BE.c.on_date <= end)
                                          .order_by(BE.c.on_date.desc(), BE.c.created_at.desc())).mappings()]


def drawer_out(conn: Connection, biz: dict, day: date) -> int:
    BE = db.book_entries
    return int(conn.execute(select(func.coalesce(func.sum(BE.c.amount_minor), 0)).where(
        BE.c.business_id == biz["id"], BE.c.direction == "out", BE.c.on_date == day, BE.c.from_drawer.is_(True),
        BE.c.voided_at.is_(None), BE.c.currency == biz["currency"])).scalar())


def day_money(conn: Connection, biz: dict, day: date) -> dict:
    """The day: sales (the register's net), expenses (Books, not voided), profit."""
    from . import pos as POS
    s = POS.day_summary(conn, biz, day)
    out = sum(e["amount_minor"] for e in expenses(conn, biz, day, day) if not e["voided_at"] and e["currency"] == biz["currency"])
    return {"sales_minor": s["net_minor"], "expenses_minor": out, "profit_minor": s["net_minor"] - out, "drawer_out_minor": drawer_out(conn, biz, day)}


def close_day(conn: Connection, biz: dict, actor: str, day: date, *, float_minor: int, counted_minor: int, note: str = "") -> dict:
    """The register's day close (pos.close_day) with the cash expenses taken from the drawer: expected = float + cash sales
    − cash refunds − cash paid out of the drawer. The amount paid out is kept with the close."""
    from . import pos as POS
    row = POS.close_day(conn, biz, actor, day, float_minor=float_minor, counted_minor=counted_minor, note=note)
    out = drawer_out(conn, biz, day)
    if out:
        PD = db.pos_days
        tot = dict(row["totals"] or {})
        tot["drawer_out_minor"] = out
        conn.execute(update(PD).where(PD.c.id == row["id"]).values(expected_minor=row["expected_minor"] - out, totals=tot))
        row = dict(conn.execute(select(PD).where(PD.c.id == row["id"])).mappings().one())
    return row


# ---------------------------------------------------------------- cafe05: clock-in from the café admin (staff.clock, as it is)
FORGOT_HOURS = 12


def shifts(conn: Connection, biz: dict, start: date, end: date) -> dict:
    """Entries start..end, total minutes per person, and open entries older than FORGOT_HOURS (forgot to clock out)."""
    from . import staff as SF
    es = SF.entries(conn, biz, start, end)
    per: dict = {}
    now = datetime.now(timezone.utc)
    for e in es:
        e["minutes"] = SF.minutes(e)
        e["forgot"] = e["out_at"] is None and not e["voided"] and (now - e["in_at"]).total_seconds() > FORGOT_HOURS * 3600
        if not e["voided"]:
            p = per.setdefault(e["staff_id"], {"name": e["staff_name"], "minutes": 0, "days": set()})
            p["minutes"] += e["minutes"]
            p["days"].add(e["in_at"].astimezone(ZoneInfo(biz["timezone"])).date())
    return {"entries": es, "people": [{"staff_id": k, "name": v["name"], "minutes": v["minutes"], "days": len(v["days"])} for k, v in per.items()]}
