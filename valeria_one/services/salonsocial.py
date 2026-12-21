"""redes01 (v0.81.0, Tad 2026-12-21 «in the KOOL KIDZ admin, social media in the left nav: I put the accounts there and post once
to all»): the salon admin's «Redes sociales». Connecting = the owner pastes ONE access token from their own Meta business
portfolio (a System User token, or a Page token): we read which Facebook Page it opens, and the Instagram business account
linked to that Page, and keep them (sealed) as the business's Facebook + Instagram accounts for posting (services/posts.py
publishes). Nothing of ours in between: the business's own Meta accounts, $0.
"""
from __future__ import annotations

from uuid import UUID

import httpx
from sqlalchemy import insert, select, update
from sqlalchemy.engine import Connection

from .. import crypto, db
from ..channels.meta import graph
from . import Invalid, log

A = db.channel_accounts
NEED = ("pages_manage_posts", "instagram_content_publish")


def _get(h: httpx.Client, path: str, **params) -> dict:
    try:
        r = h.get(f"{graph()}/{path}", params=params)
        j = r.json()
    except (httpx.HTTPError, ValueError):
        raise Invalid("No pudimos hablar con Meta; intente de nuevo · Could not reach Meta, try again", "token") from None
    if r.status_code >= 300 or "error" in j:
        raise Invalid("Meta no aceptó ese código: cópielo completo de su portafolio · Meta refused that token: copy it whole",
                      "token")
    return j


def _scopes(h: httpx.Client, token: str) -> list[str] | None:
    try:
        j = h.get(f"{graph()}/debug_token", params={"input_token": token, "access_token": token}).json()
        sc = (j.get("data") or {}).get("scopes")
        return list(sc) if isinstance(sc, list) else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


def find_page(token: str, http: httpx.Client | None = None) -> dict:
    """The Page this token opens (a System User/user token lists its Pages; a Page token IS the page) + its Instagram."""
    token = (token or "").strip()
    if len(token) < 20 or any(c.isspace() for c in token):
        raise Invalid("Pegue el código de acceso completo · Paste the whole access token", "token")
    h = http or httpx.Client(timeout=20)
    fields = "id,name,access_token,instagram_business_account{id,username}"
    pages = None
    try:
        pages = (_get(h, "me/accounts", access_token=token, fields=fields).get("data") or [])
    except Invalid:
        pages = None
    if pages:
        pg = pages[0]
        page = {"id": pg["id"], "name": pg.get("name") or "", "token": pg.get("access_token") or token,
                "ig": pg.get("instagram_business_account") or None, "pages": len(pages)}
    else:
        me = _get(h, "me", access_token=token, fields="id,name,instagram_business_account{id,username}")
        page = {"id": me["id"], "name": me.get("name") or "", "token": token, "ig": me.get("instagram_business_account") or None,
                "pages": 1}
    page["scopes"] = _scopes(h, token)
    return page


def _upsert(conn: Connection, biz: dict, actor: str, channel: str, key: str, value: str, name: str, cfg: dict) -> None:
    rows = conn.execute(select(A).where(A.c.business_id == biz["id"], A.c.channel == channel, A.c.active)).mappings().all()
    same = next((r for r in rows if (crypto.open_(r["config"]) or {}).get(key) == value), None)
    if same:
        old = crypto.open_(same["config"]) or {}
        old.pop("post_denied", None)
        conn.execute(update(A).where(A.c.id == same["id"]).values(config=crypto.seal({**old, **cfg}), name=name[:100]))
        return
    for r in rows:                                              # one Page / one Instagram for posting: the old one steps aside
        conn.execute(update(A).where(A.c.id == r["id"]).values(active=False))
    import secrets
    conn.execute(insert(A).values(business_id=biz["id"], channel=channel, name=name[:100] or channel, config=crypto.seal(cfg),
                                  hook_id=secrets.token_urlsafe(18)))
    log(conn, biz["id"], "channel.connected", actor, None, {"channel": channel, "via": "redes01"})


def connect(conn: Connection, biz: dict, actor: str, page: dict) -> dict:
    """Keep the Page (and its Instagram) found by find_page(). -> what was connected."""
    scopes = page.get("scopes")
    base = {"via": "posting", "page_token": page["token"], "scopes": scopes if scopes is not None else list(NEED),
            "scopes_unverified": scopes is None}
    _upsert(conn, biz, actor, "messenger", "page_id", page["id"], page["name"], {**base, "page_id": page["id"]})
    ig = page.get("ig")
    if ig and ig.get("id"):
        _upsert(conn, biz, actor, "instagram", "ig_user_id", ig["id"], "@" + (ig.get("username") or ""),
                {**base, "ig_user_id": ig["id"], "page_id": page["id"]})
    missing = [s for s in NEED if scopes is not None and s not in scopes]
    log(conn, biz["id"], "redes.connected", actor, None, {"page": page["id"], "instagram": bool(ig), "missing": missing})
    return {"page": page["name"], "instagram": ig.get("username") if ig else None, "missing": missing, "pages": page.get("pages", 1)}


def disconnect(conn: Connection, biz: dict, actor: str) -> None:
    conn.execute(update(A).where(A.c.business_id == biz["id"], A.c.channel.in_(("messenger", "instagram")), A.c.active)
                 .values(active=False))
    log(conn, biz["id"], "redes.disconnected", actor, None)
