"""redes02 (Tad 2026-12-21 «en es not working https://koolkidz.valai.mx/salon/redes»): every word of «Redes sociales» follows the
EN | ES switch — the screen, the how-to, the buttons, the list and the messages after each button; never both languages at once."""
import re

from sqlalchemy import select

from test_redes01 import Meta, _connect, _on, jpeg
from test_web import csrf
from valeria_one import db
from valeria_one.services import posts as PO

ES = ("Cuentas", "Nueva publicación", "Publicar ahora", "Programar", "Que Valeria lo escriba", "Publicaciones", "recordatorio",
      "dieron permiso", "Código de acceso", "Todavía no hay")
EN = ("Accounts", "New post", "Publish now", "Schedule", "Let Valeria write it", "Posts", "reminder", "said yes",
      "Meta access code", "No posts yet")


def _main(t):
    return t[t.index("<main"):]


def test_every_word_follows_the_switch(client):
    biz = _on(client)
    es = _main(client.get("/salon/redes").text)
    assert all(w in es for w in ES), [w for w in ES if w not in es]
    tok = csrf(client, "/salon/redes")
    client.post("/lang/en", data={"csrf": tok})
    en = _main(client.get("/salon/redes").text)
    assert all(w in en for w in EN), [w for w in EN if w not in en]
    left = [w for w in ES + ("Sin conectar", "Configuración del negocio", "Reintentar", "Ej.:", "fotos del celular") if w in en]
    assert not left, left
    assert not re.search(r"[¿¡]|ción\b|ñ", re.sub(r"<[^>]+>", " ", en)), re.findall(r".{20}(?:[¿¡]|ción\b|ñ).{20}", en)[:3]


def test_messages_after_a_button_speak_one_language(client, monkeypatch):
    biz = _on(client)
    tok = csrf(client, "/salon/redes")
    t = _main(client.post("/salon/redes", data={"csrf": tok, "do": "new", "text": "x", "act": "now"}).text)   # no network ticked
    assert "Elija al menos una red" in t and "Pick at least one network" not in t
    client.post("/lang/en", data={"csrf": tok})
    t = _main(client.post("/salon/redes", data={"csrf": tok, "do": "new", "text": "x", "act": "now"}).text)
    assert "Pick at least one network" in t and "Elija al menos" not in t
    client.post("/salon/redes", data={"csrf": tok, "do": "new", "text": "", "net_facebook": "1", "act": "now"})   # engine's own words
    client.post("/lang/es", data={"csrf": tok})
    t = _main(client.post("/salon/redes", data={"csrf": tok, "do": "new", "text": "", "net_instagram": "1", "act": "now"}).text)
    assert "Instagram necesita una foto" in t or "Escriba el texto para" in t, t[:600]


def test_the_links_card_has_every_meta_page_in_both_languages(client):
    biz = _on(client)
    es = _main(client.get("/salon/redes").text)
    for u in ("facebook.com/settings/?tab=profile_access", "business.facebook.com/settings/system-users",
              "business.facebook.com/settings/pages", "business.facebook.com/wa/manage/home/", "business.google.com/locations"):
        assert u in es, u
    assert "Enlaces de Meta y Google" in es and 'target="_blank"' in es
    tok = csrf(client, "/salon/redes")
    client.post("/lang/en", data={"csrf": tok})
    en = _main(client.get("/salon/redes").text)
    assert "Meta and Google links" in en and "Enlaces de Meta" not in en and "Usuarios del sistema" not in en
