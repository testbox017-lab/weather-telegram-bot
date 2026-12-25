"""API для Android-приложения (api.py), токены устройств (apptokens.py) и команда /app (handlers/app.py)."""
import base64
import asyncio
import json
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from html import escape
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
from apptokens import AppFeed, AppTokens, QrQueue  # noqa: E402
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
    monkeypatch.setattr(core, "app_feed", AppFeed(tmp_path / "app_feed.json"))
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
    # та же ссылка для этого же телефона — моноширинным текстом (нажатие копирует)
    assert f"<code>{escape(app_router.link_url(data['url'], data['token']))}</code>" in caption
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
    assert "1. 👁 Pixel" in m.texts[-1] and "ещё не подключалось" in m.texts[-1]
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


# ---------- Изменения из приложения (/app full) ----------

class SendBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))


@pytest_asyncio.fixture
async def full(stores):
    bot = SendBot()
    c = TestClient(TestServer(api.build_app(stores, bot)))
    await c.start_server()
    c.headers = {"Authorization": f"Bearer {stores.issue(UID, 'Pixel', level='full')}"}
    c.bot = bot
    yield c
    await c.close()


async def settle():
    """Дождаться фоновых сообщений в Telegram (api._background)."""
    await asyncio.gather(*api._tasks)


async def post(c, path, body):
    r = await c.post(path, json=body, headers=c.headers)
    await settle()
    return r


PLACE = {"name": "Бахмач", "lat": 51.18, "lon": 32.83}


def test_set_level_by_number_and_name(tmp_path):
    t = AppTokens(tmp_path / "app_tokens.json")
    token = t.issue(UID, "Pixel")
    assert t.set_level(UID, "1", "full")["level"] == "full"
    assert AppTokens(tmp_path / "app_tokens.json").check(token)["level"] == "full"  # сохранилось в базе
    assert t.set_level(UID, "pixel", "read")["level"] == "read"
    assert t.set_level(UID, "nope", "full") is None
    assert t.set_level(UID, "1", "admin") is None


@pytest.mark.asyncio
async def test_app_full_and_read(owner):
    token = owner.issue(UID, "Pixel")
    m = FakeMessage(UID)
    await app_router.app_cmd(m, cmd("full 1"))
    assert "Из приложения" in m.texts[-1] and owner.check(token)["level"] == "full"
    await app_router.app_cmd(m, cmd("list"))
    assert "1. ✏️ Pixel" in m.texts[-1]
    await app_router.app_cmd(m, cmd("read Pixel"))
    assert owner.check(token)["level"] == "read"
    await app_router.app_cmd(m, cmd("full 7"))
    assert "Нет такого" in m.texts[-1]


@pytest.mark.asyncio
async def test_read_only_device_cannot_change(client):
    r = await post(client, "/api/v1/places", PLACE)
    assert r.status == 403 and (await r.json())["error"] == "read only"
    assert core.saved.list(UID) == []


@pytest.mark.asyncio
async def test_bad_body_is_400(full):
    r = await full.post("/api/v1/places", data="not json", headers=full.headers)
    assert r.status == 400
    assert (await post(full, "/api/v1/places", {"name": "x"})).status == 400
    assert (await post(full, "/api/v1/places", {"lat": 95, "lon": 0})).status == 400
    assert full.bot.sent == []


@pytest.mark.asyncio
async def test_place_add_rename_delete_with_telegram_copy(full):
    r = await post(full, "/api/v1/places", PLACE)
    body = await r.json()
    assert r.status == 200 and body["result"] == "added" and "Бахмач" in body["message"]
    assert [p.name for p in core.saved.list(UID)] == ["Бахмач"]
    assert full.bot.sent[-1][0] == UID and full.bot.sent[-1][1].startswith("📱 Из приложения: ")
    assert (await (await post(full, "/api/v1/places", PLACE)).json())["result"] == "exists"

    core.subs.add(UID, BAKHMACH, {"times": ["08:00"]}, "Europe/Kyiv", datetime.now(timezone.utc))
    r = await post(full, "/api/v1/places/rename", {**PLACE, "new_name": "Дача <1>"})
    assert r.status == 200
    assert core.saved.list(UID)[0].name == "Дача <1>" and core.saved.is_custom(UID, 51.18, 32.83)
    assert core.subs.list(UID)[0]["name"] == "Дача <1>"  # как кнопка «✏️ Переименовать» — везде
    assert "&lt;1&gt;" in full.bot.sent[-1][1]  # HTML в Telegram экранирован
    assert (await post(full, "/api/v1/places/rename", {**PLACE, "new_name": ""})).status == 400

    r = await post(full, "/api/v1/places/delete", PLACE)
    assert r.status == 200 and core.saved.list(UID) == []
    assert (await post(full, "/api/v1/places/delete", PLACE)).status == 404
    assert (await post(full, "/api/v1/places/rename", {**PLACE, "new_name": "Х"})).status == 404


@pytest.mark.asyncio
async def test_rename_to_taken_name(full):
    core.saved.add(UID, BAKHMACH)
    core.saved.add(UID, Place("Киев", 50.45, 30.52))
    r = await post(full, "/api/v1/places/rename", {**PLACE, "new_name": "киев"})
    assert r.status == 409 and (await r.json())["error"] == "name taken"


@pytest.mark.asyncio
async def test_alerts_add_toggle_delete(full):
    r = await post(full, "/api/v1/alerts", PLACE)
    aid = (await r.json())["id"]
    assert core.alerts.get(UID, aid)["kinds"]
    r = await post(full, "/api/v1/alerts/toggle", {"id": aid, "kind": "frost"})
    assert (await r.json())["on"] is False and "frost" not in core.alerts.get(UID, aid)["kinds"]
    assert "выключено" in full.bot.sent[-1][1]
    r = await post(full, "/api/v1/alerts/toggle", {"id": aid, "kind": "frost"})
    assert (await r.json())["on"] is True
    assert (await post(full, "/api/v1/alerts/toggle", {"id": aid, "kind": "bogus"})).status == 400
    assert (await post(full, "/api/v1/alerts/toggle", {"id": 99, "kind": "frost"})).status == 404
    assert (await post(full, "/api/v1/alerts/delete", {"id": aid})).status == 200
    assert core.alerts.list(UID) == []
    assert (await post(full, "/api/v1/alerts/delete", {"id": "x"})).status == 400


@pytest.mark.asyncio
async def test_subs_add_short_delete(full, monkeypatch):
    class Client:
        async def timezone(self, place):
            return "Europe/Kyiv"

    monkeypatch.setattr(core, "client", Client(), raising=False)
    r = await post(full, "/api/v1/subs", {**PLACE, "schedule": "по будням 07:30", "condition": "если дождь",
                                         "short": True})
    body = await r.json()
    assert r.status == 200, body
    sub = core.subs.list(UID)[0]
    assert sub["sched"] == {"times": ["07:30"], "days": [0, 1, 2, 3, 4]} and sub["cond"] == "precip"
    assert sub["short"] is True and sub["tz"] == "Europe/Kyiv"
    assert (await post(full, "/api/v1/subs", {**PLACE, "schedule": "иногда"})).status == 400
    assert (await post(full, "/api/v1/subs", {**PLACE, "schedule": "08:00", "condition": "???"})).status == 400
    r = await post(full, "/api/v1/subs/short", {"id": sub["id"]})
    assert (await r.json())["short"] is False
    assert (await post(full, "/api/v1/subs/delete", {"id": sub["id"]})).status == 200
    assert core.subs.list(UID) == []
    assert (await post(full, "/api/v1/subs/delete", {"id": sub["id"]})).status == 404


@pytest.mark.asyncio
async def test_subs_timezone_failure(full, monkeypatch):
    class Client:
        async def timezone(self, place):
            raise RuntimeError("down")

    monkeypatch.setattr(core, "client", Client(), raising=False)
    r = await post(full, "/api/v1/subs", {**PLACE, "schedule": "08:00"})
    assert r.status == 502 and core.subs.list(UID) == [] and full.bot.sent == []


@pytest.mark.asyncio
async def test_search_uses_bot_geocoder(client, monkeypatch):
    class Client:
        async def find_cities(self, q):
            assert q == "Бахмач"
            return [BAKHMACH, Place("Бахмач-2", 51.2, 32.8)], False

    monkeypatch.setattr(core, "client", Client(), raising=False)
    r = await client.get("/api/v1/search?q=%20%D0%91%D0%B0%D1%85%D0%BC%D0%B0%D1%87", headers=client.headers)
    assert [p["name"] for p in (await r.json())["places"]] == ["Бахмач", "Бахмач-2"]
    assert (await client.get("/api/v1/search?q=a", headers=client.headers)).status == 400


@pytest.mark.asyncio
async def test_telegram_copy_failure_does_not_break_change(stores):
    class BrokenBot:
        async def send_message(self, *a, **kw):
            raise RuntimeError("blocked")

    c = TestClient(TestServer(api.build_app(stores, BrokenBot())))
    await c.start_server()
    try:
        headers = {"Authorization": f"Bearer {stores.issue(UID, 'Pixel', level='full')}"}
        r = await c.post("/api/v1/places", json=PLACE, headers=headers)
        assert r.status == 200 and core.saved.list(UID)
    finally:
        await c.close()


@pytest.mark.asyncio
async def test_phone_logs_out_itself(stores):
    bot = SendBot()
    c = TestClient(TestServer(api.build_app(stores, bot)))
    await c.start_server()
    try:
        read_only = stores.issue(UID, "Pixel")  # и телефону «только просмотр» можно отключиться
        other = stores.issue(UID, "Tablet")
        core.app_feed.add(UID, "alert", "k", "x")
        r = await c.post("/api/v1/logout", headers={"Authorization": f"Bearer {read_only}"})
        assert r.status == 200 and (await r.json())["ok"] is True
        assert stores.check(read_only) is None and [d["name"] for d in stores.list(UID)] == ["Tablet"]
        assert core.app_feed.list(UID)  # второй телефон ещё подключён — лента остаётся
        await settle()
        assert bot.sent == [(UID, "📱 Из приложения: 📴 Устройство «Pixel» отключено")]
        assert (await c.get("/api/v1/places", headers={"Authorization": f"Bearer {read_only}"})).status == 401
        assert (await c.post("/api/v1/logout", headers={"Authorization": f"Bearer {other}"})).status == 200
        assert stores.list(UID) == [] and core.app_feed.list(UID) == []
        assert (await c.post("/api/v1/logout", headers={"Authorization": f"Bearer {other}"})).status == 401
    finally:
        await c.close()


@pytest.mark.asyncio
async def test_widget_short_summary(client, monkeypatch):
    calls = []

    class Client:
        async def fetch(self, place, days):
            calls.append((place.name, days))
            return {"current": {"temperature_2m": -3.6, "apparent_temperature": -8.2, "weather_code": 71,
                                "wind_speed_10m": 4.4},
                    "daily": {"temperature_2m_min": [-7.4], "temperature_2m_max": [-1.2],
                              "precipitation_probability_max": [60]}}

    monkeypatch.setattr(core, "client", Client(), raising=False)
    r = await get(client, "/api/v1/widget")
    assert r.status == 404 and (await r.json())["error"] == "no place"  # мест ещё нет
    core.last_places.set(UID, Place("Киев", 50.45, 30.52))
    assert (await (await get(client, "/api/v1/widget")).json())["place"]["name"] == "Киев"
    core.saved.add(UID, BAKHMACH)  # «Мои места» важнее последнего
    body = await (await get(client, "/api/v1/widget")).json()
    assert body["place"]["name"] == "Бахмач" and body["emoji"] == "🌨" and body["text"] == "Небольшой снег"
    assert (body["temp"], body["feels"], body["min"], body["max"], body["rain"], body["wind"]) == (-4, -8, -7, -1, 60, 4)
    body = await (await get(client, "/api/v1/widget?lat=50.45&lon=30.52")).json()
    assert body["place"]["lat"] == 50.45 and calls[-1][1] == 1


# ---------- Tailscale Funnel: выключатель, лимиты, обмен токена из QR ----------

FUNNEL = {api.FUNNEL_HEADER: "?1", "X-Forwarded-For": "203.0.113.7"}


def test_funnel_url_from_env():
    assert api.funnel_url_from_env({}) == ""
    assert api.funnel_url_from_env({"API_FUNNEL_URL": "http://x.ts.net"}) == ""  # только https
    assert api.funnel_url_from_env({"API_FUNNEL_URL": " https://vps.tail1.ts.net/ "}) == "https://vps.tail1.ts.net"


class DeleteBot:
    def __init__(self):
        self.deleted, self.sent = [], []

    async def delete_message(self, chat_id, message_id):
        self.deleted.append((chat_id, message_id))

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))


@pytest_asyncio.fixture
async def funnel(stores, monkeypatch):
    monkeypatch.setenv("API_FUNNEL_URL", "https://vps.tail1.ts.net")
    bot = DeleteBot()
    c = TestClient(TestServer(api.build_app(stores, bot)))
    await c.start_server()
    c.bot = bot
    yield c
    await c.close()


def hdr(token=None, ip="203.0.113.7", public=True):
    h = {api.FUNNEL_HEADER: "?1", "X-Forwarded-For": ip} if public else {}
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


@pytest.mark.asyncio
async def test_funnel_requests_refused_without_funnel_url(client, monkeypatch):
    monkeypatch.delenv("API_FUNNEL_URL", raising=False)
    r = await client.get("/api/v1/places", headers={**client.headers, **FUNNEL})
    assert r.status == 403 and (await r.json())["error"] == "funnel disabled"
    assert (await client.get("/api/v1/health", headers=FUNNEL)).status == 403
    # через Tailscale — как раньше
    assert (await get(client, "/api/v1/places")).status == 200


@pytest.mark.asyncio
async def test_funnel_permanent_token_works(funnel, stores):
    token = stores.issue(UID, "Pixel")
    r = await funnel.get("/api/v1/me", headers=hdr(token))
    assert r.status == 200 and (await r.json())["funnel"] is True
    r = await funnel.get("/api/v1/me", headers=hdr(token, public=False))
    assert (await r.json())["funnel"] is False


@pytest.mark.asyncio
async def test_qr_token_via_funnel_only_for_link(funnel, stores):
    qr = stores.issue(UID, "Pixel", qr=True)
    stores.set_qr_message(qr, UID, 42)
    core.app_qr.add(UID, 42, datetime.now(timezone.utc) + timedelta(minutes=5))
    assert (await funnel.get("/api/v1/places", headers=hdr(qr))).status == 401
    r = await funnel.post("/api/v1/link", headers=hdr(qr))
    body = await r.json()
    assert r.status == 200 and body["token"] != qr
    new = body["token"]
    await settle()
    # токен из QR больше не работает нигде, постоянный — везде; QR удалён сразу и снят с очереди
    assert stores.check(qr) is None and stores.check(new)["name"] == "Pixel"
    assert "qr_until" not in stores.check(new) and "qr_msg" not in stores.check(new)
    assert funnel.bot.deleted == [(UID, 42)]
    assert core.app_qr.due(datetime.now(timezone.utc) + timedelta(hours=1)) == []
    assert (await funnel.get("/api/v1/places", headers=hdr(new))).status == 200
    # повторный обмен постоянного токена ничего не меняет
    r = await funnel.post("/api/v1/link", headers=hdr(new))
    assert (await r.json())["token"] == new


@pytest.mark.asyncio
async def test_qr_token_via_tailnet_still_works_for_old_app(funnel, stores):
    qr = stores.issue(UID, "Pixel", qr=True)
    assert (await funnel.get("/api/v1/places", headers=hdr(qr, public=False))).status == 200
    r = await funnel.post("/api/v1/link", headers=hdr(qr, public=False))
    assert r.status == 200 and stores.check((await r.json())["token"])


@pytest.mark.asyncio
async def test_unused_qr_token_expires_everywhere(funnel, stores):
    qr = stores.issue(UID, "Pixel", qr=True,
                      now=datetime.now(timezone.utc) - timedelta(seconds=apptokens.QR_LINK_TTL + 1))
    assert (await funnel.post("/api/v1/link", headers=hdr(qr))).status == 401
    assert (await funnel.post("/api/v1/link", headers=hdr(qr, public=False))).status == 401
    assert (await funnel.get("/api/v1/places", headers=hdr(qr, public=False))).status == 401


@pytest.mark.asyncio
async def test_old_app_living_on_qr_token_is_not_cut_off(funnel, stores):
    """Приложение без /link осталось с токеном из QR: им уже пользовались — срок его не касается."""
    past = datetime.now(timezone.utc) - timedelta(days=3)
    qr = stores.issue(UID, "Old", qr=True, now=past)
    stores.touch(qr, now=past + timedelta(minutes=1))
    assert stores.drop_expired() == []
    assert (await funnel.get("/api/v1/places", headers=hdr(qr, public=False))).status == 200


def test_drop_expired_removes_only_unused_qr(tmp_path):
    path = tmp_path / "app_tokens.json"
    t = AppTokens(path)
    now = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    old = now - timedelta(minutes=11)
    t.issue(UID, "Unused", qr=True, now=old)
    t.issue(UID, "Fresh", qr=True, now=now)
    t.issue(UID, "Permanent", now=old)  # без QR, ещё не подключалось — не трогаем
    t.link(t.issue(UID, "Linked", qr=True, now=old))
    assert [r["name"] for r in t.drop_expired(now)] == ["Unused"]
    assert sorted(r["name"] for r in AppTokens(path).list(UID)) == ["Fresh", "Linked", "Permanent"]
    assert t.drop_expired(now) == []


@pytest.mark.asyncio
async def test_qr_cleaner_drops_unused_token(stores):
    stores.issue(UID, "Unused", qr=True, now=datetime.now(timezone.utc) - timedelta(hours=1))
    task = asyncio.create_task(app_router.qr_cleaner(FakeBot(), every=60))
    await asyncio.sleep(0.05)
    task.cancel()
    assert stores.list(UID) == []


def test_qr_valid_and_link_unknown(tmp_path):
    t = AppTokens(tmp_path / "app_tokens.json")
    now = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
    qr = t.issue(UID, "P", qr=True, now=now)
    rec = t.check(qr)
    assert AppTokens.qr_valid(rec, now + timedelta(seconds=599))
    assert not AppTokens.qr_valid(rec, now + timedelta(seconds=600))
    assert not AppTokens.qr_valid({"qr_until": "bad"}) and not AppTokens.qr_valid({})
    assert t.link("nope") is None and t.link(None) is None


@pytest.mark.asyncio
async def test_funnel_bad_tokens_block_only_that_ip(funnel, stores):
    token = stores.issue(UID, "Pixel")
    for _i in range(api.Limiter.BAD):
        assert (await funnel.get("/api/v1/me", headers=hdr("wrong"))).status == 401
    # с этого адреса неверные токены — 429, а верный проходит (иначе старый телефон закрыл бы дорогу новому QR)
    assert (await funnel.get("/api/v1/me", headers=hdr("wrong"))).status == 429
    assert (await funnel.get("/api/v1/me", headers=hdr(token))).status == 200
    assert (await funnel.get("/api/v1/me", headers=hdr(token, ip="198.51.100.9"))).status == 200
    # через Tailscale лимитов нет
    assert (await funnel.get("/api/v1/me", headers=hdr(token, public=False))).status == 200


def test_limiter_rate_and_windows():
    now = [0.0]
    lim = api.Limiter(clock=lambda: now[0])
    for _i in range(lim.RATE):
        assert lim.allow("a")
    assert not lim.allow("a") and lim.allow("b")
    now[0] += lim.RATE_WINDOW
    assert lim.allow("a")
    for _i in range(lim.BAD):
        assert not lim.blocked("c")
        lim.failed("c")
    assert lim.blocked("c")
    now[0] += lim.BAD_WINDOW
    assert not lim.blocked("c") and "c" not in lim._bad


def test_limiter_forgets_when_too_many_ips(monkeypatch):
    lim = api.Limiter()
    monkeypatch.setattr(api.Limiter, "MAX_IPS", 3)
    for ip in "abcd":
        lim.allow(ip)
    assert len(lim._hits) <= 3


def test_client_ip_from_forwarded_header():
    req = SimpleNamespace(headers={"X-Forwarded-For": "203.0.113.7, 10.0.0.1"}, remote="172.17.0.1")
    assert api.client_ip(req) == "203.0.113.7"
    assert api.client_ip(SimpleNamespace(headers={}, remote="172.17.0.1")) == "172.17.0.1"


@pytest.mark.asyncio
async def test_app_add_qr_has_funnel_address_and_message_id(owner, monkeypatch):
    monkeypatch.setenv("API_PUBLIC_URL", "http://vps.tail1.ts.net:8085")
    monkeypatch.setenv("API_FUNNEL_URL", "https://vps.tail1.ts.net/")
    monkeypatch.setenv("API_PORT", "8085")
    payloads = []
    monkeypatch.setattr(app_router, "qr_png", lambda text: payloads.append(text) or b"png")
    m = FakeMessage(UID)
    await app_router.app_cmd(m, cmd("add Pixel"))
    data = json.loads(payloads[0])
    assert data["url"] == "http://vps.tail1.ts.net:8085" and data["f"] == "https://vps.tail1.ts.net"
    rec = owner.check(data["token"])
    assert rec["qr_msg"] == [UID, 1] and "qr_until" in rec
    assert "Funnel" in m.photos[0][1]


def test_qr_payload_without_funnel_keeps_old_format():
    assert json.loads(app_router.qr_payload("http://x", "t")) == {"v": 1, "url": "http://x", "token": "t"}


def test_link_url_has_both_addresses():
    from urllib.parse import parse_qs, urlsplit
    link = app_router.link_url("http://vps.t.ts.net:8085", "tok-_1", "https://vps.t.ts.net")
    parts = urlsplit(link)
    assert link.startswith("weatherbot://link?")
    assert parse_qs(parts.query) == {"u": ["http://vps.t.ts.net:8085"], "f": ["https://vps.t.ts.net"], "t": ["tok-_1"]}
    assert "f=" not in app_router.link_url("http://x", "t")


@pytest.mark.asyncio
@pytest.mark.parametrize("lang", ["ru", "uk", "en"])
async def test_app_add_caption_fits_telegram_limit(owner, monkeypatch, lang):
    from i18n import use
    monkeypatch.setenv("API_PUBLIC_URL", "http://vps-e1465a4c.taile8bb5f.ts.net:8085")
    monkeypatch.setenv("API_FUNNEL_URL", "https://vps-e1465a4c.taile8bb5f.ts.net")
    monkeypatch.setattr(app_router, "qr_png", lambda text: b"png")
    use(lang)
    try:
        m = FakeMessage(UID)
        await app_router.app_cmd(m, cmd("add Pixel"))
    finally:
        use("ru")
    caption = m.photos[0][1]
    assert len(caption) <= 1024 and "weatherbot://link?" in caption and "&amp;" in caption


@pytest.mark.asyncio
async def test_link_repeat_returns_same_token_from_same_ip(funnel, stores, monkeypatch):
    qr = stores.issue(UID, "Pixel", qr=True)
    first = (await (await funnel.post("/api/v1/link", headers=hdr(qr))).json())["token"]
    # ответ потерялся: тот же токен из QR с того же адреса — тот же постоянный токен, с другого — отказ
    r = await funnel.post("/api/v1/link", headers=hdr(qr))
    assert r.status == 200 and (await r.json())["token"] == first
    assert (await funnel.post("/api/v1/link", headers=hdr(qr, ip="198.51.100.9"))).status == 401
    assert (await funnel.get("/api/v1/places", headers=hdr(qr))).status == 401  # только обмен
    assert len(stores.list(UID)) == 1
    now = apptokens.time.monotonic()
    monkeypatch.setattr(apptokens.time, "monotonic", lambda: now + apptokens.LINK_REPEAT_TTL + 1)
    assert stores.linked(qr, "203.0.113.7") is None


def test_link_repeat_after_revoke_is_refused(tmp_path):
    t = AppTokens(tmp_path / "app_tokens.json")
    qr = t.issue(UID, "P", qr=True)
    new, _rec, _msg = t.link(qr, "1.1.1.1")
    assert t.linked(qr, "1.1.1.1") == new
    t.revoke(UID, "P")
    assert t.linked(qr, "1.1.1.1") is None and t.linked(None) is None


@pytest.mark.asyncio
async def test_tailnet_token_is_refused_via_funnel(funnel, stores):
    net = stores.issue(UID, "Pixel")
    assert (await funnel.get("/api/v1/me", headers=hdr(net, public=False))).status == 200
    assert stores.check(net)["via"] == "net"
    assert (await funnel.get("/api/v1/me", headers=hdr(net))).status == 401
    assert (await funnel.get("/api/v1/me", headers=hdr(net, public=False))).status == 200
    # «Погода · Funnel» при включённом Tailscale: тот же https-адрес, но без заголовка Funnel
    web_token = stores.issue(UID, "Phone")
    inside = {**hdr(web_token, public=False), "X-Forwarded-Host": "vps.tail1.ts.net:8443"}
    assert (await funnel.get("/api/v1/me", headers=inside)).status == 200
    assert stores.check(web_token)["via"] == "web"
    assert (await funnel.get("/api/v1/me", headers=hdr(web_token))).status == 200


@pytest.mark.asyncio
async def test_funnel_actions_switch(funnel, stores, monkeypatch):
    token = stores.issue(UID, "Pixel", level="full")
    assert (await funnel.post("/api/v1/places", json=PLACE, headers=hdr(token))).status == 200
    monkeypatch.setenv("API_FUNNEL_ACTIONS", "0")
    r = await funnel.post("/api/v1/places", json=PLACE, headers=hdr(token))
    assert r.status == 403 and (await r.json())["error"] == "read only"
    assert (await (await funnel.get("/api/v1/me", headers=hdr(token))).json())["level"] == "read"
    assert api.funnel_actions({}) and not api.funnel_actions({"API_FUNNEL_ACTIONS": "false"})


@pytest.mark.asyncio
async def test_answer_does_not_wait_for_telegram(stores):
    gate = asyncio.Event()

    class SlowBot(SendBot):
        async def send_message(self, chat_id, text, **kw):
            await gate.wait()
            await super().send_message(chat_id, text, **kw)

    bot = SlowBot()
    c = TestClient(TestServer(api.build_app(stores, bot)))
    await c.start_server()
    try:
        headers = {"Authorization": f"Bearer {stores.issue(UID, 'Pixel', level='full')}"}
        r = await asyncio.wait_for(c.post("/api/v1/places", json=PLACE, headers=headers), 5)
        assert r.status == 200 and bot.sent == []
        gate.set()
        await settle()
        assert len(bot.sent) == 1
    finally:
        gate.set()
        await c.close()
