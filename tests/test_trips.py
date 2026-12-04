"""Поездки: разбор маршрута и дат, хранилище, прогноз по дням, сценарии /trip и напоминание накануне."""
from datetime import date, datetime, timedelta, timezone

import pytest
from aiogram import Bot
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import EditMessageText, SendMessage
from aiogram.types import CallbackQuery, Message, Update

import test_flows as tf
import core
import trips
from core import Input
from dates import LOCAL_TZ
from handlers import trips as trips_router
from i18n import use
from trips import Trips, format_trip, packing, parse_range, parse_trip
from weather import Place

TODAY = date(2026, 12, 4)
LVIV = Place("Львов, Львовская область, Украина", 49.84, 24.03)
KYIV = Place("Киев, Украина", 50.45, 30.52)


def tf_ru_only(text: str) -> bool:
    """Русские буквы, которых нет в украинском, — значит, что-то осталось без перевода."""
    return any(ch in text for ch in "ыэъё")


def kyiv(y, mo, d, h=12):
    return datetime(y, mo, d, h, 0, tzinfo=LOCAL_TZ)


# ---------- Разбор ----------

@pytest.mark.parametrize("text, expected", [
    ("20.12-25.12", ((2026, 12, 20), (2026, 12, 25))),
    ("20.12–25.12", ((2026, 12, 20), (2026, 12, 25))),
    ("20.12 — 25.12", ((2026, 12, 20), (2026, 12, 25))),
    ("20–25.12", ((2026, 12, 20), (2026, 12, 25))),
    ("с 20.12 по 25.12", ((2026, 12, 20), (2026, 12, 25))),
    ("з 20.12 до 25.12", ((2026, 12, 20), (2026, 12, 25))),
    ("from 20.12 to 22.12", ((2026, 12, 20), (2026, 12, 22))),
    ("20.12 25.12", ((2026, 12, 20), (2026, 12, 25))),
    ("20.12", ((2026, 12, 20), (2026, 12, 20))),
    ("завтра", ((2026, 12, 5), (2026, 12, 5))),
    ("сегодня", ((2026, 12, 4), (2026, 12, 4))),
    ("tomorrow", ((2026, 12, 5), (2026, 12, 5))),
    ("20.12 на 3 дня", ((2026, 12, 20), (2026, 12, 22))),
    ("20.12 на 3 дні", ((2026, 12, 20), (2026, 12, 22))),
    ("20.12 3 days", ((2026, 12, 20), (2026, 12, 22))),
    ("28.12-03.01", ((2026, 12, 28), (2027, 1, 3))),        # через Новый год
    ("05.01-10.01", ((2027, 1, 5), (2027, 1, 10))),          # в декабре январь — следующего года
    ("20.12.2026-21.12.2026", ((2026, 12, 20), (2026, 12, 21))),
])
def test_parse_range(text, expected):
    start, end = parse_range(text, TODAY)
    assert (start.timetuple()[:3], end.timetuple()[:3]) == expected


@pytest.mark.parametrize("text", ["", "Львов", "25.12-20.12.2026", "32.12", "сегодняшний", "20.12 на 0 дней"])
def test_parse_range_rejects(text):
    assert parse_range(text, TODAY) is None


def test_parse_trip_single_and_route():
    legs, err = parse_trip("Львов 20.12–25.12", TODAY)
    assert err is None and legs == [("Львов", date(2026, 12, 20), date(2026, 12, 25))]
    legs, err = parse_trip("Львов 22.12–25.12; Киев 20–22.12", TODAY)  # порядок — по датам
    assert err is None and [leg[0] for leg in legs] == ["Киев", "Львов"]
    legs, err = parse_trip("Киев 20.12 → Львов 21.12-23.12", TODAY)
    assert err is None and len(legs) == 2
    legs, err = parse_trip("20.12-25.12 Бахмач, Черниговская", TODAY)  # даты в начале, город с запятой
    assert err is None and legs[0][0] == "Бахмач, Черниговская"
    legs, err = parse_trip("51.18, 32.83 20.12-21.12", TODAY)
    assert err is None and legs[0][0] == "51.18, 32.83"
    legs, err = parse_trip("20.12-21.12", TODAY)  # без города — последнее место
    assert err is None and legs[0][0] == ""


@pytest.mark.parametrize("text, err", [
    ("Львов", trips.BAD_DATES),
    ("Киев; Львов 20.12", trips.NO_CITY),
    ("20.12; Львов 22.12", trips.NO_CITY),
    ("Львов 01.12-03.12", trips.PAST),
    ("Львов 01.12-03.02", trips.TOO_LONG),
    ("Львов 01.12.2028", trips.TOO_FAR),
    ("A 20.12; B 21.12; C 22.12; D 23.12; E 24.12; F 25.12", trips.TOO_MANY_LEGS),
])
def test_parse_trip_errors(text, err):
    assert parse_trip(text, TODAY) == ([], err)
    assert "{n}" not in trips.error_text(err)


# ---------- Хранилище ----------

def test_store_add_replace_limit_and_reload(tmp_path):
    store = Trips(tmp_path / "trips.json")
    leg = [(LVIV, date(2026, 12, 20), date(2026, 12, 25))]
    t1 = store.add(1, leg, kyiv(2026, 12, 4))
    assert t1["id"] == 1 and not t1["reminded"]
    assert store.add(1, leg, kyiv(2026, 12, 4))["id"] == 1 and len(store.list(1)) == 1  # та же — заменилась
    for k in range(2, trips.TRIP_LIMIT + 1):
        assert store.add(1, [(LVIV, date(2026, 12, k), date(2026, 12, k))], kyiv(2026, 12, 1))
    assert store.add(1, [(KYIV, date(2026, 12, 30), date(2026, 12, 31))], kyiv(2026, 12, 4)) is None
    again = Trips(tmp_path / "trips.json")
    assert len(again.list(1)) == trips.TRIP_LIMIT and again.list(1)[0]["legs"][0]["start"] == "2026-12-02"
    assert again.remove(1, 1) and again.remove(1, 1) is None


def test_reminded_on_add_when_already_evening_before(tmp_path):
    store = Trips(tmp_path / "t.json")
    leg = [(LVIV, date(2026, 12, 5), date(2026, 12, 6))]
    assert store.add(1, leg, kyiv(2026, 12, 4, 19))["reminded"]       # вечер накануне — прогноз уже показан
    assert not store.add(2, leg, kyiv(2026, 12, 4, 10))["reminded"]   # утро накануне — напомним вечером
    assert store.add(3, [(LVIV, date(2026, 12, 4), date(2026, 12, 6))], kyiv(2026, 12, 4, 8))["reminded"]


def test_due_window_and_cleanup(tmp_path):
    store = Trips(tmp_path / "t.json")
    store.add(1, [(LVIV, date(2026, 12, 20), date(2026, 12, 22))], kyiv(2026, 12, 4))
    assert store.due(kyiv(2026, 12, 19, 17)) == []
    assert [uid for uid, _t in store.due(kyiv(2026, 12, 19, 18))] == [1]
    assert store.due(kyiv(2026, 12, 19, 23)) == []   # тихие часы
    assert store.due(kyiv(2026, 12, 20, 18)) == []   # поездка уже идёт
    store.mark_reminded(1, 1)
    assert store.due(kyiv(2026, 12, 19, 19)) == []
    assert store.cleanup(date(2026, 12, 22)) == 0
    assert store.cleanup(date(2026, 12, 23)) == 1 and store.list(1) == []


# ---------- Прогноз по дням ----------

def daily(start: date, n: int, **over):
    times = [(start + timedelta(days=k)).isoformat() for k in range(n)]
    base = {"time": times, "weather_code": [63] * n, "temperature_2m_max": [3.0] * n,
            "temperature_2m_min": [-2.0] * n, "precipitation_sum": [4.2] * n,
            "precipitation_probability_max": [80] * n, "wind_speed_10m_max": [5.0] * n,
            "wind_gusts_10m_max": [18.0] * n, "uv_index_max": [1.0] * n}
    base.update(over)
    return {"daily": base}


def make_trip(legs):
    return {"id": 1, "reminded": False,
            "legs": [{"name": p.name, "lat": p.lat, "lon": p.lon, "start": s.isoformat(), "end": e.isoformat()}
                     for p, s, e in legs]}


def test_format_single_city():
    trip = make_trip([(LVIV, date(2026, 12, 5), date(2026, 12, 7))])
    text = format_trip(trip, {0: daily(TODAY, 16)}, TODAY)
    assert "Львов, 05.12–07.12" in text and "Завтра в путь!" in text
    assert text.count("Дождь") == 3 and "<b>Сб 05.12</b>" in text and "−2…+3°" in text
    assert "☔ 4.2 мм (80%)" in text and "порывы 18 м/с" in text
    assert "📍" not in text  # один город — без заголовков по городам
    assert "🎒 С собой:" in text and "зонт (осадки: 3 из 3 дн.)" in text and "одежда от ветра" in text


def test_format_route_far_days_and_failures():
    trip = make_trip([(KYIV, date(2026, 12, 18), date(2026, 12, 20)), (LVIV, date(2026, 12, 20), date(2026, 12, 24))])
    today = date(2026, 12, 6)  # прогноз до 21.12
    text = format_trip(trip, {0: daily(today, 16), 1: None}, today)
    assert "Киев → Львов, 18.12–24.12" in text and "До начала: 12 дн." in text
    assert "📍 <b>Киев</b> · 18.12–20.12" in text and "📍 <b>Львов</b> · 20.12–24.12" in text
    assert "Прогноз сейчас не получить" in text
    trip2 = make_trip([(LVIV, date(2026, 12, 20), date(2026, 12, 24))])
    text2 = format_trip(trip2, {0: daily(today, 16)}, today)
    assert "<b>Пн 21.12</b>" in text2 and "⏳ 22.12–24.12: прогноз появится 07.12" in text2
    text3 = format_trip(trip2, {}, date(2026, 12, 1))  # совсем далеко — ни одного запроса
    assert "⏳ 20.12–24.12: прогноз появится 05.12" in text3 and "🎒" not in text3


def test_format_ongoing_trip_skips_past_days():
    trip = make_trip([(LVIV, date(2026, 12, 2), date(2026, 12, 6))])
    text = format_trip(trip, {0: daily(TODAY, 16)}, TODAY)
    assert "День 3 из 5" in text and "02.12</b>" not in text and "<b>Пт 04.12</b>" in text


def test_fetch_window():
    trip = make_trip([(KYIV, date(2026, 12, 1), date(2026, 12, 3)), (LVIV, date(2026, 12, 3), date(2027, 1, 1))])
    assert trips.fetch_window(trip, TODAY) == [None, (1, TODAY, date(2026, 12, 19))]


def test_packing_rules():
    warm = [{"tmin": 18, "tmax": 30, "rain": 0, "prob": 0, "code": 0, "gust": 5, "uv": 8}]
    text = packing(warm)
    assert "одежда и на жару" not in text and "крем от солнца" in text and "зонт" not in text
    snow = [{"tmin": -8, "tmax": -3, "rain": 5, "prob": 90, "code": 73, "gust": 5, "uv": 1}]
    assert "непромокаемая обувь" in packing(snow) and "зонт" not in packing(snow)
    assert packing([]) is None


@pytest.mark.parametrize("lang", ["uk", "en"])
def test_format_translated(lang):
    trip = make_trip([(KYIV, date(2026, 12, 5), date(2026, 12, 6)), (LVIV, date(2026, 12, 6), date(2026, 12, 30))])
    with use(lang):
        text = format_trip(trip, {0: daily(TODAY, 16), 1: daily(TODAY, 16)}, TODAY)
    assert not tf_ru_only(text)
    if lang == "en":
        assert "Trip:" in text and "Pack:" in text and "the forecast will be available" in text


# ---------- Сценарии через диспетчер ----------

class TripClient(tf.FakeClient):
    def __init__(self):
        self.fetched = []

    async def find_cities(self, query):
        if query.startswith("Львов"):
            return [LVIV], True
        if query.startswith("Киев"):
            return [KYIV, Place("Киев, Техас, США", 31.0, -97.0)], False  # придётся выбрать
        return await super().find_cities(query)

    async def fetch_days(self, place, days=16):
        self.fetched.append(place.name)
        return daily(date.today(), 16)


@pytest.fixture
def tg(monkeypatch, tmp_path):
    for name, cls in (("saved", core.Favorites), ("last_places", core.LastPlaces), ("prefs", core.Prefs)):
        store = cls(tmp_path / f"{name}.json")
        monkeypatch.setattr(core, name, store)
        for mod in (tf.dates_router, tf.subs_router, tf.weather_router, tf.entry.places, tf.entry.settings):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, store)
    monkeypatch.setattr(core, "trips", Trips(tmp_path / "trips.json"))
    client = TripClient()
    monkeypatch.setattr(core, "client", client, raising=False)
    session = tf.FakeSession()
    bot = Bot("42:TEST", session=session)
    tf.DP.fsm.storage = MemoryStorage()
    n = iter(range(1, 10_000))

    async def send(text):
        msg = Message(message_id=next(n), date=datetime.now(timezone.utc), chat=tf.CHAT, from_user=tf.USER, text=text)
        await tf.DP.feed_update(bot, Update(update_id=next(n), message=msg))

    async def press(data):
        msg = Message(message_id=next(n), date=datetime.now(timezone.utc), chat=tf.CHAT, text="кнопки")
        cb = CallbackQuery(id=str(next(n)), from_user=tf.USER, chat_instance="ci", data=data, message=msg)
        await tf.DP.feed_update(bot, Update(update_id=next(n), callback_query=cb))

    async def state():
        return await tf.DP.fsm.get_context(bot, chat_id=tf.UID, user_id=tf.UID).get_state()

    class Ctx:
        pass

    t = Ctx()
    t.send, t.press, t.state, t.session, t.client, t.bot = send, press, state, session, client, bot
    return t


def future(days: int) -> str:
    return f"{date.today() + timedelta(days=days):%d.%m.%Y}"


@pytest.mark.asyncio
async def test_trip_command_with_city(tg):
    await tg.send(f"/trip Львов {future(3)}-{future(5)}")
    [trip] = core.trips.list(tf.UID)
    assert trip["legs"][0]["name"] == LVIV.name and tg.client.fetched == [LVIV.name]
    text = tg.session.texts()[-1]
    assert "✅ Поездка сохранена." in text and "Накануне в 18:00" in text and text.count("<b>") >= 4


@pytest.mark.asyncio
async def test_trip_input_route_with_choice(tg):
    await tg.send("/trip")  # поездок нет — сразу вопрос
    assert await tg.state() == Input.trip.state
    await tg.send("Львов")  # без дат — объясняем и ждём дальше
    assert "Не понял даты" in tg.session.texts()[-1] and await tg.state() == Input.trip.state
    await tg.send(f"Киев {future(2)}-{future(3)}; Львов {future(3)}-{future(6)}")
    assert "Нашёл несколько мест" in tg.session.texts()[-1] and not core.trips.list(tf.UID)
    choice_id = core.choices[tf.UID][0]
    await tg.press(f"pk:{choice_id}:0")
    [trip] = core.trips.list(tf.UID)
    assert [leg["name"] for leg in trip["legs"]] == [KYIV.name, LVIV.name]
    assert await tg.state() is None and "Киев → Львов" in tg.session.texts()[-1]


@pytest.mark.asyncio
async def test_trip_button_under_forecast_asks_only_dates(tg):
    core.saved.add(tf.UID, Place("Дача", 51.18, 32.83))
    await tg.press("tr:n:51.180:32.830")
    assert await tg.state() == Input.trip.state and "Напишите даты поездки в «Дача»" in tg.session.texts()[-1]
    await tg.send("завтра")
    [trip] = core.trips.list(tf.UID)
    assert (trip["legs"][0]["name"], trip["legs"][0]["lat"], trip["legs"][0]["lon"]) == ("Дача", 51.18, 32.83)


@pytest.mark.asyncio
async def test_trip_without_city_uses_last_place(tg):
    await tg.send("/trip завтра")
    assert "Напишите название города" in tg.session.texts()[-1] and not core.trips.list(tf.UID)
    core.last_places.set(tf.UID, LVIV)
    await tg.send("/trip завтра")
    assert core.trips.list(tf.UID)[0]["legs"][0]["name"] == LVIV.name


@pytest.mark.asyncio
async def test_list_show_and_delete_buttons(tg):
    await tg.send(f"/trip Львов {future(3)}")
    await tg.send("/trip")
    assert "Ваши поездки" in tg.session.texts()[-1] and await tg.state() is None
    await tg.press("tr:s:1")
    assert "Львов" in tg.session.texts()[-1]
    await tg.press("tr:d:1")
    edited = [m for m in tg.session.calls if isinstance(m, EditMessageText)]
    assert edited[-1].text.startswith("🗑 Поездка удалена: Львов") and edited[-1].reply_markup is None
    assert core.trips.list(tf.UID) == [] and await tg.state() is None  # новую поездку не навязываем
    await tg.press("tr:s:1")
    await tg.press("tr:s:oops")


@pytest.mark.asyncio
async def test_reminder_sends_once_in_users_language(tg):
    core.trips.add(tf.UID, [(LVIV, date(2026, 12, 20), date(2026, 12, 21))], kyiv(2026, 12, 4))
    core.prefs.set(tf.UID, "lang", "en")
    assert await trips_router.remind_due(tg.bot, kyiv(2026, 12, 19, 18)) == 1
    sent = [m for m in tg.session.calls if isinstance(m, SendMessage)]
    assert sent[-1].chat_id == tf.UID and "Your trip starts tomorrow!" in sent[-1].text
    assert "Львов" in sent[-1].text  # название места — как сохранено
    assert await trips_router.remind_due(tg.bot, kyiv(2026, 12, 19, 19)) == 0  # второй раз не шлём


@pytest.mark.asyncio
async def test_reminder_failure_retried(tg, monkeypatch):
    core.trips.add(tf.UID, [(LVIV, date(2026, 12, 20), date(2026, 12, 21))], kyiv(2026, 12, 4))

    async def boom(*a, **kw):
        raise RuntimeError("network")

    monkeypatch.setattr(tg.bot, "send_message", boom)
    assert await trips_router.remind_due(tg.bot, kyiv(2026, 12, 19, 18)) == 0
    assert not core.trips.list(tf.UID)[0]["reminded"]  # не отметили — повторим на следующем круге


@pytest.mark.asyncio
async def test_saved_trip_has_delete_button_and_list_after_delete(tg):
    await tg.send(f"/trip Львов {future(3)}")
    await tg.send(f"/trip Львов {future(5)}")
    sent = [m for m in tg.session.calls if isinstance(m, SendMessage) and "Поездка сохранена" in (m.text or "")]
    for m in sent:
        datas = [b.callback_data for row in m.reply_markup.inline_keyboard for b in row]
        assert any(d.startswith("tr:d:") for d in datas)
    await tg.press("tr:d:1")
    assert "Ваши поездки" in tg.session.texts()[-1]  # осталась вторая — показываем список


@pytest.mark.asyncio
async def test_menu_button_my_trips(tg):
    from core import BTN_TRIPS, keyboard
    texts = [b.text for row in keyboard().keyboard for b in row]
    assert "🧳 Мои поездки" in texts and "⭐ Мои места" in texts
    await tg.send(f"/trip Львов {future(3)}")
    await tg.send("🧳 Мои поездки")
    assert "Ваши поездки" in tg.session.texts()[-1]
    with use("uk"):
        assert "🧳 Мої поїздки" in [b.text for row in keyboard().keyboard for b in row]
    await tg.send("🧳 My trips")  # нажатие узнаётся на любом языке
    assert "Ваши поездки" in tg.session.texts()[-1]
    await tg.send("/trip")
    await tg.send(BTN_TRIPS)  # кнопка меню во время ввода — не маршрут, а список
    assert "Не понял даты" not in tg.session.texts()[-1]
