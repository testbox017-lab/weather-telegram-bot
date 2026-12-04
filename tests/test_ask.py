"""Короткие вопросы о погоде: разбор фразы (ask.parse) и ответ одной фразой (ask.answer)."""
from datetime import datetime, timedelta

import pytest

import ask
from i18n import use

NOW = "2026-12-04T15:00"  # пятница


def data(rain_at=(), snow_at=(), temp=lambda i: 2 + i % 24 * 0.25, days=4):
    """hourly с полуночи сегодняшнего дня: rain_at/snow_at — номера часов от полуночи."""
    start = datetime(2026, 12, 4)
    n = 24 * days
    h = {"time": [f"{start + timedelta(hours=i):%Y-%m-%dT%H:%M}" for i in range(n)],
         "temperature_2m": [temp(i) for i in range(n)],
         "precipitation_probability": [80 if i in rain_at or i in snow_at else 10 for i in range(n)],
         "precipitation": [1.2 if i in rain_at else 0.0 for i in range(n)],
         "snowfall": [0.8 if i in snow_at else 0.0 for i in range(n)],
         "weather_code": [63 if i in rain_at else 73 if i in snow_at else 3 for i in range(n)],
         "wind_speed_10m": [4.0] * n, "wind_gusts_10m": [9.0] * n, "wind_direction_10m": [200] * n}
    cur = {"time": NOW, "temperature_2m": 3.4, "apparent_temperature": -0.6, "weather_code": 3,
           "wind_speed_10m": 5.2, "wind_gusts_10m": 11.0, "wind_direction_10m": 180}
    return {"current": cur, "hourly": h}


@pytest.mark.parametrize("text, topic, day, hours, place", [
    ("будет ли дождь в 18:00?", "rain", None, (18, 19), ""),
    ("Будет ли дождь в Киеве завтра в 6 вечера?", "rain", 1, (18, 19), "Киеве"),
    ("чи буде сніг у Києві завтра?", "snow", 1, None, "Києві"),
    ("will it rain tomorrow at 6pm?", "rain", 1, (18, 19), ""),
    ("how windy is it in New York now?", "wind", None, None, "New York"),
    ("нужен ли зонт с 15 до 18", "rain", None, (15, 18), ""),
    ("скільки градусів у Бахмачі в п'ятницю?", "temp", None, None, "Бахмачі"),
    ("what's the temperature the day after tomorrow?", "temp", 2, None, ""),
    ("какая погода завтра в 9?", "general", 1, (9, 10), ""),
    ("дождь завтра", "rain", 1, None, ""),
    ("Дождь в Москве?", "rain", None, None, "Москве"),
    ("будет ли дождь в 2 часа дня", "rain", None, (14, 15), ""),
])
def test_parse_questions(text, topic, day, hours, place):
    q = ask.parse(text)
    assert q is not None, text
    assert (q.topic, q.day, q.hours, q.place) == (topic, day, hours, place)


@pytest.mark.parametrize("text", [
    "Киев", "Бахмач", "Снежное", "погода в Снежном", "погода Киев", "погода завтра", "дождь", "Ветер",
    "51.18, 32.83", "Нью-Йорк", "Бахмач, Черниговская", "/weather Киев", "",
])
def test_not_a_question_goes_to_city_lookup(text):
    assert ask.parse(text) is None


def test_period_weekday_and_until():
    q = ask.parse("холодно ли будет в субботу утром?")
    assert (q.topic, q.weekday, q.period, q.place) == ("temp", 5, "morning", "")
    q = ask.parse("будет ли дождь до 18?")
    assert q.until and q.hours == (0, 18)


def test_rain_yes_at_hour():
    q = ask.parse("будет ли дождь в 18:00?")
    text = ask.answer(q, "Бахмач", data(rain_at={18}))
    assert text.startswith("📍 Бахмач, сегодня в 18:00: ☔ да, будет дождь") and "80 %" in text and "1.2 мм" in text


def test_rain_no_and_past_hour_means_tomorrow():
    q = ask.parse("будет ли дождь в 9:00?")  # сейчас 15:00 — значит, завтра
    text = ask.answer(q, "Бахмач", data(rain_at={18}))
    assert "завтра в 09:00" in text and "нет, дождя не ожидается" in text


def test_rain_range_in_period():
    q = ask.parse("будет ли дождь вечером?")
    text = ask.answer(q, "Бахмач", data(rain_at={19, 20}))
    assert "сегодня вечером" in text and "с 19:00 до 21:00" in text and "~2.4 мм" in text


def test_snow_instead_of_rain():
    q = ask.parse("будет ли завтра дождь?")
    text = ask.answer(q, "Бахмач", data(snow_at={24 + 10}))
    assert "дождя не будет, но ожидается снег" in text


def test_snow_question():
    q = ask.parse("чи буде сніг завтра вранці?")
    with use("uk"):
        text = ask.answer(q, "Бахмач", data(snow_at={24 + 7}))
    assert text.startswith("📍 Бахмач, завтра вранці:") and "сніг" in text and "~0.8 см" in text


def test_temperature_now_and_range():
    assert "+3°, ощущается как −1°" in ask.answer(ask.parse("сколько градусов сейчас?"), "Б", data())
    text = ask.answer(ask.parse("какая температура завтра днём?"), "Б", data(temp=lambda i: -3 + i % 24 * 0.5))
    assert "завтра днём" in text and "от +3° до +6°" in text


def test_wind_english():
    with use("en"):
        text = ask.answer(ask.parse("how windy tomorrow at 9am?"), "Kyiv", data())
    assert text.startswith("📍 Kyiv, tomorrow at 09:00: 💨 wind 4 m/s, gusts up to 9 m/s, ")


def test_general_at_hour():
    text = ask.answer(ask.parse("какая погода завтра в 9?"), "Б", data())
    assert "завтра в 09:00" in text and "Пасмурно" in text and "ветер 4 м/с" in text


def test_default_next_12_hours():
    text = ask.answer(ask.parse("будет дождь?"), "Б", data(rain_at={20}))
    assert "в ближайшие 12 часов" in text and "с 20:00 до 21:00" in text


def test_weekday_needs_more_days():
    q = ask.parse("будет ли дождь в среду?")  # сегодня пятница → через 5 дней
    assert ask.max_day(q, datetime.fromisoformat(NOW)) == 6
    assert ask.answer(q, "Б", data()) is None  # в данных только 4 дня — нечего ответить
    assert "ср 09.12" in ask.answer(q, "Б", data(days=7))


@pytest.mark.parametrize("asked, name, same", [
    ("Бахмаче", "Бахмач", True), ("Києві", "Київ", True), ("Москве", "Москва", True), ("Киеве", "Киев", True),
    ("London", "London", True), ("Бахмаче", "Батурин", False), ("Киеве", "Кировоград", False),
])
def test_same_place_word(asked, name, same):
    assert ask.same_place_word(asked, name) is same


def test_place_variants():
    assert ask.place_variants("Киеве") == ["Киев", "Киеве"]
    assert ask.place_variants("London") == ["London"]


def test_stt_clean_and_disabled(monkeypatch):
    import stt

    assert stt.clean(" Киев. ") == "Киев"
    monkeypatch.setenv("VOICE", "off")
    assert not stt.enabled()


def test_general_question_about_place_without_time():
    q = ask.parse("Какая погода в Москве?")
    assert q.topic == "general" and q.place == "Москве" and not ask.timed(q)


def test_weekday_today_means_whole_rest_of_day():
    q = ask.parse("скільки градусів у Бахмачі в п'ятницю?")  # сегодня пятница
    hours, label = ask.resolve(q, datetime.fromisoformat(NOW))
    assert label == "сегодня" and hours[0].hour == 15 and hours[-1].hour == 23


def test_tonight_is_evening_and_night():
    hours, label = ask.resolve(ask.parse("will it snow tonight?"), datetime.fromisoformat(NOW))
    assert label == "сегодня вечером и ночью" and hours[0].hour == 18 and hours[-1].hour == 5


def test_ukrainian_locative_places():
    assert ask.place_variants("Києві")[0] == "Київ"
    assert ask.place_variants("Харкові")[0] == "Харків"
    assert not ask.same_place_word("Києві", "Києво-Олександрівське")
