"""voicefix01 (Tad 2026-12-11: his voice note to Valé got no answer — the free AI timed out writing it down, then the
reply was refused «Requests ending with a model turn are not supported»). Now: one more try; still unread → she asks
the customer to write it or send it again (their language); the AI never gets a conversation ending on her own turn."""
import httpx
import pytest

from _va import Net, customer, gw_in, refuse_network, shop
from valeria_one import channels, db
from valeria_one.services import ai as AI
from valeria_one.services import voice as VC

NOTE = [{"type": "audio", "mime": "audio/ogg; codecs=opus", "url": "https://gw.example/media/1"}]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    refuse_network(monkeypatch)
    monkeypatch.setattr(channels.adapter("webhook").__class__, "download", lambda self, cfg, m: (b"OggS-voice", "audio/ogg"))


class SlowEar(Net):
    """Gemini times out on the first `fails` audio calls, then hears `audio_words`."""

    def __init__(self, fails, **kw):
        super().__init__(**kw)
        self.fails, self.audio_tries = fails, 0

    def __call__(self, req):
        if "generativelanguage" in str(req.url) and b"inline_data" in req.content:
            self.audio_tries += 1
            if self.audio_tries <= self.fails:
                raise httpx.ReadTimeout("slow", request=req)
        return super().__call__(req)


def auto(biz):
    with db.tx() as conn:
        AI.save(conn, biz, "t", provider="gemini", api_key="AIza-own-key", mode="auto")


def events(biz, kind):
    with db.tx() as conn:
        return conn.execute(db.events.select().where(db.events.c.business_id == biz["id"], db.events.c.type == kind)).mappings().all()


def test_a_slow_ear_gets_one_more_try_and_the_note_is_answered():
    biz, tg, gw = shop()
    auto(biz)
    customer(biz, gw, "Ana", who="ana-1")
    net = SlowEar(1, audio_words="¿Hasta qué hora abren el sábado?", ai_text="El sábado abrimos hasta las 2.")
    _, res = gw_in(gw, "ana-1", "", media=NOTE, net=net)
    assert net.audio_tries == 2
    assert not events(biz, "voice.unread") and not events(biz, "voice.asked_again")
    with db.tx() as conn:
        outs = conn.execute(db.messages.select().where(db.messages.c.business_id == biz["id"], db.messages.c.direction == "out")).mappings().all()
    assert [m["body"] for m in outs] == ["El sábado abrimos hasta las 2."]


def test_unread_twice_she_asks_to_write_it_never_silent():
    biz, tg, gw = shop()
    auto(biz)
    customer(biz, gw, "Ana", who="ana-1")
    net = SlowEar(9, ai_text="no debería usarse")
    _, res = gw_in(gw, "ana-1", "", media=NOTE, net=net)
    assert res == ["voice:sent"] and net.audio_tries == 2
    assert [m["body"] for m in net.gw] == [VC.ASK_AGAIN["es"]]
    assert events(biz, "voice.unread") and events(biz, "voice.asked_again")
    assert not events(biz, "ai.failed")
    with db.tx() as conn:
        out = conn.execute(db.messages.select().where(db.messages.c.business_id == biz["id"], db.messages.c.direction == "out")).mappings().one()
    assert out["by_ai"] is True


def test_the_ask_is_in_the_customers_language():
    biz, tg, gw = shop()
    auto(biz)
    customer(biz, gw, "Ann", who="ann-1")
    gw_in(gw, "ann-1", "Hello, do you have time on Saturday for a haircut please?", net=Net(ai_text="Yes, we do."))
    net = SlowEar(9)
    _, res = gw_in(gw, "ann-1", "", media=NOTE, net=net)
    assert res == ["voice:sent"] and net.gw[-1]["body"] == VC.ASK_AGAIN["en"]


def test_suggest_mode_sends_nothing_by_itself():
    biz, tg, gw = shop()
    with db.tx() as conn:
        AI.save(conn, biz, "t", provider="gemini", api_key="AIza-own-key", mode="suggest")
    customer(biz, gw, "Ana", who="ana-1")
    net = SlowEar(9)
    _, res = gw_in(gw, "ana-1", "", media=NOTE, net=net)
    assert not any(m.get("body") == VC.ASK_AGAIN["es"] for m in net.gw)
    assert not events(biz, "voice.asked_again") and events(biz, "voice.unread")


def test_the_ai_is_never_asked_with_her_own_turn_last():
    net = Net(ai_text="x")
    with pytest.raises(AI.AIError, match="nothing new"):
        AI._call("gemini", "k", "m", "sys", [("user", "Hola"), ("assistant", "¡Hola! ¿En qué le ayudo?")], net.http)
    assert not net.ai_calls
