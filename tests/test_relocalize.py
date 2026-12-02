"""Язык: угадывание по Telegram и перевод названий мест при смене языка."""
import pytest

import core
from handlers import settings as settings_router
from i18n import use
from places import Favorites, LastPlaces
from prefs import Prefs
from subs import Subscriptions
from alerts import Alerts
from weather import Place, WeatherClient

RU = "Бахмач, Черниговская область, Украина"
UK = "Бахмач, Чернігівська область, Україна"


def test_guess_lang(tmp_path):
    p = Prefs(tmp_path / "prefs.json")
    assert p.guess_lang(1, "uk-UA") and p.get(1)["lang"] == "uk"
    assert not p.guess_lang(1, "en")  # уже выбран — не трогаем
    assert not p.guess_lang(2, "de") and not p.guess_lang(3, None)
    assert p.get(2)["lang"] == "ru"
    p.set(4, "model", "gfs_seamless")  # другие настройки есть, а языка нет — угадываем
    assert p.guess_lang(4, "EN") and p.get(4)["lang"] == "en"


class GeoClient(WeatherClient):
    def __init__(self, results):
        self.results, self.queries = results, []

    async def _get(self, url, params, **kw):
        self.queries.append((params["name"], params["language"]))
        return {"results": self.results}


@pytest.mark.asyncio
async def test_localized_name():
    near = {"name": "Бахмач", "admin1": "Чернігівська область", "country": "Україна",
            "latitude": 51.181, "longitude": 32.82}
    far = {"name": "Бахмач", "admin1": "Інша", "country": "Україна", "latitude": 49.0, "longitude": 30.0}
    c = GeoClient([far, near])
    with use("uk"):
        assert await c.localized_name(Place(RU, 51.18, 32.83)) == UK
    assert c.queries == [("Бахмач", "uk")]
    assert await GeoClient([far]).localized_name(Place(RU, 51.18, 32.83)) is None  # то же место не нашлось
    for name in ("Дача", "Точка 51.18, 32.83"):  # своё имя и координаты не трогаем
        c = GeoClient([near])
        assert await c.localized_name(Place(name, 51.18, 32.83)) is None and not c.queries
    assert await GeoClient([near]).localized_name(Place(UK, 51.18, 32.83)) is None  # уже так


class NameClient:
    def __init__(self):
        self.calls = 0

    async def localized_name(self, place):
        self.calls += 1
        if place.name == "Сломано, X":
            raise RuntimeError("geo down")
        return UK if place.name == RU else None


@pytest.mark.asyncio
async def test_relocalize_places(tmp_path, monkeypatch):
    saved, last = Favorites(tmp_path / "s.json"), LastPlaces(tmp_path / "l.json")
    subs, alerts = Subscriptions(tmp_path / "subs.json"), Alerts(tmp_path / "a.json")
    for name, store in (("saved", saved), ("last_places", last), ("subs", subs), ("alerts", alerts)):
        monkeypatch.setattr(core, name, store)
    client = NameClient()
    monkeypatch.setattr(core, "client", client, raising=False)
    saved.add(1, Place(RU, 51.18, 32.83))
    saved.add(1, Place("Дача", 50.0, 30.0))
    saved.add(1, Place("Сломано, X", 49.0, 31.0))
    saved.add(2, Place(RU, 51.18, 32.83))  # чужие места не трогаем
    last.set(1, Place("Дача", 50.0, 30.0))
    last.set(1, Place(RU, 51.18, 32.83))  # недавние места (кнопки под старыми прогнозами) — тоже
    subs._data["1"] = [{"id": 1, "name": RU, "lat": 51.18, "lon": 32.83, "sched": {}, "next": ""}]
    alerts._data["1"] = [{"id": 1, "name": RU, "lat": 51.18, "lon": 32.83, "kinds": []}]
    assert await settings_router.relocalize_places(1, pause=0) == 1
    assert client.calls == 3  # одно и то же место спрашиваем один раз
    assert [p.name for p in saved.list(1)] == [UK, "Дача", "Сломано, X"]
    assert saved.list(2)[0].name == RU
    assert last.get(1).name == UK and subs._data["1"][0]["name"] == UK and alerts._data["1"][0]["name"] == UK
    assert [p.name for p in Favorites(tmp_path / "s.json").list(1)][0] == UK  # сохранено в файл
    assert LastPlaces(tmp_path / "l.json").get(1).name == UK
    assert [r["name"] for r in LastPlaces(tmp_path / "l.json")._data["1"]["recent"]] == [UK, "Дача"]
    assert Subscriptions(tmp_path / "subs.json")._data["1"][0]["name"] == UK
    assert await settings_router.relocalize_places(1, pause=0) == 0  # уже переведено
