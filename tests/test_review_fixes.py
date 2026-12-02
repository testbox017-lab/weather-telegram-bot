"""Исправления после проверки кода (02.12.2026): названия мест у кнопок, экранирование имени,
«сегодня» по Киеву, рассылки без сдвига, получатель бэкапа и сторожа."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

import core
import dates
import databackup
from places import RECENT, LastPlaces
from subs import Subscriptions, run_due
from weather import Place

UTC = timezone.utc
KYIV = Place("Киев, Украина", 50.45, 30.52)
BAKHMACH = Place("Бахмач, Черниговская область, Украина", 51.18, 32.83)


@pytest.fixture
def stores(monkeypatch, tmp_path):
    for name, cls in (("saved", core.Favorites), ("last_places", core.LastPlaces), ("subs", core.Subscriptions),
                      ("alerts", core.Alerts)):
        monkeypatch.setattr(core, name, cls(tmp_path / f"{name}.json"))
    return tmp_path


def test_place_name_from_subscription_and_alert(stores):
    core.last_places.set(1, KYIV)
    core.subs.add(1, BAKHMACH, {"times": ["07:00"]}, "Europe/Kyiv", datetime.now(UTC))
    assert core.place_name(1, 51.18, 32.83) == BAKHMACH.name  # «📊 Подробно» под краткой рассылкой
    core.alerts.add(1, Place("Дача", 50.1, 30.9))
    assert core.place_name(1, 50.1, 30.9) == "Дача"  # «🌤 Погода» под предупреждением
    assert core.place_name(1, 10.0, 10.0) == "Выбранное место"


def test_place_name_for_older_forecast(stores):
    """Кнопки под прогнозом, который уже не последний, знают своё место."""
    core.last_places.set(1, KYIV)
    core.last_places.set(1, BAKHMACH)
    assert core.place_name(1, 50.45, 30.52) == KYIV.name
    again = LastPlaces(stores / "last_places.json")  # пережило перезапуск
    assert again.get(1) == BAKHMACH and again.known_name(1, 50.45, 30.52) == KYIV.name


def test_recent_places_limited_and_old_format(tmp_path):
    path = tmp_path / "last.json"
    path.write_text(json.dumps({"1": {"name": "Старое", "lat": 1.0, "lon": 2.0}}), encoding="utf-8")
    lp = LastPlaces(path)
    assert lp.known_name(1, 1.0, 2.0) == "Старое"  # старый формат без "recent"
    for i in range(RECENT + 5):
        lp.set(1, Place(f"P{i}", float(i), 0.0))
    rec = lp._data["1"]["recent"]
    assert len(rec) == RECENT and rec[0]["name"] == f"P{RECENT + 4}"
    assert lp.known_name(1, 1.0, 2.0) is None and lp.known_name(1, 0.0, 0.0) is None


@pytest.mark.asyncio
async def test_place_name_escaped_in_forecast(monkeypatch):
    got = {}

    def fake_format(name, data, days):
        got["name"] = name
        return f"📍 <b>{name}</b>"

    monkeypatch.setattr(core, "format_forecast", fake_format)
    monkeypatch.setattr(core, "render_charts", lambda *a: [])
    _data, text, _pngs, short = await core.build_weather(Place("Дача <мамы> & сад", 50.0, 30.0), 7,
                                                         data={"daily": {}, "geomag": None})
    assert got["name"] == "Дача &lt;мамы&gt; &amp; сад" and "<мамы>" not in text


def test_today_is_kyiv_not_utc(monkeypatch):
    class Late(datetime):
        @classmethod
        def now(cls, tz=None):  # 22:30 UTC = 00:30 следующего дня по Киеву (зима)
            return datetime(2026, 12, 2, 22, 30, tzinfo=UTC).astimezone(tz)

    monkeypatch.setattr(dates, "datetime", Late)
    assert dates.today() == date(2026, 12, 3)
    assert dates.parse_date("завтра", dates.today()) == date(2026, 12, 4)
    assert datetime.now(dates.LOCAL_TZ).tzinfo == ZoneInfo("Europe/Kyiv")


def test_hourly_subscription_does_not_drift(tmp_path):
    start = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
    s = Subscriptions(tmp_path / "s.json")
    s.add(1, BAKHMACH, {"hours": 12}, "UTC", start - timedelta(hours=12))

    async def send(uid, sub):
        pass

    t = start
    for _i in range(20):  # каждая отправка — на 25 с позже назначенного (такт планировщика 30 с)
        planned = datetime.fromisoformat(s.list(1)[0]["next"])
        t = planned + timedelta(seconds=25)
        assert asyncio.run(run_due(s, t, send, pause=0)) == 1
    nxt = datetime.fromisoformat(s.list(1)[0]["next"])
    assert (nxt.minute, nxt.second) == (0, 0)


def test_backup_owner_ignores_prefs_of_strangers(tmp_path):
    (tmp_path / "saved_places.json").write_text(json.dumps({"42": []}), encoding="utf-8")
    (tmp_path / "prefs.json").write_text(json.dumps({"42": {}, "7": {"lang": "en"}}), encoding="utf-8")
    assert databackup.owner(tmp_path, {}) == 42
