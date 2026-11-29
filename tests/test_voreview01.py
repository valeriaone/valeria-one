"""voreview01 (Tad 2026-11-29 «usm go»): the security review's three fixes.

1. A sign-in belongs to the password it was made with: reset or change the password and every OTHER browser is out.
2. Wrong passwords are counted in the database, so guesses sent all at once still lock the account at five.
3. The plan's tax rounds half up (money.part), never down.
"""
from datetime import datetime, timezone

from fastapi.testclient import TestClient
from sqlalchemy import select

from valeria_one import db
from valeria_one.api import app
from valeria_one.services import users as U

from test_web import csrf, signup


def _other_browser():
    return TestClient(app, raise_server_exceptions=False, base_url="https://testserver")


def _login(c, email="lupita@example.com", pw="una-clave-larga"):
    return c.post("/login", data={"csrf": csrf(c, "/login"), "email": email, "password": pw}, follow_redirects=False)


def test_reset_signs_out_every_other_browser(client):
    signup(client)
    thief = _other_browser()
    assert _login(thief).headers["location"] == "/app"
    assert thief.get("/app", follow_redirects=False).status_code == 200            # both signed in
    with db.tx() as conn:
        _, token = U.start_reset(conn, "lupita@example.com")
    fresh = _other_browser()
    r = fresh.post(f"/reset/{token}", data={"csrf": csrf(fresh, f"/reset/{token}"), "password": "otra-clave-nueva"},
                   follow_redirects=False)
    assert r.headers["location"] == "/app"
    assert fresh.get("/app", follow_redirects=False).status_code == 200            # the one who reset: in
    assert thief.get("/app", follow_redirects=False).headers["location"] == "/login"    # the old session: out
    assert client.get("/app", follow_redirects=False).headers["location"] == "/login"
    assert _login(thief, pw="otra-clave-nueva").headers["location"] == "/app"     # signing in again works


def test_changing_the_password_keeps_this_browser_signs_out_others(client):
    signup(client)
    other = _other_browser()
    _login(other)
    with db.tx() as conn:
        conn.execute(db.users.update().values(must_change_password=True))
    r = client.post("/app/new-password", data={"csrf": csrf(client, "/app/new-password"), "password": "clave-elegida-x"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/app"
    assert client.get("/app", follow_redirects=False).status_code == 200            # this browser stays in
    assert other.get("/app", follow_redirects=False).headers["location"] == "/login"


def test_a_session_without_the_stamp_is_signed_out(client):
    signup(client)
    assert client.get("/app", follow_redirects=False).status_code == 200
    with db.tx() as conn:                                                          # same as any password change
        conn.execute(db.users.update().values(password_hash=U._ph.hash("cambiada-por-otro")))
    assert client.get("/app", follow_redirects=False).headers["location"] == "/login"


def test_the_stamp_never_shows_the_hash(client):
    signup(client)
    with db.tx() as conn:
        u = dict(conn.execute(select(db.users)).mappings().one())
    st = U.stamp(u)
    assert st and u["password_hash"] not in st and len(st) == 24 and U.stamp(None) == ""


def test_wrong_passwords_are_counted_in_the_database(client, monkeypatch):
    """Two guesses checked at the same moment: both must count (the old read-then-write counted them as one)."""
    import threading
    import time as _t
    signup(client)
    real = U._verify

    def slow(h, pw):                                                               # both read the row before either writes
        ok = real(h, pw)
        _t.sleep(0.5)
        return ok
    monkeypatch.setattr(U, "_verify", slow)

    def guess():
        with db.tx() as conn:
            U.authenticate(conn, "lupita@example.com", "mala")
    ts = [threading.Thread(target=guess) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    with db.tx() as conn:
        assert conn.execute(select(db.users.c.failed_attempts)).scalar() == 2
    monkeypatch.setattr(U, "_verify", real)
    now = datetime.now(timezone.utc)
    for _ in range(3):                                                             # 3 more = 5: locked, even the right one fails
        with db.tx() as conn:
            assert U.authenticate(conn, "lupita@example.com", "mala", now=now) is None
    with db.tx() as conn:
        assert conn.execute(select(db.users.c.locked_until)).scalar() > now
        assert U.authenticate(conn, "lupita@example.com", "una-clave-larga", now=now) is None


def test_plan_tax_rounds_half_up(monkeypatch):
    from valeria_one.services import billing as BL
    monkeypatch.setenv("VO_SELLER_COUNTRY", "MX")
    monkeypatch.setenv("VO_PRICES", '{"starter": {"MXN": 24904}}')                # IVA 16 % = 3984.64
    q = BL.quote({"country": "MX", "currency": "MXN"}, "starter", 1)
    assert (q["tax_minor"], q["amount_minor"]) == (3985, 24904 + 3985)              # half up, not 3984
