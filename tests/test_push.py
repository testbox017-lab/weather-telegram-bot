"""Push в Android-приложение (push.py), FCM-токены устройств (apptokens.py), /api/v1/push и /app test."""
import asyncio
import base64
import json
import os
import tempfile
from datetime import datetime
from types import SimpleNamespace

import aiohttp
import pytest
import pytest_asyncio

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
from aiogram.filters import CommandObject  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

import api  # noqa: E402
import core  # noqa: E402
import dates  # noqa: E402
import push  # noqa: E402
from apptokens import FEED_LIMIT, AppFeed, AppTokens  # noqa: E402
from handlers import app as app_router  # noqa: E402
from weather import Place  # noqa: E402

UID = 777


@pytest.fixture
def tokens(tmp_path, monkeypatch):
    t = AppTokens(tmp_path / "app_tokens.json")
    monkeypatch.setattr(core, "app_tokens", t)
    monkeypatch.setattr(core, "app_feed", AppFeed(tmp_path / "app_feed.json"))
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
    monkeypatch.setattr(push, "RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(push, "_early", {})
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


@pytest.mark.asyncio
async def test_push_check_goes_only_to_asking_phone(client, tokens, fcm, monkeypatch):
    tokens.set_push(tokens.issue(UID, "Другой"), "fcm-other")

    async def check(**body):
        return (await client.post("/api/v1/push/test", json=body, headers=client.headers)).status
    assert await check(id="p1") == 409                       # FCM-токена ещё нет
    tokens.set_push(client.token, "fcm-abc")
    assert [await check(), await check(id=""), await check(id="p", delay=61), await check(id="p", delay="x")] == [400] * 4
    assert await check(id="p1") == 200
    assert [(t, d["probe"], d["kind"]) for t, d in fcm.sent] == [("fcm-abc", "p1", "test")]
    assert await check(id="p2") == 429                       # не чаще раза в 5 с
    monkeypatch.setattr(api, "PROBE_EVERY", 0)
    fcm.results = {"fcm-abc": "error"}
    assert await check(id="p3") == 502
    fcm.results = {"fcm-abc": "gone"}
    assert await check(id="p4") == 409 and tokens.push_targets(UID) == ["fcm-other"]


@pytest.mark.asyncio
async def test_push_check_with_delay_answers_at_once(client, tokens, fcm, monkeypatch):
    tokens.set_push(client.token, "fcm-abc")
    gate = api.asyncio.Event()
    monkeypatch.setattr(api, "_pause", lambda sec: gate.wait())
    r = await client.post("/api/v1/push/test", json={"id": "p1", "delay": 30}, headers=client.headers)
    assert r.status == 200 and not fcm.sent
    gate.set()
    await api.asyncio.gather(*list(api._tasks))
    assert fcm.sent[0][1]["probe"] == "p1"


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


def test_feed_store_keeps_last_messages(tmp_path):
    f = AppFeed(tmp_path / "app_feed.json")
    assert f.list(UID) == []
    for i in range(FEED_LIMIT + 5):
        f.add(UID, "sub", "sub:1", f"m{i}", now=1000 + i)
    f.add(1, "alert", "alert:1", "чужой")
    rows = f.list(UID)
    assert len(rows) == FEED_LIMIT and rows[0]["text"] == f"m{FEED_LIMIT + 4}"  # сначала новые
    assert rows[0]["id"] == FEED_LIMIT + 5 and rows[-1]["id"] == 6  # номера не сбрасываются
    assert [r["id"] for r in f.list(UID, before=10, limit=3)] == [9, 8, 7]
    assert AppFeed(f.path).list(UID, limit=1)[0]["sent"] == 1000 + FEED_LIMIT + 4  # в базе
    f.clear(UID)
    assert f.list(UID) == [] and f.list(1)[0]["text"] == "чужой"


@pytest.mark.asyncio
async def test_feed_only_for_chats_with_app(tokens, fcm):
    push.feed(UID, "alert", "<b>x</b>")
    assert core.app_feed.list(UID) == [] and not fcm.sent  # телефона нет — ничего не копим
    tokens.issue(UID, "Pixel")  # телефон без push (нет Firebase на телефоне) — лента всё равно пишется
    push.feed(UID, "weird", "<b>x</b>")
    row = core.app_feed.list(UID)[0]
    assert row["kind"] == "alert" and row["text"] == "x" and "place" not in row  # неизвестный вид — тревога
    assert not push._tasks


@pytest.mark.asyncio
async def test_push_carries_feed_id_and_place(tokens, fcm):
    tokens.set_push(tokens.issue(UID, "Pixel"), "good")
    bot = SendBot()
    await push.send(bot, UID, "⚠️ <b>Дача</b>\nЗаморозок", "alert", key="alert:3",
                    place=Place("Дача & сад", 51.181234, 32.8299))
    await asyncio.gather(*push._tasks)
    row = core.app_feed.list(UID)[0]
    assert row["place"] == {"name": "Дача & сад", "lat": 51.1812, "lon": 32.8299} and row["key"] == "alert:3"
    d = fcm.sent[0][1]
    assert d["id"] == str(row["id"]) and d["lat"] == "51.1812" and d["lon"] == "32.8299" and d["name"] == "Дача & сад"
    assert all(isinstance(v, str) for v in d.values())
    assert "place" not in bot.sent[0][2]  # в Telegram место не передаётся


@pytest.mark.asyncio
async def test_api_feed_newest_first_with_paging(client, tokens):
    for i in range(5):
        core.app_feed.add(UID, ["alert", "sub", "backup", "report", "trip"][i], "k", f"t{i}")
    core.app_feed.add(1, "alert", "k", "чужой")
    r = await client.get("/api/v1/feed?limit=2", headers=client.headers)
    body = await r.json()
    assert r.status == 200 and body["more"] is True
    assert [(x["id"], x["title"]) for x in body["items"]] == [(5, "🧳 Поездка"), (4, "📊 Отчёт")]
    body = await (await client.get("/api/v1/feed?before=3", headers=client.headers)).json()
    assert [x["text"] for x in body["items"]] == ["t1", "t0"] and body["more"] is False
    body = await (await client.get("/api/v1/feed", headers=client.headers)).json()
    assert len(body["items"]) == 5 and "чужой" not in [x["text"] for x in body["items"]]
    assert (await client.get("/api/v1/feed?before=x", headers=client.headers)).status == 400
    assert (await client.get("/api/v1/feed")).status == 401


@pytest.mark.asyncio
async def test_revoking_last_phone_clears_feed(tokens):
    tokens.issue(UID, "Pixel")
    tokens.issue(UID, "Tablet")
    core.app_feed.add(UID, "alert", "k", "x")
    m = FakeMessage(UID)
    await app_router.app_cmd(m, cmd("revoke Pixel"))
    assert core.app_feed.list(UID)  # второй телефон ещё подключён
    await app_router.app_cmd(m, cmd("revoke Tablet"))
    assert core.app_feed.list(UID) == []


@pytest.mark.asyncio
async def test_long_cyrillic_push_fits_fcm_limit(tokens, fcm):
    tokens.set_push(tokens.issue(UID, "Pixel"), "fcm-1")
    text = "🌧 " + "Дождь и ветер. " * 400
    assert await push.deliver(UID, "sub", text, extra={"id": "1", "name": "Бахмач"}) == 1
    data = fcm.sent[0][1]
    size = sum(len((k + v).encode("utf-8")) for k, v in data.items())
    assert 3700 < size <= push.PUSH_BYTES and data["body"].endswith("…") and "\ufffd" not in data["body"]
    assert push.clip("привет", 12) == "привет" and push.clip("привет", 11) == "прив…"


@pytest.mark.asyncio
async def test_push_retries_temporary_failure(tokens, fcm, monkeypatch):
    tokens.set_push(tokens.issue(UID, "Pixel"), "good")
    results = []

    async def send(session, token, data):
        fcm.sent.append(token)
        r = results.pop(0) if results else "ok"
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(fcm, "send", send)
    offline = aiohttp.ClientConnectionError("offline")
    for seq, tries, n in ((["retry", offline], 3, 1), ([TimeoutError()] * 3, 3, 0), (["error"], 1, 0),
                          ([ValueError()], 1, 0)):
        results[:], fcm.sent = seq, []
        assert await push.deliver(UID, "alert", "x", delays=push.RETRY_DELAYS) == n
        assert len(fcm.sent) == tries
    assert tokens.push_targets(UID) == ["good"]
    results[:], fcm.sent = ["retry"], []
    assert await push.deliver(UID, "test", "x") == 0 and len(fcm.sent) == 1  # /app test отвечает сразу


@pytest.mark.asyncio
async def test_push_goes_out_when_telegram_is_down_and_is_not_repeated(tokens, fcm):
    """Telegram не отвечает: push уходит всё равно, а повтор рассылки второй push не даёт."""
    tokens.set_push(tokens.issue(UID, "Pixel"), "good")
    bot = SendBot()

    async def down(*a, **kw):
        raise ConnectionError("telegram")
    ok, bot.send_message = bot.send_message, down
    for text in ("прогноз 1", "прогноз 2"):  # к повтору погода обновилась
        with pytest.raises(ConnectionError):
            await push.send(bot, UID, text, "sub", key="sub:2")
    with pytest.raises(ConnectionError):
        await push.send(bot, UID, "мороз", "alert", key="alert:1")
    with pytest.raises(ConnectionError):
        await push.send(bot, UID, "гроза", "alert", key="alert:1")  # другое событие — новый push
    bot.send_message = ok
    await push.send(bot, UID, "прогноз 3", "sub", key="sub:2")      # повтор удался
    await push.send(bot, UID, "завтра", "sub", key="sub:2")         # следующая рассылка
    await asyncio.gather(*push._tasks)
    assert [d["body"] for _, d in fcm.sent] == ["прогноз 1", "мороз", "гроза", "завтра"]
    assert not [k for k in push._early if k[1] == "sub"]


# ---------- Лента для приложения на ПК (/events) ----------

@pytest.mark.asyncio
async def test_events_after_number(client, tokens, monkeypatch):
    async def get(q=""):
        r = await client.get("/api/v1/events" + q, headers=client.headers)
        assert r.status == 200
        return await r.json()

    assert await get() == {"events": [], "last": 0, "more": False, "reset": False}
    core.app_feed.add(UID, "alert", "frost:1", "❄️ Бахмач\nЗаморозок до −3°", {"name": "Бахмач", "lat": 51.18, "lon": 32.83}, now=100)
    core.app_feed.add(UID, "sub", "sub", "x" * 200, now=200, silent=True)
    core.app_feed.add(1, "alert", "k", "чужой")
    body = await get("?after=0")
    assert body["events"] == [
        {"id": 1, "ts": 100, "cat": "alert", "head": "❄️ Бахмач", "text": "Заморозок до −3°", "key": "frost:1",
         "silent": False, "open": "51.18;32.83;Бахмач"},
        {"id": 2, "ts": 200, "cat": "sub", "head": "🔔 Рассылка", "text": "x" * 200, "key": "", "silent": True, "open": ""}]
    assert [e["id"] for e in (await get("?after=1"))["events"]] == [2]
    assert (await get("?after=2"))["events"] == []
    assert (await get("?after=9"))["reset"] is True  # лента начата заново
    monkeypatch.setattr(api, "EVENTS_PAGE", 1)
    body = await get("?after=0")
    assert body["more"] is True and [e["id"] for e in body["events"]] == [1]
    assert (await client.get("/api/v1/events?after=x", headers=client.headers)).status == 400
    assert (await client.get("/api/v1/events")).status == 401


@pytest.mark.asyncio
async def test_feed_remembers_quiet_hours(tokens, fcm, monkeypatch):
    tokens.issue(UID, "ПК")
    monkeypatch.setattr(push, "quiet", lambda now=None: True)
    push.feed(UID, "alert", "ночью")
    monkeypatch.setattr(push, "quiet", lambda now=None: False)
    push.feed(UID, "alert", "днём")
    assert [bool(r.get("silent")) for r in core.app_feed.list(UID)] == [False, True]
