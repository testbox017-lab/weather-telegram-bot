import pytest

from weather import Place, WeatherClient, format_forecast

CURRENT = {"temperature_2m": -3.4, "apparent_temperature": -8.1, "relative_humidity_2m": 81,
           "weather_code": 73, "wind_speed_10m": 4.26}
DAILY = {"time": ["2026-11-14", "2026-11-15"], "weather_code": [73, 0],
         "temperature_2m_max": [-1.2, 2.0], "temperature_2m_min": [-5.6, -4.0],
         "precipitation_probability_max": [90, None]}


def test_format_today():
    t = format_forecast("Москва", {"current": CURRENT, "daily": DAILY})
    assert "Москва" in t and "Снег" in t and "-3°C" in t and "-8°C" in t and "4.3 м/с" in t
    assert "-6…-1°C" in t and "90%" in t


def test_format_week():
    t = format_forecast("Москва", {"current": CURRENT, "daily": DAILY}, 2)
    assert "Сб 14.11" in t and "Вс 15.11" in t and "☔️ 0%" in t


class FakeClient(WeatherClient):
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    async def _get(self, url, params, **kw):
        self.calls.append((url, params, kw))
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_find_city():
    c = FakeClient([{"results": [{"name": "Москва", "admin1": "Москва", "country": "Россия",
                                  "latitude": 55.75, "longitude": 37.62}]}])
    p = await c.find_city("Москва")
    assert p == Place("Москва, Россия", 55.75, 37.62)


@pytest.mark.asyncio
async def test_city_not_found():
    c = FakeClient([{}, []])
    assert await c.find_city("Абырвалг") is None
    assert "nominatim" in c.calls[1][0] and "MyWeatherOpenMeteobot" in c.calls[1][2]["headers"]["User-Agent"]


@pytest.mark.asyncio
async def test_osm_fallback_finds_mountain():
    c = FakeClient([{}, [{"lat": "48.1602", "lon": "24.5002", "name": "Говерла", "category": "natural",
                         "type": "peak", "display_name": "Говерла, Ворохтянская поселковая громада, "
                                                         "Надворнянский район, Ивано-Франковская область, Украина"}]])
    places, obvious = await c.find_cities("Говерла")
    assert obvious and places == [Place("Говерла (вершина), Ивано-Франковская область, Украина", 48.1602, 24.5002)]
    assert c.calls[1][1]["q"] == "Говерла" and c.calls[1][1]["accept-language"] == "ru"


@pytest.mark.asyncio
async def test_osm_not_asked_when_city_found():
    c = FakeClient([{"results": [{"name": "Бахмач", "country": "Украина", "latitude": 51.18, "longitude": 32.83}]}])
    places, _ = await c.find_cities("Бахмач")
    assert places and len(c.calls) == 1


@pytest.mark.asyncio
async def test_forecast_params():
    c = FakeClient([{"current": CURRENT, "daily": DAILY}])
    await c.forecast(Place("X", 1, 2), 7)
    assert c.calls[0][1]["forecast_days"] == 7 and c.calls[0][1]["wind_speed_unit"] == "ms"


@pytest.mark.asyncio
async def test_model_param_from_hook():
    c = FakeClient([{"current": CURRENT, "daily": DAILY}] * 3)
    await c.fetch(Place("X", 1, 2), 1)
    assert "models" not in c.calls[0][1]
    c.model_hook = lambda: "ecmwf_ifs025"
    await c.fetch(Place("X", 1, 2), 1)
    assert c.calls[1][1]["models"] == "ecmwf_ifs025"
    from datetime import date
    await c.fetch_day(Place("X", 1, 2), date(2020, 1, 1), archive=True)
    assert "models" not in c.calls[2][1]  # у архива своя реанализ-модель


class FakeResponse:
    def __init__(self, status, body=None):
        self.status, self.body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def raise_for_status(self):
        import aiohttp
        if self.status >= 400:
            raise aiohttp.ClientResponseError(None, (), status=self.status)

    async def json(self):
        return self.body


class FakeSession:
    def __init__(self, statuses):
        self.statuses, self.calls = list(statuses), 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        return FakeResponse(self.statuses.pop(0), {"ok": True})


@pytest.mark.asyncio
async def test_retry_on_503():
    s = FakeSession([503, 503, 200])
    c = WeatherClient(s)
    c.retry_delays = (0, 0)
    assert await c._get("u", {}) == {"ok": True} and s.calls == 3


@pytest.mark.asyncio
async def test_no_retry_on_400_and_gives_up():
    import aiohttp
    c = WeatherClient(FakeSession([400]))
    c.retry_delays = (0, 0)
    with pytest.raises(aiohttp.ClientResponseError):
        await c._get("u", {})
    s = FakeSession([503, 503, 503])
    c = WeatherClient(s)
    c.retry_delays = (0, 0)
    with pytest.raises(aiohttp.ClientResponseError):
        await c._get("u", {})
    assert s.calls == 3


@pytest.mark.asyncio
async def test_osm_retries_without_kind_word():
    belarus = {"lat": "53.43", "lon": "25.92", "name": "озеро Свитязь", "type": "lake",
               "display_name": "озеро Свитязь, Гродненская область, Беларусь"}
    volyn = {"lat": "51.49", "lon": "23.85", "name": "Свитязь", "type": "lake",
             "display_name": "Свитязь, Шацкий район, Волынская область, Украина"}
    c = FakeClient([{}, [belarus], [volyn, belarus]])
    WeatherClient._osm_last = 0.0
    places, obvious = await c.find_cities("озеро Свитязь")
    assert [c.calls[i][1]["q"] for i in (1, 2)] == ["озеро Свитязь", "Свитязь"]
    assert not obvious and [p.name for p in places] == ["озеро Свитязь (озеро), Гродненская область, Беларусь",
                                                       "Свитязь (озеро), Волынская область, Украина"]


class CountingSession:
    def __init__(self):
        self.calls = 0

    def get(self, url, params=None, timeout=None, **kw):
        self.calls += 1
        return FakeResponse(200, {"n": self.calls, "list": [1]})


@pytest.mark.asyncio
async def test_cache_same_request_within_ttl():
    from weather import ResponseCache

    s = CountingSession()
    c = WeatherClient(s)
    now = [0.0]
    c._cache = ResponseCache(clock=lambda: now[0])
    first = await c._get("https://api.open-meteo.com/v1/forecast", {"latitude": 1, "longitude": 2})
    first["list"].append(2)  # вызывающий меняет ответ — кэш от этого не портится
    again = await c._get("https://api.open-meteo.com/v1/forecast", {"longitude": 2, "latitude": 1})
    assert s.calls == 1 and again == {"n": 1, "list": [1]}
    await c._get("https://api.open-meteo.com/v1/forecast", {"latitude": 1, "longitude": 3})  # другое место
    assert s.calls == 2
    now[0] = 301  # 5 минут прошло
    assert (await c._get("https://api.open-meteo.com/v1/forecast", {"latitude": 1, "longitude": 2}))["n"] == 3
    assert c.cache.stats == {"requests": 3, "hits": 1}


@pytest.mark.asyncio
async def test_cache_ttl_by_host_and_off():
    from weather import ResponseCache, cache_ttl

    assert cache_ttl("https://geocoding-api.open-meteo.com/v1/search") == 24 * 3600
    assert cache_ttl("https://api.open-meteo.com/v1/forecast") == 300
    s = CountingSession()
    c = WeatherClient(s)
    c._cache = ResponseCache()
    await c._get("u", {}, ttl=0)
    await c._get("u", {}, ttl=0)
    assert s.calls == 2 and len(c.cache) == 0


def test_cache_evicts_oldest():
    from weather import ResponseCache

    cache = ResponseCache(max_items=2)
    for i in range(3):
        cache.put(("u", (("i", str(i)),)), {"i": i}, 60)
    assert len(cache) == 2 and cache.get(("u", (("i", "0"),))) is None and cache.get(("u", (("i", "2"),))) == {"i": 2}


@pytest.mark.asyncio
async def test_errors_are_not_cached():
    s = FakeSession([400, 200])
    c = WeatherClient(s)
    c.retry_delays = (0, 0)
    import aiohttp
    with pytest.raises(aiohttp.ClientResponseError):
        await c._get("u", {})
    assert await c._get("u", {}) == {"ok": True} and c.cache.stats["errors"] == 1
