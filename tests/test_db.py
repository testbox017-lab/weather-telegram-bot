"""bot.db (db.py): переезд хранилищ из JSON, запись только изменений, бэкап базы."""
import json
import sqlite3
from datetime import datetime, timezone

import db
from alerts import Alerts
from normals import Normals
from places import Favorites, LastPlaces
from prefs import Prefs
from review import ForecastLog
from subs import Subscriptions
from trips import Trips
from weather import Place

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_all_stores_migrate_from_json(tmp_path):
    write(tmp_path / "saved_places.json", {"42": [{"name": "Дача", "lat": 51.1, "lon": 32.8, "custom": True}]})
    write(tmp_path / "last_places.json", {"42": {"name": "Бахмач", "lat": 51.18, "lon": 32.83}})
    write(tmp_path / "subscriptions.json", {"42": [{"id": 1, "name": "Бахмач", "lat": 51.18, "lon": 32.83,
                                                     "sched": {"type": "times", "times": ["07:00"]},
                                                     "tz": "Europe/Kyiv", "next": "2026-12-05T05:00:00+00:00"}]})
    write(tmp_path / "alerts.json", {"42": [{"id": 1, "name": "Бахмач", "lat": 51.18, "lon": 32.83,
                                             "kinds": ["frost"], "sent": {}}]})
    write(tmp_path / "prefs.json", {"42": {"lang": "uk"}})
    write(tmp_path / "normals.json", {"51.2,32.8": {"days": {}}})
    write(tmp_path / "trips.json", {"42": [{"id": 1, "reminded": False, "legs": [
        {"name": "Львов", "lat": 49.84, "lon": 24.03, "start": "2026-12-20", "end": "2026-12-25"}]}]})
    write(tmp_path / "forecast_log.json", {"51.18,32.83": {"name": "Бахмач", "days": {}}, "_sent": {"42": "x"}})

    assert Favorites(tmp_path / "saved_places.json").list(42)[0].name == "Дача"
    assert LastPlaces(tmp_path / "last_places.json").get(42) == Place("Бахмач", 51.18, 32.83)
    assert Subscriptions(tmp_path / "subscriptions.json").list(42)[0]["id"] == 1
    assert Alerts(tmp_path / "alerts.json").list(42)[0]["id"] == 1
    assert Prefs(tmp_path / "prefs.json").get(42)["lang"] == "uk"
    assert Normals(tmp_path / "normals.json").cached(51.2, 32.8) == {"days": {}}
    assert ForecastLog(tmp_path / "forecast_log.json")._data["_sent"] == {"42": "x"}
    assert Trips(tmp_path / "trips.json").get(42, 1)["legs"][0]["name"] == "Львов"

    assert not list(tmp_path.glob("*.json"))  # всё переехало
    assert len(list(tmp_path.glob("*.json.migrated"))) == 8
    exported = db.export(tmp_path)
    assert exported["saved_places"]["42"][0]["custom"] is True and exported["prefs"]["42"] == {"lang": "uk"}


def test_json_is_read_only_once(tmp_path):
    write(tmp_path / "prefs.json", {"1": {"lang": "en"}})
    Prefs(tmp_path / "prefs.json").set(1, "lang", "ru")
    (tmp_path / "prefs.json.migrated").rename(tmp_path / "prefs.json")  # файл вернули — второй раз не читается
    assert Prefs(tmp_path / "prefs.json").get(1)["lang"] == "ru"


def test_broken_json_is_kept_and_ignored(tmp_path):
    (tmp_path / "saved_places.json").write_text("{не json", encoding="utf-8")
    fav = Favorites(tmp_path / "saved_places.json")
    assert fav.list(1) == []
    assert (tmp_path / "saved_places.json").exists()  # не переименован: можно разобрать руками
    fav.add(1, Place("Сочи", 43.6, 39.73))
    assert Favorites(tmp_path / "saved_places.json").list(1)[0].name == "Сочи"


def test_save_writes_changes_and_deletes(tmp_path):
    kv = db.KV(tmp_path / "x.json")
    assert kv.load() == {}
    kv.save({"1": {"a": 1}, "2": [1, 2]})
    kv.save({"2": [1, 2, 3]})
    again = db.KV(tmp_path / "x.json")
    assert again.load() == {"2": [1, 2, 3]}
    rows = sqlite3.connect(tmp_path / "bot.db").execute("SELECT key FROM kv WHERE store = 'x'").fetchall()
    assert rows == [("2",)]


def test_failed_save_rolls_back(tmp_path):
    kv = db.KV(tmp_path / "x.json")
    kv.save({"1": 1})
    try:
        kv.save({"1": 2, "2": object()})
    except TypeError:
        pass
    assert db.KV(tmp_path / "x.json").load() == {"1": 1}


def test_stores_share_one_file_and_keys(tmp_path):
    Favorites(tmp_path / "saved_places.json").add(5, Place("A", 1, 2))
    LastPlaces(tmp_path / "last_places.json").set(6, Place("B", 3, 4))
    Prefs(tmp_path / "prefs.json").set(7, "lang", "en")
    assert [p.name for p in tmp_path.iterdir()] == ["bot.db"]
    assert db.keys(tmp_path, ("saved_places", "last_places")) == {"5", "6"}
    assert db.keys(tmp_path / "nope", ("prefs",)) == set()


def test_snapshot_is_a_valid_database(tmp_path):
    assert db.snapshot(tmp_path) is None
    Favorites(tmp_path / "saved_places.json").add(5, Place("A", 1, 2))
    copy = tmp_path / "copy.db"
    copy.write_bytes(db.snapshot(tmp_path))
    con = sqlite3.connect(copy)
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert json.loads(con.execute("SELECT value FROM kv WHERE store='saved_places'").fetchone()[0])[0]["name"] == "A"
