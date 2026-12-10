"""saldocs01 (Tad 2026-12-10 «usm build it, her salon admin, team sees team docs»): Documentos in the salon admin."""
import io
import re
import zipfile

from PIL import Image
from sqlalchemy import select

from test_salon70 import _salon
from test_web import csrf
from valeria_one import db
from valeria_one.services import salon as SA

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def _docx():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
    return b.getvalue()


def _png():
    b = io.BytesIO()
    Image.new("RGB", (30, 20), (10, 120, 90)).save(b, "PNG")
    return b.getvalue()


def _docs():
    with db.tx() as conn:
        return {r["title"]: dict(r) for r in conn.execute(select(db.salon_docs)).mappings()}


def test_the_owner_keeps_papers_and_the_team_sees_only_team_documents(client):
    biz, nails, hair, ana, luz, oil = _salon(client)
    t = client.get("/salon").text
    assert 'href="/salon/documentos"' in t and "Documentos" in t
    page = client.get("/salon/documentos")
    assert page.status_code == 200 and "Agregar documento" in page.text and "Protocolos" in page.text and "Valeria One" not in page.text
    tok = csrf(client, "/salon/documentos")
    up = lambda **kw: client.post("/salon/documentos", data={"csrf": tok, **{k: v for k, v in kw.items() if k != "files"}},
                                  files=kw.get("files"), follow_redirects=False)
    # a PDF for the team, a Word file for her only, a link, a photo
    assert up(do="file", title="Facial Signature · kit", folder="protocolos", team="1",
              files={"file": ("Kit facial.pdf", PDF, "application/pdf")}).status_code == 303
    up(do="file", title="Contrato Ana", folder="equipo", team="0",
       files={"file": ("contrato.docx", _docx(), "application/octet-stream")})
    up(do="link", title="Catálogo del distribuidor", folder="proveedores", team="1", url="https://example.com/catalogo.pdf")
    up(do="file", title="", folder="otros", team="1", files={"file": ("lista precios.png", _png(), "image/png")})
    d = _docs()
    assert set(d) == {"Facial Signature · kit", "Contrato Ana", "Catálogo del distribuidor", "lista precios"}
    assert d["Facial Signature · kit"]["mime"] == "application/pdf" and d["Facial Signature · kit"]["team"]
    assert d["Contrato Ana"]["mime"].endswith("wordprocessingml.document") and not d["Contrato Ana"]["team"]
    assert d["Catálogo del distribuidor"]["data"] is None and d["lista precios"]["mime"] == "image/png"
    # refused: a web page dressed as a PDF, a fake Word file, a script link, no name for a link folder trick
    up(do="file", title="malo", folder="otros", team="1", files={"file": ("x.pdf", b"<html><script>alert(1)</script>", "application/pdf")})
    up(do="file", title="malo2", folder="otros", team="1", files={"file": ("x.docx", b"PK\x03\x04garbage", "application/pdf")})
    up(do="link", title="malo3", folder="otros", team="1", url="javascript:alert(1)")
    up(do="link", title="malo4", folder="nada", team="1", url="https://example.com")
    assert len(_docs()) == 4
    # open: PDF in the browser, Word downloads, link goes out
    pdf = client.get(f"/salon/documento/{d['Facial Signature · kit']['id']}")
    assert pdf.status_code == 200 and pdf.content == PDF and pdf.headers["content-type"] == "application/pdf"
    assert pdf.headers["content-disposition"].startswith("inline") and pdf.headers["x-content-type-options"] == "nosniff"
    assert client.get(f"/salon/documento/{d['Facial Signature · kit']['id']}?dl=1").headers["content-disposition"].startswith("attachment")
    w = client.get(f"/salon/documento/{d['Contrato Ana']['id']}")
    assert w.headers["content-disposition"].startswith("attachment") and w.headers["content-security-policy"] == "sandbox"
    ln = client.get(f"/salon/documento/{d['Catálogo del distribuidor']['id']}", follow_redirects=False)
    assert ln.status_code == 303 and ln.headers["location"] == "https://example.com/catalogo.pdf"
    # rename + move + make it hers only; delete
    client.post("/salon/documentos", data={"csrf": tok, "do": "edit", "id": str(d["lista precios"]["id"]), "title": "Precios 2027",
                                           "folder": "proveedores", "team": "0"})
    p = _docs()["Precios 2027"]
    assert p["folder"] == "proveedores" and not p["team"]
    client.post("/salon/documentos", data={"csrf": tok, "do": "del", "id": str(p["id"])})
    assert "Precios 2027" not in _docs()
    with db.tx() as conn:
        assert conn.execute(select(db.events.c.type).where(db.events.c.type.like("salon.doc_%"))).scalars().all().count("salon.doc_added") == 4

    # a stylist: sees the team's documents only, can't add, can't open hers-only even by its address
    client.post("/salon/ajustes", data={"csrf": csrf(client, "/salon/ajustes"), "do": "login", "id": str(ana["id"]),
                                        "username": "ana", "password": "una-clave-de-ana"})
    with db.tx() as conn:
        email = conn.execute(select(db.users.c.email).where(db.users.c.email.like("ana@%"))).scalar()
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    s = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    stok = re.search(r'name="csrf" value="([^"]+)"', s.get("/login").text).group(1)
    s.post("/login", data={"csrf": stok, "email": email, "password": "una-clave-de-ana"})
    assert 'href="/salon/documentos"' in s.get("/salon").text
    t = s.get("/salon/documentos").text
    assert "Facial Signature · kit" in t and "Catálogo del distribuidor" in t
    assert "Contrato Ana" not in t and "Agregar documento" not in t and "Solo yo" not in t
    assert s.get(f"/salon/documento/{d['Facial Signature · kit']['id']}").content == PDF
    assert s.get(f"/salon/documento/{d['Contrato Ana']['id']}").status_code == 404
    stok = re.search(r'name="csrf" value="([^"]+)"', t).group(1)
    r = s.post("/salon/documentos", data={"csrf": stok, "do": "del", "id": str(d["Facial Signature · kit"]["id"])}, follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"] == "/salon"
    assert "Facial Signature · kit" in _docs()


def test_documents_stay_inside_their_salon(client):
    biz, *_ = _salon(client)
    tok = csrf(client, "/salon/documentos")
    client.post("/salon/documentos", data={"csrf": tok, "do": "file", "title": "Mío", "folder": "otros", "team": "1"},
                files={"file": ("a.pdf", PDF, "application/pdf")})
    did = _docs()["Mío"]["id"]
    from test_web import signup
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    other = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    signup(other, email="otra@example.com")
    assert other.get(f"/salon/documento/{did}").status_code == 404           # another business (no salon admin, no doc)
    with db.tx() as conn:
        assert not SA.enabled(dict(conn.execute(select(db.businesses).where(db.businesses.c.id != biz["id"])).mappings().one()))
