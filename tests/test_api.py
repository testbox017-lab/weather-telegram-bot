"""API для Android-приложения (api.py), токены устройств (apptokens.py) и команда /app (handlers/app.py)."""
import base64
import json
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
from aiogram.filters import CommandObject  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

import api  # noqa: E402
import apptokens  # noqa: E402
import core  # noqa: E402
from alerts import Alerts  # noqa: E402
from apptokens import AppTokens, QrQueue  # noqa: E402
from handlers import app as app_router  # noqa: E402
from places import Favorites, LastPlaces  # noqa: E402
from subs import Subscriptions  # noqa: E402
from trips import Trips  # noqa: E402
from weather import Place  # noqa: E402

UID = 777
BAKHMACH = Place("Бахмач", 51.18, 32.83)


# ---------- Токены ----------

def test_token_is_stored_only_as_hash(tmp_path):
    t = AppTokens(tmp_path / "app_tokens.json")
    token = t.issue(UID, "Pixel")
    assert token and len(token) >= 40
    assert token not in json.dumps(t._data)
    assert t.check(token)["name"] == "Pixel"
    assert t.check(token + "x") is None and t.check(None) is None and t.check("") is None
    # переживает перезапуск: хеш в bot.db
    again = AppTokens(tmp_path / "app_tokens.json")
    assert again.check(token)["user"] == UID
    assert again.check(token)["level"] == "read"


def test_same_name_replaces_old_token(tmp_path):
    t = AppTokens(tmp_path / "app_tokens.json")
    old = t.issue(UID, "Pixel")
    new = t.issue(UID, "pixel")
    assert t.check(old) is None and t.check(new)
    assert len(t.list(UID)) == 1


def test_revoke_by_number_and_name(tmp_path):
    t = AppTokens(tmp_path / "app_tokens.json")
    a = t.issue(UID, "Phone", now=datetime(2026, 12, 1, tzinfo=timezone.utc))
    b = t.issue(UID, "Tablet", now=datetime(2026, 12, 2, tzinfo=timezone.utc))
    other = t.issue(1, "Phone")
    assert t.revoke(UID, "2")["name"] == "Tablet" and t.check(b) is None
    assert t.revoke(UID, "nope") is None and t.revoke(UID, "5") is None
    assert t.revoke(UID, "phone")["name"] == "Phone" and t.check(a) is None
    assert t.check(other)  # чужое устройство с тем же именем не тронуто


def test_device_limit_and_level(tmp_path):
    t = AppTokens(tmp_path / "app_tokens.json")
    for i in range(apptokens.DEVICE_LIMIT):
        assert t.issue(UID, f"d{i}")
    assert t.issue(UID, "extra") is None
    assert t.issue(UID, "d0", level="full")  # замена существующего — не новое устройство
    assert t.check(t.issue(2, "x", level="bogus"))["level"] == "read"


def test_touch_writes_last_request(tmp_path):
    t = AppTokens(tmp_path / "app_tokens.json")
    token = t.issue(UID, "Pixel")
    t.touch(token, now=datetime(2026, 12, 18, 7, 0, tzinfo=timezone.utc))
    assert t.check(token)["last"].startswith("2026-12-18T07:00")
    t.touch("unknown")  # не падает


# ---------- API ----------

def test_port_from_env():
    assert api.port_from_env({}) is None
    assert api.port_from_env({"API_PORT": "abc"}) is None
    assert api.port_from_env({"API_PORT": "0"}) is None
    assert api.port_from_env({"API_PORT": "70000"}) is None
    assert api.port_from_env({"API_PORT": " 8085 "}) == 8085


@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "saved", Favorites(tmp_path / "saved_places.json"))
    monkeypatch.setattr(core, "last_places", LastPlaces(tmp_path / "last_places.json"))
    monkeypatch.setattr(core, "alerts", Alerts(tmp_path / "alerts.json"))
    monkeypatch.setattr(core, "subs", Subscriptions(tmp_path / "subscriptions.json"))
    monkeypatch.setattr(core, "trips", Trips(tmp_path / "trips.json"))
    tokens = AppTokens(tmp_path / "app_tokens.json")
    monkeypatch.setattr(core, "app_tokens", tokens)
    monkeypatch.setattr(core, "app_qr", QrQueue(tmp_path / "app_qr.json"))
    return tokens


@pytest_asyncio.fixture
async def client(stores):
    c = TestClient(TestServer(api.build_app(stores)))
    await c.start_server()
    token = stores.issue(UID, "Pixel")
    c.headers = {"Authorization": f"Bearer {token}"}
    yield c
    await c.close()


async def get(c, path, auth=True):
    return await c.get(path, headers=c.headers if auth else None)


@pytest.mark.asyncio
async def test_health_needs_no_token(client):
    r = await get(client, "/api/v1/health", auth=False)
    assert r.status == 200 and (await r.json())["ok"] is True


@pytest.mark.asyncio
async def test_unauthorized_without_or_with_bad_token(client):
    assert (await get(client, "/api/v1/places", auth=False)).status == 401
    r = await client.get("/api/v1/places", headers={"Authorization": "Bearer wrong"})
    assert r.status == 401 and (await r.json())["error"] == "unauthorized"


@pytest.mark.asyncio
async def test_revoked_token_stops_working(client, stores):
    assert (await get(client, "/api/v1/me")).status == 200
    stores.revoke(UID, "Pixel")
    assert (await get(client, "/api/v1/me")).status == 401


@pytest.mark.asyncio
async def test_me(client):
    r = await get(client, "/api/v1/me")
    body = await r.json()
    assert body["user"] == UID and body["device"] == "Pixel" and body["level"] == "read"
    assert body["lang"] in ("ru", "uk", "en") and body["api"] == api.VERSION


@pytest.mark.asyncio
async def test_places(client):
    core.saved.add(UID, BAKHMACH)
    core.saved.add(UID, Place("Киев", 50.45, 30.52))
    core.saved.rename(UID, 50.45, 30.52, "Дом")
    core.last_places.set(UID, BAKHMACH)
    body = await (await get(client, "/api/v1/places")).json()
    assert [p["name"] for p in body["places"]] == ["Бахмач", "Дом"]
    assert [p["custom"] for p in body["places"]] == [False, True]
    assert body["last"]["name"] == "Бахмач"


@pytest.mark.asyncio
async def test_weather_returns_bot_text_and_charts(client, monkeypatch):
    seen = {}

    async def fake_build(place, days, header="", data=None):
        seen["place"], seen["days"] = place, days
        return ({"current": {"time": "2026-12-18T09:00", "temperature_2m": -3.2, "junk": 1}, "timezone": "Europe/Kyiv"},
                "<b>Сводка</b>", [b"PNG1", b"PNG2"], "📍 short")

    monkeypatch.setattr(core, "build_weather", fake_build)
    core.saved.add(UID, Place("Дача", 51.18, 32.83))
    body = await (await get(client, "/api/v1/weather?lat=51.18&lon=32.83&days=7")).json()
    assert seen["days"] == 7 and seen["place"].name == "Дача"  # название — как в «Моих местах»
    assert body["text"] == "<b>Сводка</b>" and body["short"] == "📍 short"
    assert [base64.b64decode(c) for c in body["charts"]] == [b"PNG1", b"PNG2"]
    assert body["current"] == {"time": "2026-12-18T09:00", "temperature_2m": -3.2}
    body = await (await get(client, "/api/v1/weather?lat=51.18&lon=32.83&charts=0")).json()
    assert seen["days"] == 1 and body["charts"] == []


@pytest.mark.asyncio
async def test_weather_bad_coords(client):
    assert (await get(client, "/api/v1/weather")).status == 400
    assert (await get(client, "/api/v1/weather?lat=x&lon=1")).status == 400
    r = await get(client, "/api/v1/weather?lat=95&lon=1")
    assert r.status == 400 and "range" in (await r.json())["error"]


@pytest.mark.asyncio
async def test_weather_failure_is_500_json(client, monkeypatch):
    async def broken(*a, **kw):
        raise RuntimeError("open-meteo down")

    monkeypatch.setattr(core, "build_weather", broken)
    r = await get(client, "/api/v1/weather?lat=51.18&lon=32.83")
    assert r.status == 500 and (await r.json())["error"] == "internal error"


@pytest.mark.asyncio
async def test_table(client, monkeypatch):
    calls = []

    class Client:
        async def fetch(self, place, days):
            calls.append(days)
            return {"hourly": {"time": []}}

    monkeypatch.setattr(core, "client", Client(), raising=False)
    monkeypatch.setattr(api, "format_table", lambda name, data: f"<pre>{name}</pre>")
    body = await (await get(client, "/api/v1/table?lat=51.18&lon=32.83")).json()
    assert calls == [4] and body["text"].startswith("<pre>")


@pytest.mark.asyncio
async def test_alerts_subs_trips(client):
    a = core.alerts.add(UID, BAKHMACH)
    core.alerts.toggle(UID, a["id"], "fog")
    now = datetime(2026, 12, 18, 6, 0, tzinfo=timezone.utc)
    core.subs.add(UID, BAKHMACH, {"times": ["07:30"], "days": [0, 1, 2, 3, 4]}, "Europe/Kyiv", now,
                  short=True, cond="precip")
    start = date.today() + timedelta(days=3)
    core.trips.add(UID, [(Place("Львов", 49.84, 24.03), start, start + timedelta(days=2))], now)

    body = await (await get(client, "/api/v1/alerts")).json()
    kinds = {k["code"]: k["on"] for k in body["alerts"][0]["kinds"]}
    assert body["alerts"][0]["name"] == "Бахмач" and kinds["fog"] is False and kinds["frost"] is True

    body = await (await get(client, "/api/v1/subs")).json()
    s = body["subs"][0]
    assert s["short"] is True and "07:30" in s["schedule"] and s["condition"]

    body = await (await get(client, "/api/v1/trips")).json()
    t = body["trips"][0]
    assert "Львов" in t["title"] and t["start"] == start.isoformat()


@pytest.mark.asyncio
async def test_other_users_data_is_not_visible(client):
    core.saved.add(1, Place("Чужое", 10.0, 10.0))
    body = await (await get(client, "/api/v1/places")).json()
    assert body["places"] == []


# ---------- /app ----------

class FakeMessage:
    def __init__(self, uid, chat_type="private"):
        self.chat = SimpleNamespace(id=uid, type=chat_type)
        self.from_user = SimpleNamespace(id=uid)
        self.texts, self.photos = [], []

    async def answer(self, text, **kw):
        self.texts.append(text)

    async def answer_photo(self, photo, caption=None, **kw):
        self.photos.append((photo, caption))
        return SimpleNamespace(message_id=1)


def cmd(args):
    return CommandObject(prefix="/", command="app", args=args)


@pytest.fixture
def owner(monkeypatch, stores):
    monkeypatch.setenv("ADMIN_CHAT_ID", str(UID))
    monkeypatch.delenv("API_PUBLIC_URL", raising=False)
    monkeypatch.delenv("API_PORT", raising=False)
    return stores


@pytest.mark.asyncio
async def test_app_only_in_private_chat(owner):
    m = FakeMessage(-100500, chat_type="group")
    await app_router.app_cmd(m, cmd("add phone"))
    assert "личном чате" in m.texts[0] and owner.list(-100500) == []


@pytest.mark.asyncio
async def test_each_user_connects_own_phone(owner, monkeypatch):
    """Не только владелец: родные подключают телефон в своей личке, токен видит только их данные."""
    monkeypatch.setattr(app_router, "qr_png", lambda text: b"png")
    m = FakeMessage(5)
    await app_router.app_cmd(m, cmd("add phone"))
    assert [r["name"] for r in owner.list(5)] == ["phone"] and owner.list(UID) == []


@pytest.mark.asyncio
async def test_app_add_sends_qr_with_token(owner, monkeypatch):
    monkeypatch.setenv("API_PUBLIC_URL", "https://vps.tail1234.ts.net/")
    monkeypatch.setenv("API_PORT", "8085")
    payloads = []
    monkeypatch.setattr(app_router, "qr_png", lambda text: payloads.append(text) or b"png")
    m = FakeMessage(UID)
    await app_router.app_cmd(m, cmd("add Pixel 8"))
    data = json.loads(payloads[0])
    assert data["url"] == "https://vps.tail1234.ts.net" and owner.check(data["token"])["name"] == "Pixel 8"
    caption = m.photos[0][1]
    assert "5" in caption and "API_PORT" not in caption and "API_PUBLIC_URL" not in caption
    assert data["token"] not in caption
    # удаление QR поставлено в очередь в базе: срок — через 5 минут
    soon = datetime.now(timezone.utc) + timedelta(seconds=app_router.QR_TTL)
    assert core.app_qr.due(soon - timedelta(seconds=30)) == []
    assert core.app_qr.due(soon + timedelta(seconds=5)) == [(UID, 1)]


@pytest.mark.asyncio
async def test_app_add_warns_without_url_and_port(owner, monkeypatch):
    monkeypatch.setattr(app_router, "qr_png", lambda text: b"png")
    m = FakeMessage(UID)
    await app_router.app_cmd(m, cmd("add"))
    caption = m.photos[0][1]
    assert "API_PUBLIC_URL" in caption and "API_PORT" in caption
    assert owner.list(UID)[0]["name"] == "phone"


def test_real_qr_is_png():
    png = app_router.qr_png(app_router.qr_payload("https://x", "t" * 43))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


@pytest.mark.asyncio
async def test_app_list_and_revoke(owner):
    owner.issue(UID, "Pixel")
    m = FakeMessage(UID)
    await app_router.app_cmd(m, cmd("list"))
    assert "1. Pixel" in m.texts[-1] and "ещё не подключалось" in m.texts[-1]
    await app_router.app_cmd(m, cmd("revoke 1"))
    assert "Pixel" in m.texts[-1] and owner.list(UID) == []
    await app_router.app_cmd(m, cmd("revoke 1"))
    assert "Нет такого" in m.texts[-1]
    await app_router.app_cmd(m, cmd("list"))
    assert "нет" in m.texts[-1]
    await app_router.app_cmd(m, cmd(None))
    assert "/app add" in m.texts[-1]


# ---------- Удаление QR: очередь в базе ----------

def test_qr_queue_survives_restart(tmp_path):
    q = QrQueue(tmp_path / "app_qr.json")
    t0 = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    q.add(UID, 10, t0 + timedelta(minutes=5))
    q.add(UID, 11, t0 + timedelta(minutes=10))
    again = QrQueue(tmp_path / "app_qr.json")  # бот перезапустили деплоем
    assert again.due(t0) == []
    assert again.due(t0 + timedelta(minutes=6)) == [(UID, 10)]
    again.done(UID, 10)
    assert QrQueue(tmp_path / "app_qr.json").due(t0 + timedelta(hours=1)) == [(UID, 11)]


def test_qr_queue_ignores_broken_keys_and_dates(tmp_path):
    q = QrQueue(tmp_path / "app_qr.json")
    q._data.update({"junk": "2026-12-18T09:00:00+00:00", f"{UID}:12": "not a date"})
    q._save()
    again = QrQueue(tmp_path / "app_qr.json")
    assert again.due(datetime(2000, 1, 1, tzinfo=timezone.utc)) == [(UID, 12)]


class FakeBot:
    def __init__(self, fail=()):
        self.deleted, self.fail = [], set(fail)

    async def delete_message(self, chat_id, message_id):
        if message_id in self.fail:
            raise RuntimeError("message to delete not found")
        self.deleted.append((chat_id, message_id))


@pytest.mark.asyncio
async def test_clean_due_deletes_expired_only(stores):
    now = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
    core.app_qr.add(UID, 1, now - timedelta(minutes=1))
    core.app_qr.add(UID, 2, now - timedelta(hours=3))  # остался с прошлого запуска
    core.app_qr.add(UID, 3, now + timedelta(minutes=4))
    bot = FakeBot(fail={2})
    assert await app_router.clean_due(bot, now) == 2
    assert bot.deleted == [(UID, 1)]
    assert core.app_qr.due(now + timedelta(minutes=5)) == [(UID, 3)]  # неудачное тоже снято с очереди
