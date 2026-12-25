"""Исправления после проверки кода 14.12.2026: вопросы «до 2 ночи» и с датами, «Киев завтра»,
своё название места, переименование в поездках, напоминание о поездке, графики из нескольких потоков."""
import threading
from datetime import date, datetime, timedelta

import pytest

import ask
import charts
import core
import test_flows as tf
import trips
from handlers import places as places_router, trips as trips_router, weather as weather_router
from i18n import use
from places import Favorites
from test_ask import data as hourly_data
from test_flows import tg, recorded  # noqa: F401 — фикстуры
from weather import Place

EVENING = datetime(2026, 12, 4, 21, 30)
TODAY = date(2026, 12, 4)


# ---------- «до 2 ночи» вечером ----------

@pytest.mark.parametrize("text, first, last", [
    ("будет дождь до 2 ночи?", datetime(2026, 12, 4, 21), datetime(2026, 12, 5, 1)),
    ("будет ли дождь до 9 утра?", datetime(2026, 12, 4, 21), datetime(2026, 12, 5, 8)),
    ("будет ли дождь до 23?", datetime(2026, 12, 4, 21), datetime(2026, 12, 4, 22)),
])
def test_until_hour_passed_means_till_tomorrow(text, first, last):
    hours, _label = ask.resolve(ask.parse(text), EVENING)
    assert (hours[0], hours[-1]) == (first, last)
    assert ask.max_day(ask.parse(text), EVENING) >= 1  # раньше — IndexError


def test_until_answer_in_the_evening():
    d = hourly_data(rain_at=(24 + 1,))  # дождь завтра в 01:00
    d["current"]["time"] = "2026-12-04T21:30"
    text = ask.answer(ask.parse("будет дождь до 2 ночи?"), "Бахмач", d)
    assert text and "да" in text and "01:00" in text


# ---------- Даты в вопросах ----------

@pytest.mark.parametrize("text, dmy", [
    ("погода в Одессе на 20.12?", (20, 12, None)),
    ("будет ли дождь 15.12?", (15, 12, None)),
    ("будет ли снег 31 декабря?", (31, 12, None)),
    ("чи буде сніг 25 грудня?", (25, 12, None)),
    ("will it snow on December 25?", (25, 12, None)),
    ("will it snow on 25th december?", (25, 12, None)),
    ("дождь 10.01.2027?", (10, 1, 2027)),
    ("будет ли дождь 1 мая?", (1, 5, None)),
])
def test_dates_in_questions(text, dmy):
    q = ask.parse(text)
    assert q and q.date == dmy and q.hours is None


@pytest.mark.parametrize("text, hours", [
    ("будет ли дождь в 20.12?", (20, 21)),   # после «в» — время
    ("будет ли дождь в 18.30?", (18, 19)),
    ("дождь в 9.05?", (9, 10)),
])
def test_time_with_dot_stays_time(text, hours):
    q = ask.parse(text)
    assert q.date is None and q.hours == hours


def test_date_question_resolves_whole_day_and_label():
    q = ask.parse("будет ли дождь 6.12 вечером?")
    hours, label = ask.resolve(q, datetime(2026, 12, 4, 15))
    assert hours[0] == datetime(2026, 12, 6, 18) and "вечером" in label and ask.max_day(q, EVENING) == 3
    d = hourly_data(rain_at=(48 + 19,))
    assert "да" in ask.answer(q, "Бахмач", d)


def test_date_rolls_over_to_next_year_and_past_date():
    assert ask.to_date((5, 1, None), date(2026, 12, 14)) == date(2027, 1, 5)
    assert ask.to_date((13, 12, None), date(2026, 12, 14)) == date(2026, 12, 13)  # вчера — не через год
    assert ask.to_date((31, 2, None), date(2026, 12, 14)) is None
    q = ask.parse("какая температура 3.12?")  # прошедший день: в прогнозе его нет
    assert ask.max_day(q, datetime(2026, 12, 4, 15)) <= 0 and ask.answer(q, "Б", hourly_data()) is None


def test_coordinates_are_not_dates():
    assert ask.find_date("51.18, 32.83") is None
    assert ask.parse_request("30.12, 30.5", TODAY) is None


# ---------- Названия мест, похожие на тему вопроса ----------

@pytest.mark.parametrize("text", ["Снежное завтра", "Морозовск?", "Тепловка завтра?", "Снежное"])
def test_place_names_are_not_questions(text):
    assert ask.parse(text) is None


@pytest.mark.parametrize("text, topic", [("Холодное утро?", "temp"), ("Дождь завтра?", "rain"),
                                         ("Снег будет?", "snow"), ("Морозно завтра?", "temp")])
def test_topic_words_with_capital_still_questions(text, topic):
    q = ask.parse(text)
    assert q and q.topic == topic


# ---------- «Киев завтра», «погода Киев» ----------

@pytest.mark.parametrize("text, place, day, week, locative", [
    ("Киев завтра", "Киев", TODAY + timedelta(days=1), False, False),
    ("погода Киев", "Киев", None, False, False),
    ("погода завтра", "", TODAY + timedelta(days=1), False, False),
    ("погода в Киеве", "Киеве", None, False, True),
    ("погода на неделю", "", None, True, False),
    ("Львов на неделю", "Львов", None, True, False),
    ("погода в Ростове на Дону завтра", "Ростове на Дону", TODAY + timedelta(days=1), False, True),
    ("погода на 20.12 в Одессе", "Одессе", date(2026, 12, 20), False, True),
    ("20.12 Одесса", "Одесса", date(2026, 12, 20), False, False),
    ("Снежное завтра", "Снежное", TODAY + timedelta(days=1), False, False),
    ("Бахмач в субботу", "Бахмач", date(2026, 12, 5), False, False),
    ("погода Киев сегодня", "Киев", None, False, False),
    ("weather London tomorrow", "London", TODAY + timedelta(days=1), False, False),
    ("погода", "", None, False, False),
])
def test_parse_request(text, place, day, week, locative):
    assert ask.parse_request(text, TODAY) == ask.Request(place, day, week, locative)


@pytest.mark.parametrize("text", ["Киев", "Нью Йорк", "51.18, 32.83", "Середина-Буда", "Ростов на Дону", ""])
def test_plain_city_is_not_request(text):
    assert ask.parse_request(text, TODAY) is None


@pytest.mark.asyncio
async def test_city_tomorrow_shows_day(tg, recorded):
    await tg.send("Бахмач завтра")
    kind, place, day = recorded[-1]
    assert kind == "day" and place.lat == 51.18 and day == tf.local_today() + timedelta(days=1)


@pytest.mark.asyncio
async def test_weather_word_and_week_use_last_place(tg, recorded, monkeypatch):
    got = []

    async def fake_reply(m, place, days, user_id):
        got.append((place.name, days))

    monkeypatch.setattr(weather_router, "reply_for_place", fake_reply)
    await tg.send("погода на неделю")
    assert "Напишите название города" in tg.session.texts()[-1] and not got
    core.last_places.set(tf.UID, tf.BAKHMACH)
    await tg.send("погода на неделю")
    await tg.send("погода Бахмач")
    assert got == [(tf.BAKHMACH.name, 7), (tf.BAKHMACH.name, 1)]


# ---------- Своё название места ----------

def test_custom_name_survives_adding_same_point(tmp_path):
    fav = Favorites(tmp_path / "saved_places.json")
    fav.add(1, Place("Точка 51.18, 32.83", 51.18, 32.83))
    fav.rename(1, 51.18, 32.83, "Дача")
    assert fav.add(1, Place("Точка 51.18, 32.83", 51.18, 32.83)) == "exists"
    assert fav.list(1)[0].name == "Дача" and fav.is_custom(1, 51.18, 32.83)
    assert fav.add(1, Place("Бахмач", 51.18, 32.83)) == "exists"


@pytest.mark.asyncio
async def test_geolocation_of_renamed_place_says_its_name(tg, monkeypatch):
    core.saved.add(tf.UID, Place("Точка 51.18, 32.83", 51.18, 32.83))
    core.saved.rename(tf.UID, 51.18, 32.83, "Дача")
    await tg.press("pl:add")
    await tg.send(location=(51.18, 32.83))
    assert "Уже есть в ваших местах: Дача" in tg.session.texts()[-1]
    assert core.saved.list(tf.UID)[0].name == "Дача"


def test_rename_reaches_trips(tmp_path, monkeypatch):
    store = trips.Trips(tmp_path / "trips.json")
    monkeypatch.setattr(core, "trips", store)
    for name, cls in (("subs", core.Subscriptions), ("alerts", core.Alerts), ("last_places", core.LastPlaces)):
        monkeypatch.setattr(core, name, cls(tmp_path / f"{name}.json"))
    store.add(1, [(Place("Бахмач", 51.18, 32.83), date(2026, 12, 20), date(2026, 12, 21)),
                  (Place("Киев", 50.45, 30.52), date(2026, 12, 21), date(2026, 12, 22))], datetime(2026, 12, 4))
    places_router.rename_everywhere(1, 51.18, 32.83, "Дача")
    legs = trips.Trips(tmp_path / "trips.json").list(1)[0]["legs"]  # и сохранилось в базе
    assert [leg["name"] for leg in legs] == ["Дача", "Киев"]


# ---------- Напоминание о поездке ----------

@pytest.mark.asyncio
async def test_trip_reminder_gives_up_after_few_tries(tmp_path, monkeypatch):
    store = trips.Trips(tmp_path / "trips.json")
    monkeypatch.setattr(core, "trips", store)
    monkeypatch.setattr(trips_router, "_failures", {})
    store.add(1, [(Place("Львов", 49.84, 24.03), date(2026, 12, 20), date(2026, 12, 21))], datetime(2026, 12, 4))

    async def text(trip, today, strict=False):
        return "прогноз"

    class Bot:
        calls = 0

        async def send_message(self, *a, **kw):
            Bot.calls += 1
            raise RuntimeError("Bad Request: chat not found")

    monkeypatch.setattr(trips_router, "trip_text", text)
    now = datetime(2026, 12, 19, 18, tzinfo=trips_router.LOCAL_TZ)
    for _i in range(trips_router.REMIND_TRIES + 2):
        assert await trips_router.remind_due(Bot(), now) == 0
    assert Bot.calls == trips_router.REMIND_TRIES and store.list(1)[0]["reminded"]


# ---------- Графики из нескольких потоков ----------

def test_charts_render_one_at_a_time():
    for name in ("hourly_chart", "daily_chart", "wind_humidity_chart", "compare_chart", "models_chart"):
        assert hasattr(getattr(charts, name), "__wrapped__"), name
    inside, overlap = [0], []

    def slow(*a):
        inside[0] += 1
        overlap.append(inside[0])
        threading.Event().wait(0.02)
        inside[0] -= 1

    locked = charts._locked(slow)
    threads = [threading.Thread(target=locked) for _i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert max(overlap) == 1


def test_new_texts_translated():
    with use("en"):
        text = ask.answer(ask.parse("will it snow on December 6?"), "B", hourly_data(snow_at=(48 + 10,)))
    assert text and "snow" in text.lower()
