"""saldocs01 (v0.73.0): Documentos — the salon's papers in her own admin (/salon/documentos).

A document is a file (PDF, Word, Excel, PowerPoint or a picture; bytes kept in the database so backups hold them) or a link.
Each one is for «Todo el equipo» (every stylist with a sign-in sees it) or «Solo yo» (the owner only).
Only the owner adds, renames, moves or deletes. A stylist never learns that an owner-only document exists (404, not 403).
"""
from __future__ import annotations

import io
import re
import zipfile
from uuid import UUID

from sqlalchemy import delete, insert, select, update
from sqlalchemy.engine import Connection

from .. import db
from . import Invalid, NotFound, log

D = db.salon_docs
FOLDERS = ("protocolos", "proveedores", "equipo", "clientas", "otros")
MAX = 15 * 1024 * 1024
_OOXML = {".docx": ("word/", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
          ".xlsx": ("xl/", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
          ".pptx": ("ppt/", "application/vnd.openxmlformats-officedocument.presentationml.presentation")}
_OLE = {".doc": "application/msword", ".xls": "application/vnd.ms-excel", ".ppt": "application/vnd.ms-powerpoint"}
INLINE = ("application/pdf", "image/jpeg", "image/png")             # opened in the browser; the rest download


def _ext(name: str) -> str:
    m = re.search(r"(\.[A-Za-z0-9]{1,5})$", name or "")
    return m.group(1).lower() if m else ""


def _clean_name(name: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f/\\\"]", "", (name or "").strip())[-160:]
    return name or "documento"


def sniff(raw: bytes, filename: str) -> tuple[bytes, str]:
    """What the file really is, by its bytes (never by what the browser says). Pictures are re-encoded."""
    if not raw:
        raise Invalid("Elija un archivo · Choose a file", "file")
    if len(raw) > MAX:
        raise Invalid("Un archivo de hasta 15 MB · A file up to 15 MB", "file")
    ext = _ext(filename)
    if raw[:5] == b"%PDF-":
        return raw, "application/pdf"
    if raw[:4] == b"PK\x03\x04" and ext in _OOXML:
        try:
            names = zipfile.ZipFile(io.BytesIO(raw)).namelist()
        except zipfile.BadZipFile:
            names = []
        prefix, mime = _OOXML[ext]
        if "[Content_Types].xml" in names and any(n.startswith(prefix) for n in names):
            return raw, mime
    if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" and ext in _OLE:
        return raw, _OLE[ext]
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        im.load()
        png = im.format == "PNG"
        im.thumbnail((2400, 2400))
        out = io.BytesIO()
        if png:
            im.save(out, "PNG", optimize=True)
        else:
            im.convert("RGB").save(out, "JPEG", quality=88)
        return out.getvalue(), "image/png" if png else "image/jpeg"
    except Exception:                                              # noqa: BLE001 — not a picture either
        pass
    raise Invalid("Suba un PDF, Word, Excel, PowerPoint o una foto · Upload a PDF, Word, Excel, PowerPoint or a photo", "file")


def _check(folder: str, title: str) -> tuple[str, str]:
    if folder not in FOLDERS:
        raise Invalid("Carpeta desconocida · Unknown folder", "folder")
    title = re.sub(r"\s+", " ", title or "").strip()[:160]
    if not title:
        raise Invalid("Póngale un nombre · Give it a name", "title")
    return folder, title


def add_file(conn: Connection, biz: dict, actor: str, *, folder: str, title: str, team: bool, raw: bytes, filename: str) -> dict:
    filename = _clean_name(filename)
    folder, title = _check(folder, title or re.sub(r"\.[A-Za-z0-9]{1,5}$", "", filename))
    data, mime = sniff(raw, filename)
    if mime == "image/jpeg" and not filename.lower().endswith((".jpg", ".jpeg")):
        filename = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", filename) + ".jpg"
    row = conn.execute(insert(D).values(business_id=biz["id"], folder=folder, title=title, team=bool(team), filename=filename,
                                        mime=mime, size=len(data), data=data, created_by=actor).returning(D.c.id)).one()
    log(conn, biz["id"], "salon.doc_added", actor, row.id, {"folder": folder, "team": bool(team)})
    return {"id": row.id}


def add_link(conn: Connection, biz: dict, actor: str, *, folder: str, title: str, team: bool, url: str) -> dict:
    url = (url or "").strip()
    if not re.match(r"^https?://[^\s<>\"']{3,}$", url, re.I) or len(url) > 1000:
        raise Invalid("Un enlace que empiece con https:// · A link starting with https://", "url")
    folder, title = _check(folder, title or url.split("//", 1)[1].split("/", 1)[0])
    row = conn.execute(insert(D).values(business_id=biz["id"], folder=folder, title=title, team=bool(team), url=url,
                                        created_by=actor).returning(D.c.id)).one()
    log(conn, biz["id"], "salon.doc_added", actor, row.id, {"folder": folder, "team": bool(team), "link": True})
    return {"id": row.id}


def listing(conn: Connection, business_id: UUID, owner: bool) -> list[dict]:
    q = select(D.c.id, D.c.folder, D.c.title, D.c.team, D.c.url, D.c.filename, D.c.mime, D.c.size, D.c.created_at) \
        .where(D.c.business_id == business_id).order_by(D.c.title)
    if not owner:
        q = q.where(D.c.team.is_(True))
    return [dict(r) for r in conn.execute(q).mappings()]


def get(conn: Connection, business_id: UUID, doc_id: UUID, owner: bool) -> dict:
    q = select(D).where(D.c.business_id == business_id, D.c.id == doc_id)
    if not owner:
        q = q.where(D.c.team.is_(True))
    r = conn.execute(q).mappings().first()
    if not r:
        raise NotFound("document")
    return dict(r)


def edit(conn: Connection, biz: dict, actor: str, doc_id: UUID, *, folder: str, title: str, team: bool) -> None:
    folder, title = _check(folder, title)
    n = conn.execute(update(D).where(D.c.business_id == biz["id"], D.c.id == doc_id)
                     .values(folder=folder, title=title, team=bool(team))).rowcount
    if not n:
        raise NotFound("document")
    log(conn, biz["id"], "salon.doc_changed", actor, doc_id, {"folder": folder, "team": bool(team)})


def remove(conn: Connection, biz: dict, actor: str, doc_id: UUID) -> None:
    n = conn.execute(delete(D).where(D.c.business_id == biz["id"], D.c.id == doc_id)).rowcount
    if not n:
        raise NotFound("document")
    log(conn, biz["id"], "salon.doc_removed", actor, doc_id)
