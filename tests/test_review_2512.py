"""Исправления после проверки кода 25.12.2026."""
import asyncio
import os
import tempfile
from datetime import date, datetime, timedelta, timezone

import aiohttp
import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
from aiogram.exceptions import TelegramBadRequest, TelegramServerError  # noqa: E402
from aiogram.methods import AnswerCallbackQuery, SendMessage  # noqa: E402

import alerts  # noqa: E402
import apptokens  # noqa: E402
import ask  # noqa: E402
import bot as entry  # noqa: E402
import core  # noqa: E402
import dates  # noqa: E402
import health  # noqa: E402
import push  # noqa: E402
import trips  # noqa: E402
import weather  # noqa: E402
from air import format_waqi  # noqa: E402
from handlers import app as app_router, extras, settings as settings_router, subs as subs_router  # noqa: E402
from handlers import trips as trips_router, weather as weather_router  # noqa: E402
from places import Favorites, name_to_save  # noqa: E402
from subs import Subscriptions, run_due  # noqa: E402
from weather import Place, WeatherClient  # noqa: E402

NOW = datetime(2026, 12, 25, 14, 20)
TODAY = NOW.date()
P = Place("Бахмач", 51.18, 32.83)


def hours(q, now=NOW):
    got, label = ask.resolve(q, now)
    return got[0], got[-1], label


# ---------- Вопросы ----------

@pytest.mark.parametrize("text, hour", [
    ("будет ли дождь через 2 часа?", 16), ("дождь через час?", 15), ("чи буде дощ через 2 години?", 16),
    ("чи буде дощ за 2 години?", 16), ("will it rain in 2 hours?", 16), ("дождь через два часа?", 16),
    ("будет ли дождь через 50 минут?", 15), ("снег через полчаса?", 14)])
def test_question_hours_from_now(text, hour):
    first, last, label = hours(ask.parse(text))
    assert first == last == datetime(2026, 12, 25, hour) and label == f"сегодня в {hour}:00"


@pytest.mark.parametrize("text", ["будет ли дождь в ближайшие 3 часа?", "rain in the next 3 hours?",
                                  "чи буде дощ у найближчі 3 години?", "будет ли дождь в течение 3 часов?"])
def test_question_next_hours(text):
    q = ask.parse(text)
    first, last, label = hours(q)
    assert (first.hour, last.hour, label, q.place) == (14, 16, "в ближайшие 3 ч", "")


@pytest.mark.parametrize("text, day", [("какая температура через 3 дня?", 3), ("чи буде сніг за 3 дні?", 3),
                                       ("какая погода через неделю?", 7), ("был ли дождь вчера?", -1),
                                       ("was it windy yesterday?", -1)])
def test_question_other_day(text, day):
    assert hours(ask.parse(text))[0].date() == TODAY + timedelta(days=day)


def test_question_after_hour_lunch_and_night():
    first, last, _label = hours(ask.parse("будет ли дождь после 18:00?"))
    assert (first.hour, last.hour) == (18, 23)
    assert ask.parse("будет ли дождь после обеда?").period == ask.DAY
    assert ask.parse("будет ли дождь до обеда?").period == ask.MORNING
    first, last, _label = hours(ask.parse("будет ли дождь ночью?"), datetime(2026, 12, 25, 1, 5))
    assert (first, last) == (datetime(2026, 12, 25, 1), datetime(2026, 12, 25, 5))  # эта ночь, не следующая


def test_question_days_and_weekend():
    assert ask.parse("будет ли дождь в ближайшие 3 дня?").week
    assert ask.parse("будет ли снег на выходных в Киеве?").weekend
    assert ask.parse("будет ли снег на выходных в Киеве?").place == "Киеве"


@pytest.mark.parametrize("text, place, field, value", [
    ("погода на 3 дня", "", "week", True), ("Киев на 5 дней", "Киев", "week", True),
    ("погода на выходные", "", "weekend", True), ("погода Киев на выходные", "Киев", "weekend", True),
    ("Львов через 3 дня", "Львов", "day", TODAY + timedelta(days=3)),
    ("Бахмач, Черниговская завтра", "Бахмач, Черниговская", "day", TODAY + timedelta(days=1)),
    ("Киев, завтра", "Киев", "day", TODAY + timedelta(days=1)),
    ("Киев 05.01", "Киев", "day", date(2027, 1, 5)), ("Киев 20.11", "Киев", "day", date(2026, 11, 20))])
def test_request_spans(text, place, field, value):
    r = ask.parse_request(text, TODAY)
    assert r.place == place and getattr(r, field) == value


@pytest.mark.parametrize("text", ["Киев", "Ростов на Дону", "Кривой Рог"])
def test_plain_city_is_still_a_city(text):
    assert ask.parse(text) is None and ask.parse_request(text, TODAY) is None


def empty_hours():
    ts = [f"{date(2026, 12, 25) + timedelta(days=d)}T{h:02d}:00" for d in range(2) for h in range(24)]
    keys = ("temperature_2m", "precipitation", "weather_code", "precipitation_probability", "wind_speed_10m")
    return {"current": {"time": "2026-12-25T14:15"}, "hourly": {"time": ts, **{k: [None] * 48 for k in keys}}}


@pytest.mark.parametrize("text", ["будет ли дождь завтра?", "какая температура завтра?", "какая погода завтра?"])
def test_no_data_is_not_an_answer(text):
    assert ask.answer(ask.parse(text), "Киев", empty_hours()) is None


class Msg:
    from_user = type("U", (), {"id": 1})


@pytest.mark.parametrize("text, called", [("был ли дождь вчера?", "day"), ("будет ли дождь на выходных?", "weekend"),
                                          ("будет ли дождь в ближайшие 3 дня?", "week")])
def test_question_routes(text, called, monkeypatch):
    got = []

    def rec(name):
        async def f(*a, **kw):
            got.append((name, a))
        return f

    monkeypatch.setattr(core.last_places, "_data", {"1": {"name": P.name, "lat": P.lat, "lon": P.lon}})
    monkeypatch.setattr(weather_router.dates_handlers, "send_day", rec("day"))
    monkeypatch.setattr(weather_router, "send_weekend", rec("weekend"))
    monkeypatch.setattr(weather_router, "reply_for_place", rec("week"))
    asyncio.run(weather_router.answer_question(Msg(), ask.parse(text)))
    assert [name for name, _a in got] == [called]
    if called == "day":
        assert got[0][1][2] == dates.today() - timedelta(days=1)


# ---------- Даты без года ----------

def test_date_without_year_near_new_year():
    assert dates.parse_date("05.01", TODAY) == date(2027, 1, 5)
    assert dates.parse_date("05.01.2026", TODAY) == date(2026, 1, 5)
    assert dates.parse_date("20.11", TODAY) == date(2026, 11, 20)
    assert dates.parse_date("31.12", date(2027, 1, 2)) == date(2026, 12, 31)
    assert dates.parse_date("31.02", TODAY) is None
    assert trips.parse_range("28.12–03.01", TODAY) == (date(2026, 12, 28), date(2027, 1, 3))


# ---------- Места ----------

def test_two_geolocations_are_two_places(tmp_path):
    f = Favorites(tmp_path / "saved_places.json")
    for lat, lon in ((50.0, 30.0), (49.0, 24.0)):
        assert f.add(1, name_to_save(Place("Ваше местоположение", lat, lon))) == "added"
    assert len(f.list(1)) == 2 and name_to_save(P) is P


def test_language_change_translates_trips(tmp_path, monkeypatch):
    store = trips.Trips(tmp_path / "trips.json")
    store.add(1, [(Place("Львов, Украина", 49.84, 24.03), date(2026, 12, 28), date(2026, 12, 29))], NOW)
    monkeypatch.setattr(core, "trips", store)

    class Client:
        async def localized_name(self, place):
            return "Львів, Україна"

    monkeypatch.setattr(core, "client", Client(), raising=False)
    assert asyncio.run(settings_router.relocalize_places(1, pause=0)) == 1
    assert trips.Trips(tmp_path / "trips.json").list(1)[0]["legs"][0]["name"] == "Львів, Україна"


# ---------- Рассылки, итоги, поездки: временные сбои ----------

@pytest.mark.parametrize("exc", [aiohttp.ClientConnectionError("нет связи"), asyncio.TimeoutError(),
                                 TelegramServerError(SendMessage(chat_id=1, text="x"), "Bad Gateway")])
def test_daily_subscription_survives_short_outage(tmp_path, exc):
    s = Subscriptions(tmp_path / "s.json")
    start = datetime(2026, 12, 25, 6, 0, tzinfo=timezone.utc)
    s.add(77, P, {"times": ["07:00"]}, "UTC", start)
    fails, sent = [exc], []

    async def send(uid, sub):
        if fails:
            raise fails.pop()
        sent.append(uid)

    t = start + timedelta(hours=1)
    asyncio.run(run_due(s, t, send, retry_exc=subs_router.RETRY_EXC, pause=0))
    asyncio.run(run_due(s, t + timedelta(minutes=5), send, retry_exc=subs_router.RETRY_EXC, pause=0))
    assert sent == [77]
    assert s.list(77)[0]["next"] == (t + timedelta(days=1)).isoformat() and "planned" not in s.list(77)[0]


def test_hourly_push_not_lost_while_telegram_is_down(monkeypatch):
    got, clock = [], [0.0]
    monkeypatch.setattr(push, "_early", {})
    monkeypatch.setattr(push, "feed", lambda *a, **kw: got.append(a[2]))
    monkeypatch.setattr(push.time, "monotonic", lambda: clock[0])
    for minute in (0, 5, 10, 60, 65):  # в 0 и 60 — новая рассылка, остальное — повторы
        clock[0] = 1000 + minute * 60
        push.feed_first(1, "sub", f"t{minute}", "sub:1")
    assert got == ["t0", "t60"]


def test_weekly_review_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "saved", Favorites(tmp_path / "saved_places.json"))
    monkeypatch.setattr(core, "forecast_log", extras.core.forecast_log.__class__(tmp_path / "forecast_log.json"))
    monkeypatch.setattr(extras, "_review_left", {})
    core.saved.add(1, P)
    core.saved.add(1, Place("Киев", 50.45, 30.52))
    fails, sent = ["Киев"], []

    async def text(place):
        if place.name in fails:
            raise aiohttp.ClientConnectionError("нет связи")
        return place.name

    async def send(bot, uid, t, *a, **kw):
        sent.append(t)

    async def no_sleep(_s):
        pass

    monkeypatch.setattr(extras, "review_text", text)
    monkeypatch.setattr(extras.push, "send", send)
    monkeypatch.setattr(extras.asyncio, "sleep", no_sleep)
    sunday = datetime(2026, 12, 27, 18, 5, tzinfo=timezone.utc)
    assert asyncio.run(extras.send_reviews(None, sunday)) == 1
    fails.clear()
    assert asyncio.run(extras.send_reviews(None, sunday + timedelta(minutes=30))) == 1
    assert asyncio.run(extras.send_reviews(None, sunday + timedelta(hours=1))) == 0
    assert sent == ["Бахмач", "Киев"]


def test_trip_reminder_waits_for_forecast(tmp_path, monkeypatch):
    store = trips.Trips(tmp_path / "trips.json")
    monkeypatch.setattr(core, "trips", store)
    monkeypatch.setattr(trips_router, "_failures", {})
    store.add(1, [(P, date(2026, 12, 26), date(2026, 12, 27))], datetime(2026, 12, 4))
    sent = []

    class Client:
        async def fetch_days(self, place, days=16):
            raise aiohttp.ClientConnectionError("нет связи")

    async def send(bot, uid, text, *a, **kw):
        sent.append(text)

    monkeypatch.setattr(core, "client", Client(), raising=False)
    monkeypatch.setattr(trips_router.push, "send", send)
    now = datetime(2026, 12, 25, 18, tzinfo=trips_router.LOCAL_TZ)
    got = [asyncio.run(trips_router.remind_due(None, now)) for _i in range(trips_router.REMIND_TRIES + 1)]
    assert got == [0, 0, 1, 0]  # в последний раз — хотя бы напоминание без прогноза
    assert len(sent) == 1


# ---------- Прогноз ----------

def test_model_gaps_filled_from_auto(monkeypatch):
    asked = []

    async def get(self, url, params, **kw):
        asked.append(params.get("models"))
        icon = "models" in params
        return {"daily": {"time": ["2026-12-31", "2027-01-05"], "temperature_2m_max": [1, None if icon else 7]},
                "hourly": {"time": ["2027-01-05T00:00"], "temperature_2m": [None if icon else 3]}}

    monkeypatch.setattr(WeatherClient, "_get", get)
    client = WeatherClient(None)
    client.model_hook = lambda: "icon_seamless"
    data = asyncio.run(client.fetch_days(P))
    assert data["daily"]["temperature_2m_max"] == [1, 7] and data["hourly"]["temperature_2m"] == [3]
    assert asked == ["icon_seamless", None]


def now_data(code, prob, precipitation=0):
    ts = [f"2026-12-25T{h:02d}:00" for h in range(24)]
    return {"current": {"time": "2026-12-25T14:15", "temperature_2m": -3, "precipitation": precipitation,
                        "weather_code": 3 if not precipitation else code}, "daily": {},
            "hourly": {"time": ts, "temperature_2m": [-3] * 24, "precipitation": [0] * 24, "visibility": [300] * 24,
                       "precipitation_probability": [prob] * 24, "weather_code": [code] * 24}}


def test_probable_rain_is_not_raining_now():
    assert weather.rain_outlook(now_data(61, 70)) == "☔️ Дождь возможен уже в этот час (вероятность 70%)"
    assert weather.rain_outlook(now_data(75, 70)).startswith("☔️ Снег возможен")
    assert "идёт" in weather.rain_outlook(now_data(61, 70, precipitation=0.5))


def test_snowstorm_is_not_fog():
    assert not [e for e in alerts.detect(now_data(75, 90)) if e[0] == "fog"]
    assert [e for e in alerts.detect(now_data(3, 0)) if e[0] == "fog"]
    assert "туман" not in weather.visibility_text(300, 75) and "туман" in weather.visibility_text(300, 45)


# ---------- Telegram ----------

def test_caption_limit_counts_emoji_twice():
    assert core.fits_caption("<b>" + "я" * 1000 + "</b>")
    assert not core.fits_caption("🌡" * 600)


def test_external_text_is_escaped():
    assert "&lt;ssl" in health.format_check(health.Check("Open-Meteo", False, 3, "host ssl:<ssl.SSLContext>"))
    assert "&lt;b&gt;" in format_waqi("Киев", {"aqi": 10, "city": {"name": "<b>", "geo": [50, 30]}}, 50, 30)


def test_old_button_press_still_works():
    method = AnswerCallbackQuery(callback_query_id="1")

    async def fail(bot, m):
        raise TelegramBadRequest(m, "Bad Request: query is too old and response timeout expired or query ID is invalid")

    assert asyncio.run(core.skip_old_query(fail, None, method)) is True
    with pytest.raises(TelegramBadRequest):
        asyncio.run(core.skip_old_query(fail, None, SendMessage(chat_id=1, text="x")))


def test_crashed_background_task_is_logged(caplog):
    async def boom():
        raise OSError("порт занят")

    async def run():
        task = asyncio.create_task(boom(), name="serve")
        task.add_done_callback(entry.log_crash)
        await asyncio.wait([task])
        await asyncio.sleep(0)

    asyncio.run(run())
    assert "фоновая задача остановилась: serve" in caplog.text


# ---------- /app ----------

def test_failed_qr_removes_only_its_own_device(tmp_path, monkeypatch):
    tokens = apptokens.AppTokens(tmp_path / "app_tokens.json")
    monkeypatch.setattr(core, "app_tokens", tokens)
    for i, name in enumerate(("Мой", "Мамин")):
        tokens.issue(1, name, now=datetime(2026, 12, i + 1, tzinfo=timezone.utc))

    class M(Msg):
        async def answer(self, *a, **kw):
            pass

        async def answer_photo(self, *a, **kw):
            raise RuntimeError("Telegram")

    asyncio.run(app_router.add_device(M(), "2"))  # имя «2» — ещё и номер телефона «Мамин» в списке
    assert [r["name"] for r in tokens.list(1)] == ["Мой", "Мамин"]
    assert tokens.revoke(1, "²") is None
