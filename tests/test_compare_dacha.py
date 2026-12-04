"""Сравнение со вчера и с прошлым годом, режим «Дача»."""
import asyncio
from datetime import date

import pytest

import core
import dacha
import weather
from weather import Place, day_vs_yesterday, format_forecast, format_short, year_ago, year_ago_text

PLACE = Place("Бахмач", 51.18, 32.83)


def today_data(lo=2.0, hi=8.0, ylo=-1.0, yhi=3.0, **extra) -> dict:
    return {
        "current": {"time": "2026-12-04T13:00", "temperature_2m": 7.0, "apparent_temperature": 5.0,
                    "relative_humidity_2m": 70, "weather_code": 3, "wind_speed_10m": 3.0},
        "hourly": {"time": ["2026-12-04T13:00"], "temperature_2m": [7.0]},
        "daily": {"time": ["2026-12-04"], "temperature_2m_min": [lo], "temperature_2m_max": [hi],
                  "precipitation_probability_max": [10]},
        "yesterday": {"daily": {"time": ["2026-12-03"], "temperature_2m_min": [ylo], "temperature_2m_max": [yhi]},
                      "hourly": {"time": ["2026-12-03T13:00"], "temperature_2m": [2.0]}},
        **extra,
    }


# ---------- Вчера и год назад ----------

def test_day_vs_yesterday_warmer_colder_same():
    assert day_vs_yesterday(today_data()) == "📆 Вчера было -1…3°C — сегодня на 4° теплее"
    assert day_vs_yesterday(today_data(lo=-5, hi=-1)).endswith("сегодня на 4° холоднее")
    assert day_vs_yesterday(today_data(lo=-1, hi=3.4)).endswith("сегодня так же")


def test_day_vs_yesterday_without_data():
    data = today_data()
    del data["yesterday"]
    assert day_vs_yesterday(data) is None
    assert day_vs_yesterday(today_data(ylo=None)) is None


def test_year_ago_date_and_leap_day():
    assert year_ago(date(2026, 12, 4)) == date(2025, 12, 4)
    assert year_ago(date(2028, 2, 29)) == date(2027, 2, 28)


def test_year_ago_text():
    data = today_data(year_ago={"date": "2025-12-04", "tmin": -6.2, "tmax": -1.0, "rain": 2.14})
    assert year_ago_text(data) == "🗓 Год назад, 04.12.2025: -6…-1°C, осадки 2.1 мм — сегодня на 9° теплее"
    data["year_ago"]["rain"] = 0.0
    assert ", без осадков — " in year_ago_text(data)
    assert year_ago_text(today_data()) is None
    assert year_ago_text(today_data(year_ago={})) is None


def test_forecast_shows_both_lines_only_for_today():
    data = today_data(year_ago={"date": "2025-12-04", "tmin": 0.0, "tmax": 4.0, "rain": None})
    text = format_forecast("Бахмач", data, 1)
    assert "📆 Вчера было -1…3°C" in text and "🗓 Год назад, 04.12.2025: 0…4°C — сегодня на 3° теплее" in text
    assert text.index("Сегодня:") < text.index("📆 Вчера было") < text.index("🗓 Год назад")
    assert "🔺 На 5° теплее, чем вчера в это время" in text  # прежняя строка про этот час осталась


def test_translated_lines():
    from i18n import use

    data = today_data(year_ago={"date": "2025-12-04", "tmin": -6.0, "tmax": -2.0, "rain": 1.0})
    with use("en"):
        assert day_vs_yesterday(data) == "📆 Yesterday was -1…3°C — today is 4° warmer"
        assert year_ago_text(data).startswith("🗓 A year ago, 04.12.2025: -6…-2°C, precipitation 1.0 mm")
        assert "🏡 <b>Garden — X</b>" in dacha.format_dacha("X", garden())


def test_short_field_yesterday():
    data = today_data()
    assert "вчера" not in format_short("Бахмач", data)
    assert "🔺 На 5° теплее, чем вчера в это время" in format_short("Бахмач", data, ["now", "yesterday"])
    assert "yesterday" in weather.SHORT_FIELDS and "yesterday" not in weather.SHORT_DEFAULT


@pytest.mark.asyncio
async def test_add_year_ago_caches_and_survives_errors(monkeypatch):
    calls = []

    class Client:
        async def fetch_year_ago(self, place, day):
            calls.append(day)
            return {"date": "2025-12-04", "tmin": 1.0, "tmax": 2.0, "rain": 0.0}

    monkeypatch.setattr(core, "client", Client(), raising=False)
    monkeypatch.setattr(core, "_year_ago", {})
    data = await core.add_year_ago(today_data(), PLACE)
    again = await core.add_year_ago(today_data(), PLACE)
    assert data["year_ago"]["tmin"] == 1.0 and again["year_ago"]["tmax"] == 2.0
    assert calls == [date(2026, 12, 4)]  # второй раз — из памяти

    class Broken:
        async def fetch_year_ago(self, place, day):
            raise RuntimeError("archive down")

    class Slow:
        async def fetch_year_ago(self, place, day):
            await asyncio.sleep(1)

    monkeypatch.setattr(core, "_year_ago", {})
    for client in (Broken(), Slow(), object()):
        monkeypatch.setattr(core, "client", client, raising=False)
        assert "year_ago" not in await core.add_year_ago(today_data(), PLACE, wait=0.05)
    assert core._year_ago == {}  # ошибки не запоминаются


@pytest.mark.asyncio
async def test_fetch_year_ago_parses_archive(monkeypatch):
    client = weather.WeatherClient(None)
    asked = {}

    async def get(url, params, timeout=10, headers=None):
        asked.update(params, url=url)
        return {"daily": {"time": ["2025-12-04"], "temperature_2m_max": [3.5], "temperature_2m_min": [-2.0],
                          "precipitation_sum": [0.4]}}

    monkeypatch.setattr(client, "_get", get)
    got = await client.fetch_year_ago(PLACE, date(2026, 12, 4))
    assert got == {"date": "2025-12-04", "tmin": -2.0, "tmax": 3.5, "rain": 0.4}
    assert asked["url"] == weather.ARCHIVE_URL and asked["start_date"] == asked["end_date"] == "2025-12-04"

    async def empty(url, params, timeout=10, headers=None):
        return {"daily": {"time": ["2025-12-04"], "temperature_2m_max": [None], "temperature_2m_min": [None]}}

    monkeypatch.setattr(client, "_get", empty)
    assert await client.fetch_year_ago(PLACE, date(2026, 12, 4)) == {}


# ---------- Дача ----------

def garden(lows=(5,) * 7, highs=(20,) * 7, rain_past=(0,) * 7, et0=(3,) * 7, rain_ahead=(0,) * 7,
           moist=0.28, soil0=6.0, soil0_night=None) -> dict:
    past_days = [f"2026-05-{d:02d}" for d in range(1, 8)]
    ahead_days = [f"2026-05-{d:02d}" for d in range(8, 15)]
    hours = [f"{d}T{h:02d}:00" for d in past_days + ahead_days for h in range(24)]
    soil_t = []
    for t in hours:
        night = soil0_night and t[:10] in soil0_night and t[11:13] in ("03", "04", "05")
        soil_t.append(soil0_night[t[:10]] if night else soil0)
    n = len(hours)
    return {
        "current": {"time": "2026-05-08T12:00", "temperature_2m": 15.0},
        "daily": {"time": past_days + ahead_days,
                  "temperature_2m_min": [8] * 7 + list(lows), "temperature_2m_max": [18] * 7 + list(highs),
                  "precipitation_sum": list(rain_past) + list(rain_ahead),
                  "precipitation_probability_max": [0] * 14, "et0_fao_evapotranspiration": list(et0) + [3] * 7},
        "hourly": {"time": hours, "soil_temperature_0cm": soil_t, "soil_temperature_6cm": [7.0] * n,
                   "soil_moisture_3_to_9cm": [moist] * n, "soil_moisture_9_to_27cm": [0.31] * n},
    }


def test_split_uses_place_today():
    past, ahead, hour = dacha.split(garden())
    assert past["time"][-1] == "2026-05-07" and ahead["time"][0] == "2026-05-08" and len(ahead["time"]) == 7
    assert garden()["hourly"]["time"][hour] == "2026-05-08T12:00"


def test_frost_air_and_ground():
    text = dacha.format_dacha("Дача", garden(lows=(5, -2, 1, 5, 5, -6, 5), soil0_night={"2026-05-10": -1.0}))
    assert text.splitlines()[2] == "❄️ Заморозки: Сб 09.05 (−2°), Ср 13.05 (−6°)"
    assert "— сильный мороз" in dacha.format_dacha("Дача", garden(lows=(5, -11, 5, 5, 5, 5, 5)))
    assert "🌱 Заморозки на почве возможны: Вс 10.05" in text
    mild = dacha.format_dacha("Дача", garden(lows=(5, -1, 5, 5, 5, 5, 5)))
    assert "— укройте теплолюбивые растения" in mild and "на почве" not in mild
    assert "❄️ Заморозков в ближайшие 7 дн. не ожидается" in dacha.format_dacha("Дача", garden())


def test_rain_and_soil_lines():
    text = dacha.format_dacha("Дача", garden(rain_past=(1, 2, 0, 0, 0, 0, 3.5), rain_ahead=(0, 0, 0, 7.5, 0, 1, 0)))
    assert "☔️ Осадки за 7 дн.: 6.5 мм, испарилось 21.0 мм" in text
    assert "🌧 Прогноз на 7 дн.: 8.5 мм, больше всего Пн 11.05 — 7.5 мм" in text
    assert "🌱 Почва: влажность 28% (влажная), глубже (9–27 см) 31%, на поверхности +6°, на глубине 6 см +7°" in text
    assert text.startswith("🏡 <b>Дача — Дача</b>")


@pytest.mark.parametrize("kw, advice", [
    ({"highs": (3,) * 7}, "холодно"),
    ({"rain_ahead": (2, 4, 0, 0, 0, 0, 0)}, "Полив можно отложить: в ближайшие 3 дня ожидается 6 мм"),
    ({"moist": 0.10}, "Нужен полив: почва сухая. Лучше вечером."),
    ({"moist": 0.10, "highs": (30,) * 7}, "не в жару"),
    ({"moist": 0.20, "et0": (4,) * 7}, "Нужен полив: за неделю испарилось на 28 мм больше"),
    ({"moist": 0.30, "et0": (2,) * 7}, "Скоро понадобится полив"),
    ({"moist": 0.30, "et0": (1,) * 7, "rain_past": (1,) * 7}, "Полив не нужен: почва достаточно влажная"),
    ({"moist": 0.40, "et0": (5,) * 7}, "Полив не нужен: почва достаточно влажная"),
])
def test_watering(kw, advice):
    assert advice in dacha.format_dacha("Дача", garden(**kw)).splitlines()[-1]


def test_dacha_without_soil_data():
    data = garden()
    data["hourly"] = {}
    text = dacha.format_dacha("Дача", data)
    assert "Почва" not in text and "💧" in text


@pytest.mark.asyncio
async def test_fetch_dacha_params(monkeypatch):
    client = weather.WeatherClient(None)
    client.model_hook = staticmethod(lambda: "gfs_seamless")
    asked = {}

    async def get(url, params, timeout=10, headers=None):
        asked.update(params)
        return {}

    monkeypatch.setattr(client, "_get", get)
    await client.fetch_dacha(PLACE)
    assert asked["past_days"] == 7 and asked["forecast_days"] == 7 and "models" not in asked
    assert "et0_fao_evapotranspiration" in asked["daily"] and "soil_moisture_3_to_9cm" in asked["hourly"]


def test_forecast_markup_has_dacha_button():
    cbs = [b.callback_data for row in core.forecast_markup(1, PLACE).inline_keyboard for b in row]
    assert "da:51.180:32.830" in cbs
    assert ("dacha", "Дача: заморозки, осадки, почва, полив") in core.COMMANDS
