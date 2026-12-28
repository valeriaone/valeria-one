import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# point everything at the TEST database before the app reads its settings
for line in (ROOT / ".env").read_text().splitlines() if (ROOT / ".env").exists() else []:
    if line.startswith("VO_TEST_DATABASE_URL="):
        os.environ["VO_DATABASE_URL"] = line.split("=", 1)[1].strip()
if os.environ.get("VO_TEST_DATABASE_URL"):
    os.environ["VO_DATABASE_URL"] = os.environ["VO_TEST_DATABASE_URL"]
os.environ["VO_PUBLIC_URL"] = "https://one.test"
os.environ.setdefault("VO_SANDBOX", "0")
os.environ.setdefault("VO_DEFAULT_LANG", "en")   # ltdk01: older tests read English screens; test_ltdk01 checks the shipped default (es)
os.environ["VO_REGISTER_WEBHOOKS"] = "0"        # tests never call providers' real APIs (test_channels mocks them)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from valeria_one import db  # noqa: E402
from valeria_one.api import app  # noqa: E402
from valeria_one.services import businesses as B  # noqa: E402

assert "test" in os.environ["VO_DATABASE_URL"], "tests must never run against a non-test database"


@pytest.fixture(autouse=True)
def fresh_limits():
    """Rate limits are per process; each test starts with a clean slate."""
    import valeria_one.api as api_mod
    import valeria_one.web as web_mod
    api_mod._signups.clear()
    api_mod._bookings.clear()
    web_mod._book_hits.clear()
    web_mod._signup_hits.clear()
    web_mod._reset_hits.clear()
    from valeria_one.web import cafe as cafe_mod                       # cafe06: the café's public limits too
    for s in (cafe_mod._order_hits, cafe_mod._status_hits):
        s.clear()
    from valeria_one.web import start as start_mod                     # start01
    for s in (start_mod._seen, start_mod._notes, start_mod._leads):
        s.clear()
    from valeria_one.services import mailer
    mailer.OUTBOX.clear()
    yield


@pytest.fixture(autouse=True)
def clean_db():
    with db.tx() as conn:
        conn.execute(text("TRUNCATE businesses, api_keys, contacts, channel_accounts, contact_identities, conversations, "
                          "messages, deals, appointments, events, users, memberships, meta_leads, comment_rules, social_comments, booking_services, calendar_links, ai_settings, webhook_endpoints, webhook_deliveries, invitations, payment_accounts, payments, automations, campaigns, scheduled_messages, quotes, page_views, instance_kv, partner_keys, instance_events, billing_payments, password_resets, review_requests, helpers, provider_agreements RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def client():
    return TestClient(app, raise_server_exceptions=False, base_url="https://testserver")


def make_business(country="MX", industry="generic", sandbox=False, name=None):
    with db.tx() as conn:
        biz = B.create(conn, name=name or f"Test {country} {industry}", country=country, industry=industry, sandbox=sandbox)
        key, _ = B.new_key(conn, biz["id"])
    return biz, key


@pytest.fixture
def mx(client):
    biz, key = make_business("MX", "salon")
    return biz, {"Authorization": f"Bearer {key}"}


@pytest.fixture
def us(client):
    biz, key = make_business("US", "contractor")
    return biz, {"Authorization": f"Bearer {key}"}


def chose(client, code):
    """ltdk01 (Tad 12-28): the browser no longer picks the language — a reader does. Picks `code` the way a person does
    (the language button: POST /lang, kept in the session) and hands the client back: chose(client, "en").get(...)."""
    import re as _re
    code = code.split("-")[0].split("_")[0].lower()
    r = client.get("/login", follow_redirects=False)
    page = r.text if r.status_code == 200 else client.get("/app").text          # signed in: the office has the same form
    tok = _re.search(r'name="csrf" value="([^"]+)"', page)
    if tok:
        client.post("/lang", data={"csrf": tok.group(1), "code": code}, follow_redirects=False)
    else:
        client.get(f"/login?hl={code}")
    return client
