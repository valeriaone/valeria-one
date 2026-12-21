"""redes01 (v0.81.0, Tad 2026-12-21 «in the KOOL KIDZ admin, social media in the left nav; I put the accounts there and post once to
all»): the salon admin's «Redes sociales» — connect Facebook + Instagram with one token from the owner's Meta portfolio; one post
(text + up to 10 photos, or one video) goes to the Page and to Instagram (carousel / reel); WhatsApp Estado and TikTok are a
reminder with the words; a kids' salon must confirm the parents said yes before photos go out. Off unless switched on."""
import io
import json
import re
from urllib.parse import parse_qs

import httpx
import pytest
from sqlalchemy import select, update

from test_kidsalon01 import _kids
from test_salon70 import _salon
from test_web import csrf
from valeria_one import crypto, db
from valeria_one.services import Invalid
from valeria_one.services import posts as PO
from valeria_one.services import salonsocial as SOC

MP4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom" + b"\x00" * 2000


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(PO.time, "sleep", lambda s: None)


class Meta:
    """Graph for the KOOL KIDZ Page (pg1) + its Instagram (ig1): accounts, posting, carousels, reels."""

    def __init__(self, reel_polls=2):
        self.calls, self.n, self.reel_polls = [], 0, reel_polls

    def __call__(self, req: httpx.Request):
        p = req.url.path
        q = dict(req.url.params)
        data = {k: v[0] for k, v in parse_qs(req.content.decode()).items()} if req.content else {}
        self.calls.append((req.method, p, {**q, **data}))
        self.n += 1
        if p.endswith("/me/accounts"):
            return httpx.Response(200, json={"data": [{"id": "pg1", "name": "KOOL KIDZ", "access_token": "pagetok",
                                                       "instagram_business_account": {"id": "ig1", "username": "kool.kidz.hairsalon"}}]})
        if p.endswith("/debug_token"):
            return httpx.Response(200, json={"data": {"scopes": ["pages_show_list", "pages_manage_posts", "instagram_basic",
                                                                 "instagram_content_publish"]}})
        if p.endswith("/content_publishing_limit"):
            return httpx.Response(200, json={"data": [{"quota_usage": 0, "config": {"quota_total": 50}}]})
        if p.endswith("/pg1/videos"):
            return httpx.Response(200, json={"id": "vid9"})
        if p.endswith("/pg1/photos"):
            return httpx.Response(200, json={"id": f"ph{self.n}", "post_id": f"pg1_{self.n}"})
        if p.endswith("/pg1/feed"):
            return httpx.Response(200, json={"id": f"pg1_{self.n}"})
        if p.endswith("/ig1/media"):
            if data.get("is_carousel_item"):
                return httpx.Response(200, json={"id": f"kid{self.n}"})
            return httpx.Response(200, json={"id": "reel1" if data.get("media_type") == "REELS" else "cont1"})
        if p.endswith("/reel1"):
            self.reel_polls -= 1
            return httpx.Response(200, json={"status_code": "IN_PROGRESS" if self.reel_polls > 0 else "FINISHED"})
        if re.search(r"/(cont1|kid\d+)$", p):
            return httpx.Response(200, json={"status_code": "FINISHED"})
        if p.endswith("/media_publish"):
            return httpx.Response(200, json={"id": "igm1"})
        if p.endswith("/igm1"):
            return httpx.Response(200, json={"permalink": "https://www.instagram.com/p/kk/"})
        return httpx.Response(404, json={"error": {"code": 100, "message": f"unexpected {p}"}})

    @property
    def http(self):
        return httpx.Client(transport=httpx.MockTransport(self))

    def posts(self, suffix):
        return [c for c in self.calls if c[0] == "POST" and c[1].endswith(suffix)]


def jpeg(color=(200, 120, 80)):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (900, 700), color).save(b, "JPEG")
    return b.getvalue()


def _on(client, kids=True, fresh=True):
    if fresh and kids:
        biz, cut, hair, ana = _kids(client)
    elif fresh:
        biz, *_ = _salon(client)
    with db.tx() as conn:
        f = dict(conn.execute(select(db.businesses.c.features)).scalar() or {})
        conn.execute(update(db.businesses).values(features={**f, "salon_social": True}))
        return dict(conn.execute(select(db.businesses)).mappings().one())


def _connect(biz, m):
    page = SOC.find_page("EAAsystemusertoken1234567890", http=m.http)
    with db.tx() as conn:
        return SOC.connect(conn, biz, "t", page)


def test_off_unless_switched_on_and_owner_only(client):
    biz, *_ = _salon(client)
    assert client.get("/salon/redes").status_code == 404
    assert 'href="/salon/redes"' not in client.get("/salon").text
    _on(client, kids=False, fresh=False)
    t = client.get("/salon").text
    assert 'href="/salon/redes"' in t and "Redes sociales" in t
    assert client.get("/salon/redes").status_code == 200


def test_one_token_connects_the_page_and_its_instagram_sealed(client):
    biz = _on(client)
    m = Meta()
    got = _connect(biz, m)
    assert got == {"page": "KOOL KIDZ", "instagram": "kool.kidz.hairsalon", "missing": [], "pages": 1}
    with db.tx() as conn:
        rows = conn.execute(select(db.channel_accounts).where(db.channel_accounts.c.active)).mappings().all()
        nets = {n["network"]: n for n in PO.networks(conn, biz)}
    assert sorted(r["channel"] for r in rows) == ["instagram", "messenger"]
    assert all(r["config"]["page_token"].startswith("enc:") for r in rows)              # never kept in clear
    assert crypto.open_(rows[0]["config"])["page_token"] == "pagetok"                   # the PAGE's token, not the system user's
    assert nets["facebook"]["connected"] and nets["instagram"]["connected"] and not nets["facebook"]["reconnect"]
    _connect(biz, m)                                                                    # again: renewed in place, never doubled
    with db.tx() as conn:
        assert conn.execute(select(db.channel_accounts).where(db.channel_accounts.c.active)).mappings().all().__len__() == 2
    with pytest.raises(Invalid):
        SOC.find_page("short", http=m.http)


def test_several_photos_go_as_one_facebook_post_and_an_instagram_carousel(client):
    biz = _on(client)
    m = Meta()
    _connect(biz, m)
    with db.tx() as conn:
        ids = [str(PO.save_picture(conn, biz, "t", jpeg((i * 40, 90, 120)), "image/jpeg")["id"]) for i in range(3)]
        p = PO.create(conn, biz, "t", nets=["facebook", "instagram"], texts={"facebook": "¡Navidad en KOOL KIDZ!",
                      "instagram": "Navidad ✂️ #merida"}, media=ids)
    assert len(p["media"]) == 3 and str(p["file_id"]) == ids[0]
    out = PO.publish_now(biz, "t", p["id"], http=m.http)
    assert out["status"] == "published", out["results"]
    fb_photos = m.posts("/pg1/photos")
    assert len(fb_photos) == 3 and all(c[2]["published"] == "false" and "/pf/" in c[2]["url"] for c in fb_photos)
    feed = m.posts("/pg1/feed")[0][2]
    assert feed["message"] == "¡Navidad en KOOL KIDZ!" and json.loads(feed["attached_media[2]"])["media_fbid"]
    kids = [c for c in m.posts("/ig1/media") if c[2].get("is_carousel_item") == "true"]
    car = [c for c in m.posts("/ig1/media") if c[2].get("media_type") == "CAROUSEL"][0][2]
    assert len(kids) == 3 and len(car["children"].split(",")) == 3 and car["caption"].startswith("Navidad")
    assert len(m.posts("/media_publish")) == 1 and out["results"]["instagram"]["url"] == "https://www.instagram.com/p/kk/"


def test_a_video_goes_to_the_page_and_as_an_instagram_reel(client):
    biz = _on(client)
    m = Meta(reel_polls=3)
    _connect(biz, m)
    with db.tx() as conn:
        v = PO.save_video(conn, biz, "t", MP4, "reel.mp4")
        p = PO.create(conn, biz, "t", nets=["facebook", "instagram"], texts={"facebook": "Mire 👀", "instagram": "Mire 👀"},
                      media=[str(v["id"])])
        with pytest.raises(Invalid):                                       # a video goes alone
            ph = PO.save_picture(conn, biz, "t", jpeg(), "image/jpeg")
            PO.media_of(conn, biz["id"], [str(v["id"]), str(ph["id"])])
    out = PO.publish_now(biz, "t", p["id"], http=m.http)
    assert out["status"] == "published", out["results"]
    fbv = m.posts("/pg1/videos")[0][2]
    reel = [c for c in m.posts("/ig1/media") if c[2].get("media_type") == "REELS"][0][2]
    assert fbv["description"] == "Mire 👀" and "/pf/" in fbv["file_url"] and reel["video_url"] == fbv["file_url"]
    assert reel["share_to_feed"] == "true"
    assert out["results"]["facebook"]["url"].endswith("/videos/vid9")
    r = client.get(fbv["file_url"].replace("https://one.test", ""))                  # Meta can fetch the video
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4" and r.content == MP4
    with db.tx() as conn:                                                           # Google takes no video
        q = PO.create(conn, biz, "t", nets=["facebook", "google"], texts={"facebook": "x", "google": "x"}, media=[str(v["id"])])
        with pytest.raises(Invalid):
            PO.approve(conn, biz, "t", q["id"])
    with db.tx() as conn:                                                           # not a video at all
        with pytest.raises(Invalid):
            PO.save_video(conn, biz, "t", b"not a video" * 10, "x.mp4")


def test_the_screen_posts_once_to_all_and_asks_the_parents_ok(client, monkeypatch):
    biz = _on(client)
    m = Meta()
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda self, req: m(req))
    tok = csrf(client, "/salon/redes")
    client.post("/salon/redes", data={"csrf": tok, "do": "connect", "token": "EAAsystemusertoken1234567890"})
    t = client.get("/salon/redes").text
    assert "✓ KOOL KIDZ" in t and "✓ @kool.kidz.hairsalon" in t
    pics = [("media", ("a.jpg", jpeg(), "image/jpeg")), ("media", ("b.jpg", jpeg((10, 200, 30)), "image/jpeg"))]
    base = {"csrf": tok, "do": "new", "text": "¡Corte navideño! Aparte en koolkidz.valai.mx/reservar", "net_facebook": "1",
            "net_instagram": "1", "net_whatsapp": "1", "act": "now"}
    client.post("/salon/redes", data=base, files=pics)                               # no parents' OK: nothing saved
    with db.tx() as conn:
        assert not conn.execute(select(db.posts)).first()
    assert "dieron permiso" in client.get("/salon/redes").text
    client.post("/salon/redes", data={**base, "consent": "1"}, files=pics)
    with db.tx() as conn:
        p = dict(conn.execute(select(db.posts)).mappings().one())
    assert p["status"] == "published" and len(p["media"]) == 2 and p["by_hand"] == ["whatsapp"]
    assert p["results"]["facebook"]["id"] and p["results"]["instagram"]["id"] and p["results"]["whatsapp"]["hand"]
    t = client.get("/salon/redes").text
    assert "Ya lo publiqué en WhatsApp Estado" in t and "https://www.instagram.com/p/kk/" in t
    client.post("/salon/redes", data={"csrf": tok, "do": "posted", "post": str(p["id"]), "net": "whatsapp"})
    with db.tx() as conn:
        assert conn.execute(select(db.posts.c.results)).scalar()["whatsapp"]["done_at"]


def test_a_stylist_never_sees_it(client):
    biz = _on(client, kids=False)
    from valeria_one.services import salon as SA
    with db.tx() as conn:
        ana = conn.execute(select(db.staff_members).where(db.staff_members.c.name == "Ana López")).mappings().one()
    tok = csrf(client, "/salon/ajustes")
    client.post("/salon/ajustes", data={"csrf": tok, "do": "login", "id": str(ana["id"]), "username": "ana", "password": "una-clave-de-ana"})
    with db.tx() as conn:
        email = conn.execute(select(db.users.c.email).where(db.users.c.email.like("ana@%"))).scalar()
    from fastapi.testclient import TestClient
    from valeria_one.api import app
    s = TestClient(app, raise_server_exceptions=False, base_url="https://testserver")
    stok = re.search(r'name="csrf" value="([^"]+)"', s.get("/login").text).group(1)
    s.post("/login", data={"csrf": stok, "email": email, "password": "una-clave-de-ana"})
    assert "/salon/redes" not in s.get("/salon").text
    r = s.get("/salon/redes", follow_redirects=False)
    assert r.status_code in (302, 303) and r.headers["location"] == "/salon"


def test_valeria_writes_it_and_nothing_goes_out_until_the_owner_says(client, monkeypatch):
    biz = _on(client, kids=False)
    m = Meta()
    _connect(biz, m)
    monkeypatch.setattr(PO, "draft", lambda biz, actor, kind, idea, nets, http=None:
                        {"facebook": "¡Llegaron las diademas! 🎀", "instagram": "Diademas 🎀 #merida"})
    tok = csrf(client, "/salon/redes")
    r = client.post("/salon/redes", data={"csrf": tok, "do": "new", "text": "diademas navideñas", "net_facebook": "1",
                                          "net_instagram": "1", "act": "write"},
                    files=[("media", ("a.jpg", jpeg(), "image/jpeg"))], follow_redirects=False)
    assert r.status_code == 303 and "/salon/redes?p=" in r.headers["location"]
    with db.tx() as conn:
        p = dict(conn.execute(select(db.posts)).mappings().one())
    assert p["status"] == "draft" and p["by_ai"] and p["texts"]["instagram"] == "Diademas 🎀 #merida"
    assert not m.posts("/pg1/photos") and not m.posts("/media_publish")            # nothing published by writing
    t = client.get(r.headers["location"]).text
    assert "Revise y publique" in t and "Diademas 🎀 #merida" in t
