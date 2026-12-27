"""stl01 (v0.85.0): a business's OWN online store, connected to its chat (first: Valé Beauty → belleza.valai.mx).

The store keeps its catalog, stock and orders; Valeria answers its customers on WhatsApp / Messenger / Instagram from
the store's tools API — never from memory, never an invented price:
- a product, price or "do you have…?" question → up to 3 matches with the store's own price, delivery time and link;
  "I want it" for one product → a ready-to-pay bag link (the store re-reads prices when it opens);
- an order question → its status, only when the customer writes from the phone the order was placed with (the store
  checks; a wrong phone looks exactly like an unknown code); otherwise she asks for the code or hands to a person;
- a refund, return or complaint → a person takes the chat (needs_human) and the owner is asked on their chat.
Anything else ("off") goes on to the usual steps (booking, the business's AI, rule answers). The connection lives in
app_links (provider "store": account_name = the store's address, tokens.access_token = its key, sealed at rest).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from uuid import UUID

import httpx
from sqlalchemy import func, select

from .. import db
from ..crypto import open_text, seal_text
from . import log

PROVIDER = "store"
MAX_PER_HOUR = 6
CODE_RE = re.compile(r"\b[A-HJ-NP-Z2-9]{7}\b")
HUMAN = ("reembolso", "devolucion", "devolver", "queja", "reclamo", "no me llego", "no ha llegado", "no llega",
         "llego roto", "llego danado", "danado", "roto", "falso", "estafa", "cancelar mi pedido", "refund", "return",
         "complaint", "broken", "damaged", "fake", "scam", "never arrived")
ORDER = ("pedido", "orden", "mi compra", "rastrear", "rastreo", "guia", "cuando llega", "ya llego", "envio de mi",
         "my order", "tracking", "where is my")
SHOP = ("precio", "cuanto", "cuesta", "tienes", "tienen", "hay ", "venden", "vendes", "disponible", "tono", "tonos",
        "comprar", "quiero", "me lo llevo", "lo quiero", "la quiero", "catalogo", "productos", "tienda", "combo",
        "price", "how much", "do you have", "buy", "shade", "available")
BUY = ("lo quiero", "la quiero", "me lo llevo", "me la llevo", "quiero comprar", "comprar", "pedir", "lo compro",
       "i want it", "buy it")
STOP = set("""el la los las un una unos unas de del y o a al en con por para que me te se lo le les mi tu su es son
hay tienes tienen tiene precio cuanto cuesta cuestan quiero comprar busco venden vendes tienda favor hola buenas
buen dia tardes noches gracias disponible tono tonos cual cuales como algo algun alguna sobre the a an do you have
how much is are for of price want buy please hi hello""".split())


def _fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def connect(conn, biz: dict, actor: str, url: str, key: str) -> dict:
    """Save (or replace) the business's store connection. The key is sealed before it touches the database."""
    url = (url or "").strip().rstrip("/")
    if not re.fullmatch(r"https://[a-z0-9.-]+(:\d+)?", url, re.I) or len(key or "") < 24:
        from . import Invalid
        raise Invalid("an https address and a long key are needed", "url")
    L = db.app_links
    now = datetime.now(timezone.utc)
    row = conn.execute(select(L.c.id).where(L.c.business_id == biz["id"], L.c.provider == PROVIDER)).first()
    vals = {"account_name": url, "tokens": {"access_token": seal_text(key)}, "connected_by": actor, "updated_at": now}
    if row:
        conn.execute(L.update().where(L.c.id == row.id).values(**vals))
    else:
        conn.execute(L.insert().values(business_id=biz["id"], provider=PROVIDER, **vals))
    log(conn, biz["id"], "store.connected", actor, None, {"url": url})
    return {"url": url}


def link(conn, business_id: UUID) -> dict | None:
    r = conn.execute(select(db.app_links).where(db.app_links.c.business_id == business_id,
                                                db.app_links.c.provider == PROVIDER)).mappings().first()
    if not r:
        return None
    return {"url": r["account_name"], "key": open_text((r["tokens"] or {}).get("access_token"))}


class Store:
    def __init__(self, url: str, key: str, http=None):
        self.url, self.key = url, key
        self.http = http or httpx.Client(timeout=8.0)

    def _get(self, path, **params):
        r = self.http.get(self.url + path, params=params, headers={"Authorization": f"Bearer {self.key}"}, timeout=8.0)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def search(self, q):
        return (self._get("/api/v1/products", q=q, limit=5) or {}).get("products", [])

    def product(self, slug):
        return self._get(f"/api/v1/products/{slug}")

    def order(self, code, phone):
        return self._get(f"/api/v1/orders/{code}", phone=phone)

    def health(self):
        return self._get("/api/v1/health") or {}

    def cart_link(self, items):
        r = self.http.post(self.url + "/api/v1/cart-link", json={"items": items},
                           headers={"Authorization": f"Bearer {self.key}"}, timeout=8.0)
        return r.json() if r.status_code in (200, 400) else {}


def intent(text: str) -> str | None:
    t = " " + _fold(text) + " "
    if any(w in t for w in HUMAN):
        return "human"
    if CODE_RE.search((text or "").upper()) and any(w in t for w in ORDER + (" codigo",)):
        return "order"
    if any(w in t for w in ORDER):
        return "order"
    if any(w in t for w in SHOP):
        return "shop"
    return "maybe_product"   # a bare product name («rubor beauty creations») — answered only if the store finds it


def terms(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9ñ]+", _fold(text))
    return [w for w in words if len(w) >= 3 and w not in STOP][:6]


def find(store: Store, text: str) -> list[dict]:
    """The store's products that match the most words of the message (each word searched on its own)."""
    ws = terms(text)
    if not ws:
        return []
    full = store.search(" ".join(ws))
    if full:
        return full[:3]
    score, by = {}, {}
    for w in ws[:4]:
        for p in store.search(w):
            score[p["slug"]] = score.get(p["slug"], 0) + 1
            by[p["slug"]] = p
    ranked = sorted(score, key=lambda s: (-score[s], by[s]["name"]))
    return [by[s] for s in ranked[:3]]


def _line(p: dict) -> str:
    brand = f" ({p['brand']})" if p.get("brand") else ""
    price = p["price_mxn"].removesuffix(".00")
    state = f"{p['kind_label']}, llega en {p['delivery']}" if p.get("available") else "agotado por ahora"
    return f"· {p['name']}{brand}: ${price} · {state}\n  {p['url']}"


def _phone(conn, conv: dict) -> str:
    C, I = db.contacts, db.identities
    ph = conn.execute(select(C.c.phone).where(C.c.id == conv["contact_id"])).scalar()
    if ph:
        return ph
    ext = conn.execute(select(I.c.address).where(I.c.contact_id == conv["contact_id"],
                                                 I.c.channel.in_(("whatsapp", "webhook")))).scalars().first()
    return ext or ""


def respond(business_id: UUID, conversation_id: UUID, http=None, now: datetime | None = None) -> str:
    """off | answered | asked_code | not_verified | human | limit | down"""
    from . import inbox as X
    from . import style
    from .answers import tell_owner
    now = now or datetime.now(timezone.utc)
    M, CV, E = db.messages, db.conversations, db.events
    with db.tx() as conn:
        lk = link(conn, business_id)
        if not lk:
            return "off"
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.id == business_id)).mappings().one())
        conv = dict(conn.execute(select(CV).where(CV.c.id == conversation_id, CV.c.business_id == business_id)).mappings().one())
        if conv["needs_human"] or conv["status"] != "open":
            return "off"
        last = conn.execute(select(M).where(M.c.conversation_id == conversation_id).order_by(M.c.created_at.desc()).limit(1)).mappings().first()
        if not last or last["direction"] != "in":
            return "off"
        text = last["body"] or last["transcript"] or ""
        kind = intent(text)
        if kind == "human":
            conn.execute(CV.update().where(CV.c.id == conversation_id).values(needs_human=True))
            tell_owner(conn, biz, conv, text, now)
            body = "Gracias por avisarnos. Ya le pasé tu caso a una persona del equipo; te escribe muy pronto."
            result = "human"
        else:
            recent = conn.execute(select(func.count()).select_from(E).where(
                E.c.business_id == business_id, E.c.type == "store.replied", E.c.subject_id == conversation_id,
                E.c.created_at > now - timedelta(hours=1))).scalar()
            if recent >= MAX_PER_HOUR:
                return "limit"
            phone = _phone(conn, conv)
            body, result = None, None
        style_cfg = style.get(conn, business_id)
    if result != "human":
        store = Store(lk["url"], lk["key"], http=http)
        try:
            body, result = _answer(store, kind, text, phone)
        except (httpx.HTTPError, ValueError, KeyError):
            return "down"                                    # the store is unreachable: the usual steps answer instead
        if result == "off":
            return "off"
    body = style.apply(style_cfg, body)
    try:
        msg = X.send(biz, "valeria", contact_id=conv["contact_id"], body=body, channel_account_id=conv["channel_account_id"],
                     http=http, now=now)
    except Exception:                                        # noqa: BLE001 — blocked (window, STOP): nothing more to do
        return "blocked"
    with db.tx() as conn:
        conn.execute(db.messages.update().where(db.messages.c.id == msg["id"]).values(by_ai=True))
        log(conn, business_id, "store.replied", "valeria", conversation_id, {"kind": kind, "result": result})
    return result


def _answer(store: Store, kind: str, text: str, phone: str) -> tuple[str | None, str]:
    if kind == "order":
        m = CODE_RE.search((text or "").upper())
        if not m:
            return ("¿Me compartes tu código de pedido? Son 7 letras y números y viene en tu confirmación.", "asked_code")
        o = store.order(m.group(0), phone) if phone else None
        if not o:
            return ("Para cuidar tu información, escríbeme desde el mismo WhatsApp con el que hiciste el pedido. "
                    "Si cambiaste de número, aquí te ayuda una persona del equipo.", "not_verified")
        items = ", ".join(f"{i['qty']} × {i['name']}" for i in o["items"][:5])
        lines = [f"Hola {o['first_name']}, tu pedido {o['code']}: {o['status_label']}.", items]
        if o.get("tracking"):
            lines.append(f"Paquetería: {o.get('carrier') or '—'} · Guía: {o['tracking']}")
        elif o["status"] in ("paid", "preparing"):
            lines.append(f"Llega en {o['delivery']} desde tu pago.")
        return ("\n".join(lines), "answered")
    found = find(store, text)
    if not found:
        return (None, "off")   # never claim «we don't have it» — salon services, hours… are answered by the usual steps
    t = " " + _fold(text) + " "
    if len(found) == 1 and any(w in t for w in BUY):
        p = found[0]
        d = store.product(p["slug"]) or {}
        shades = [s for s in d.get("shades", []) if s["available"]]
        chosen = next((s for s in shades if _fold(s["name"]) in t), None)
        if d.get("shades") and len(shades) > 1 and not chosen:
            names = ", ".join(s["name"] for s in shades[:14])
            return (f"¡Claro! ¿En qué tono quieres {p['name']}? Tenemos: {names}.", "answered")
        item = {"slug": p["slug"], "qty": 1}
        if chosen or len(shades) == 1:
            item["shade"] = str((chosen or shades[0])["id"])
        res = store.cart_link([item])
        if res.get("url"):
            open_note = "" if store.health().get("payments_live") else "\n(Los pagos en línea abren muy pronto.)"
            return (f"Listo, aquí está tu bolsa con {p['name']} para pagar:\n{res['url']}{open_note}", "answered")
    head = "Esto es lo que tenemos:" if len(found) > 1 else "Sí lo tenemos:"
    return (head + "\n" + "\n".join(_line(p) for p in found), "answered")


def _cli():
    """python -m valeria_one.services.storelink <business slug> <store url>  (the key is read from STORE_KEY)."""
    import os
    import sys
    slug, url = sys.argv[1], sys.argv[2]
    with db.tx() as conn:
        biz = dict(conn.execute(select(db.businesses).where(db.businesses.c.slug == slug)).mappings().one())
        print(connect(conn, biz, "ops", url, os.environ["STORE_KEY"]))


if __name__ == "__main__":
    _cli()
