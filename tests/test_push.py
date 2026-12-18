"""Push в Android-приложение (push.py), FCM-токены устройств (apptokens.py), /api/v1/push и /app test."""
import asyncio
import base64
import json
import os
import tempfile
from datetime import datetime
from types import SimpleNamespace

import pytest
import pytest_asyncio

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
from aiogram.filters import CommandObject  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

import api  # noqa: E402
import core  # noqa: E402
import dates  # noqa: E402
import push  # noqa: E402
from apptokens import AppTokens  # noqa: E402
from handlers import app as app_router  # noqa: E402

UID = 777


@pytest.fixture
def tokens(tmp_path, monkeypatch):
    t = AppTokens(tmp_path / "app_tokens.json")
    monkeypatch.setattr(core, "app_tokens", t)
    return t


class FakeFcm:
    project = "test"

    def __init__(self, results=None):
        self.sent, self.results = [], results or {}

    async def send(self, session, device_token, data):
        self.sent.append((device_token, data))
        return self.results.get(device_token, "ok")


@pytest.fixture
def fcm(monkeypatch):
    f = FakeFcm()
    monkeypatch.setattr(push, "fcm", f)
    monkeypatch.setattr(core, "client", SimpleNamespace(session=object()), raising=False)
    return f


def test_plain_text_for_notification():
    assert push.plain("⚠️ <b>Дача &amp; сад</b>\n<i>мороз</i> &lt;-5") == "⚠️ Дача & сад\nмороз <-5"
    long = push.plain("x" * (push.BODY_LIMIT + 50))
    assert len(long) == push.BODY_LIMIT and long.endswith("…")


def test_quiet_hours_by_kyiv_time():
    assert push.quiet(datetime(2026, 12, 18, 23, 30, tzinfo=dates.LOCAL_TZ))
    assert push.quiet(datetime(2026, 12, 18, 6, 59, tzinfo=dates.LOCAL_TZ))
    assert not push.quiet(datetime(2026, 12, 18, 7, 0, tzinfo=dates.LOCAL_TZ))


def test_push_token_per_device(tokens):
    a = tokens.issue(UID, "Pixel")
    b = tokens.issue(UID, "Tablet")
    assert tokens.set_push(a, "fcm-1") and tokens.push_targets(UID) == ["fcm-1"]
    assert tokens.set_push(b, "fcm-1")  # тот же телефон переподключили под другим именем
    assert tokens.push_targets(UID) == ["fcm-1"] and tokens.check(a).get("fcm") is None
    assert AppTokens(tokens.path).push_targets(UID) == ["fcm-1"]  # в базе
    tokens.drop_push("fcm-1")
    assert tokens.push_targets(UID) == []
    assert not tokens.set_push("wrong", "x")
    tokens.set_push(a, "fcm-2")
    tokens.set_push(a, None)
    assert tokens.push_targets(UID) == []


def test_fcm_disabled_without_or_with_bad_key(tmp_path):
    assert push.Fcm.from_env({}) is None
    assert push.Fcm.from_env({"FCM_CREDENTIALS": str(tmp_path / "missing.json")}) is None
    bad = tmp_path / "bad.json"
    bad.write_text('{"project_id": "p"}')
    assert push.Fcm.from_env({"FCM_CREDENTIALS": str(bad)}) is None


def test_jwt_is_signed_with_service_account_key(tmp_path):
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding, rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    f = tmp_path / "sa.json"
    f.write_text(json.dumps({"project_id": "weather", "client_email": "bot@weather.iam", "private_key": pem}))
    fcm = push.Fcm.from_env({"FCM_CREDENTIALS": str(f)})
    assert fcm.project == "weather"
    jwt = fcm._assertion(1_700_000_000)
    head, claims, sig = jwt.split(".")
    pad = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
    body = json.loads(pad(claims))
    assert body["iss"] == "bot@weather.iam" and body["exp"] - body["iat"] == 3600
    assert "firebase.messaging" in body["scope"]
    key.public_key().verify(pad(sig), f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())


@pytest.mark.asyncio
async def test_deliver_to_this_chat_phones_and_drop_stale(tokens, fcm):
    tokens.set_push(tokens.issue(UID, "Pixel"), "good")
    tokens.set_push(tokens.issue(UID, "Old"), "stale")
    tokens.set_push(tokens.issue(1, "Other"), "other-chat")
    fcm.results = {"stale": "gone"}
    n = await push.deliver(UID, "alert", "⚠️ <b>Дача</b>\nЗаморозок", key="alert:1", silent=True)
    assert n == 1
    sent = {t: d for t, d in fcm.sent}
    assert set(sent) == {"good", "stale"}  # чужой чат не получил
    d = sent["good"]
    assert d["kind"] == "alert" and d["body"] == "⚠️ Дача\nЗаморозок" and d["key"] == "alert:1"
    assert d["silent"] == "1" and d["title"] == "⚠️ Предупреждение"
    assert all(isinstance(v, str) for v in d.values())  # FCM data — только строки
    assert tokens.push_targets(UID) == ["good"]


@pytest.mark.asyncio
async def test_no_push_without_key_or_devices(tokens, monkeypatch):
    monkeypatch.setattr(push, "fcm", None)
    tokens.set_push(tokens.issue(UID, "Pixel"), "good")
    assert await push.deliver(UID, "alert", "x") == 0
    push.feed(UID, "alert", "x")  # не падает и ничего не запускает
    assert not push._tasks


class SendBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text, kw))
        return SimpleNamespace(message_id=1)


@pytest.mark.asyncio
async def test_send_goes_to_telegram_and_phone(tokens, fcm):
    tokens.set_push(tokens.issue(UID, "Pixel"), "good")
    bot = SendBot()
    await push.send(bot, UID, "🔔 <b>Бахмач</b> −3°", "sub", key="sub:2", reply_markup="kb")
    assert bot.sent == [(UID, "🔔 <b>Бахмач</b> −3°", {"reply_markup": "kb"})]
    await asyncio.gather(*push._tasks)
    assert fcm.sent[0][1]["kind"] == "sub" and fcm.sent[0][1]["body"] == "🔔 Бахмач −3°"


@pytest_asyncio.fixture
async def client(tokens):
    c = TestClient(TestServer(api.build_app(tokens)))
    await c.start_server()
    token = tokens.issue(UID, "Pixel")
    c.headers = {"Authorization": f"Bearer {token}"}
    c.token = token
    yield c
    await c.close()


@pytest.mark.asyncio
async def test_api_registers_push_token_even_read_only(client, tokens, fcm):
    r = await client.post("/api/v1/push", json={"token": "fcm-abc"}, headers=client.headers)
    assert r.status == 200 and (await r.json())["enabled"] is True
    assert tokens.push_targets(UID) == ["fcm-abc"]
    me = await (await client.get("/api/v1/me", headers=client.headers)).json()
    assert me["push"] is True
    assert (await client.post("/api/v1/push", json={"token": 5}, headers=client.headers)).status == 400
    await client.post("/api/v1/push", json={"token": None}, headers=client.headers)
    assert tokens.push_targets(UID) == []


class FakeMessage:
    def __init__(self, uid):
        self.chat = SimpleNamespace(id=uid, type="private")
        self.from_user = SimpleNamespace(id=uid)
        self.texts = []

    async def answer(self, text, **kw):
        self.texts.append(text)


def cmd(args):
    return CommandObject(prefix="/", command="app", args=args)


@pytest.mark.asyncio
async def test_app_test_and_list(tokens, monkeypatch):
    m = FakeMessage(UID)
    monkeypatch.setattr(push, "fcm", None)
    await app_router.app_cmd(m, cmd("test"))
    assert "выключены" in m.texts[-1]
    f = FakeFcm()
    monkeypatch.setattr(push, "fcm", f)
    monkeypatch.setattr(core, "client", SimpleNamespace(session=object()), raising=False)
    token = tokens.issue(UID, "Pixel")
    await app_router.app_cmd(m, cmd("test"))
    assert "Откройте приложение" in m.texts[-1]
    tokens.set_push(token, "fcm-1")
    tokens.set_push(tokens.issue(5, "Чужой"), "fcm-other")
    await app_router.app_cmd(m, cmd("test"))
    assert m.texts[-1].endswith("1") and [t for t, d in f.sent] == ["fcm-1"]
    assert f.sent[0][1]["silent"] == "0"
    await app_router.app_cmd(m, cmd("list"))
    assert "👁 🔔 Pixel" in m.texts[-1] and "/app test" in m.texts[-1]
