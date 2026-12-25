"""Память о последнем месте пользователя и данные для inline-кнопок."""
import re
import logging
from pathlib import Path

import db
from i18n import N_, _, variants
from weather import Place

DEFAULT_NAME = N_("Выбранное место")  # переводится при показе: _(DEFAULT_NAME)


class LastPlaces:
    """Последнее место (name, lat, lon) каждого пользователя, хранится в bot.db (db.py)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._kv = db.KV(self.path)
        self._data: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        try:
            raw = self._kv.load()
            self._data = {str(k): v for k, v in raw.items()
                          if isinstance(v, dict) and {"name", "lat", "lon"} <= v.keys()}
        except Exception:
            logging.exception("не удалось прочитать %s", self.path)
            self._data = {}

    def save(self) -> None:
        self._kv.save(self._data)

    def get(self, user_id: int) -> Place | None:
        v = self._data.get(str(user_id))
        return Place(v["name"], float(v["lat"]), float(v["lon"])) if v else None

    def set(self, user_id: int, place: Place) -> None:
        old = self._data.get(str(user_id)) or {}
        new = {"name": place.name, "lat": place.lat, "lon": place.lon}
        recent = [new] + [r for r in old.get("recent") or [] if isinstance(r, dict) and not _same(r, new)]
        recent = recent[:RECENT]
        if {k: old.get(k) for k in new} == new and old.get("recent") == recent:
            return
        self._data[str(user_id)] = {**new, "recent": recent}
        try:
            self.save()
        except Exception:
            logging.exception("не удалось сохранить %s", self.path)

    def known_name(self, user_id: int, lat: float, lon: float) -> str | None:
        """Имя места по координатам из кнопки: последнее место или одно из недавних, иначе None."""
        v = self._data.get(str(user_id)) or {}
        for r in [v] + list(v.get("recent") or []):
            if isinstance(r, dict) and r.get("name") and _same(r, {"lat": lat, "lon": lon}):
                return r["name"]
        return None

    def recent(self, user_id: int) -> list[Place]:
        """Последнее место и недавние, без повторов (для вопросов «будет ли дождь в Бахмаче?»)."""
        v = self._data.get(str(user_id)) or {}
        out = []
        for r in [v] + list(v.get("recent") or []):
            if isinstance(r, dict) and {"name", "lat", "lon"} <= r.keys() \
                    and not any(_same(r, {"lat": p.lat, "lon": p.lon}) for p in out):
                out.append(Place(r["name"], float(r["lat"]), float(r["lon"])))
        return out

    def name_for(self, user_id: int, lat: float, lon: float) -> str:
        """Имя места по координатам из кнопки, если пользователь недавно смотрел это место."""
        return self.known_name(user_id, lat, lon) or _(DEFAULT_NAME)


RECENT = 30  # столько недавних мест помним, чтобы кнопки под старыми прогнозами знали название


def _same(a: dict, b: dict) -> bool:
    try:
        return (round(float(a["lat"]), 3), round(float(a["lon"]), 3)) == (round(float(b["lat"]), 3),
                                                                          round(float(b["lon"]), 3))
    except (KeyError, TypeError, ValueError):
        return False


def build_cb(days: int, lat: float, lon: float) -> str:
    """callback_data вида "w:1:55.756:37.617" (всегда ≤ 64 байт)."""
    return f"w:{days}:{lat:.3f}:{lon:.3f}"


def parse_cb(data: str | None) -> tuple[int, float, float] | None:
    """Обратное к build_cb; None для чужих/битых данных."""
    try:
        prefix, days, lat, lon = (data or "").split(":")
        days, lat, lon = int(days), float(lat), float(lon)
    except ValueError:
        return None
    if prefix != "w" or days not in (1, 7) or not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return None
    return days, lat, lon


FAV_LIMIT = 20
NAME_LIMIT = 40  # длина своего названия места (как у «/add широта долгота название»)
_NUM = r"([-+]?\d{1,3}(?:[.,]\d+)?)"
_COORDS_RE = re.compile(rf"^\s*{_NUM}\s*[,;\s]\s*{_NUM}\s*(.*)$")


def parse_coords(text: str | None) -> tuple[float, float, str] | None:
    """«55.75, 37.61 Дача» / «55,75 37,61» → (lat, lon, имя или "")."""
    m = _COORDS_RE.match((text or "").strip())
    if not m:
        return None
    a, b, rest = m.groups()
    try:
        lat, lon = float(a.replace(",", ".")), float(b.replace(",", "."))
    except ValueError:
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon, rest.strip(" ,;-—")[:NAME_LIMIT]


def coords_name(lat: float, lon: float) -> str:
    return _("Точка {lat:.2f}, {lon:.2f}", lat=lat, lon=lon)


GEO_NAME = N_("Ваше местоположение")  # так подписан прогноз по геолокации


def name_to_save(place: Place) -> Place:
    """«Ваше местоположение» и «Выбранное место» — не названия: сохранённые под ними разные точки затирали бы
    друг друга («Мои места» считают одинаковое название тем же местом). Вместо них — координаты."""
    if place.name in variants(GEO_NAME) | variants(DEFAULT_NAME):
        return Place(coords_name(place.lat, place.lon), place.lat, place.lon)
    return place



class Favorites:
    """Избранные места пользователя (до FAV_LIMIT штук), хранятся в bot.db (db.py)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._kv = db.KV(self.path)
        self._data: dict[str, list[dict]] = {}
        self.load()

    def load(self) -> None:
        try:
            raw = self._kv.load()
            self._data = {str(k): [p for p in v if isinstance(p, dict) and {"name", "lat", "lon"} <= p.keys()]
                          for k, v in raw.items() if isinstance(v, list)}
        except Exception:
            logging.exception("не удалось прочитать %s", self.path)
            self._data = {}

    def save(self) -> None:
        self._kv.save(self._data)

    def list(self, user_id: int) -> list[Place]:
        return [Place(p["name"], float(p["lat"]), float(p["lon"])) for p in self._data.get(str(user_id), [])]

    def find(self, user_id: int, lat: float, lon: float) -> int | None:
        for i, p in enumerate(self.list(user_id)):
            if round(p.lat, 3) == round(lat, 3) and round(p.lon, 3) == round(lon, 3):
                return i
        return None

    def find_name(self, user_id: int, name: str) -> int | None:
        name = name.strip().casefold()
        for i, p in enumerate(self.list(user_id)):
            if p.name.casefold() == name:
                return i
        return None

    def add(self, user_id: int, place: Place) -> str:
        """'added' | 'updated' (те же координаты или имя) | 'exists' (ничего не изменилось) | 'full'."""
        items = self._data.setdefault(str(user_id), [])
        new = {"name": place.name, "lat": place.lat, "lon": place.lon}
        i = self.find(user_id, place.lat, place.lon)
        if i is not None and items[i].get("custom"):  # «Дача» из «✏️ Переименовать» — та же точка геолокацией
            return "exists"                            # или по координатам не должна вернуть «Точку 51.18, …»
        if i is None:
            i = self.find_name(user_id, place.name)
        if i is not None:
            if {k: items[i].get(k) for k in new} == new:  # то же место (своё название сохраняется)
                return "exists"
            items[i] = new
            self._save_safe()
            return "updated"
        if len(items) >= FAV_LIMIT:
            return "full"
        items.append(new)
        self._save_safe()
        return "added"

    def rename(self, user_id: int, lat: float, lon: float, name: str) -> str:
        """Своё название места: 'ok' | 'same' | 'taken' (так уже зовут другое место) | 'missing'.
        Отмечаем "custom", чтобы смена языка не заменила его названием из геокодера."""
        i = self.find(user_id, lat, lon)
        if i is None:
            return "missing"
        j = self.find_name(user_id, name)
        if j is not None and j != i:
            return "taken"
        item = self._data[str(user_id)][i]
        if item["name"] == name and item.get("custom"):
            return "same"
        item["name"], item["custom"] = name, True
        self._save_safe()
        return "ok"

    def is_custom(self, user_id: int, lat: float, lon: float) -> bool:
        i = self.find(user_id, lat, lon)
        return i is not None and bool(self._data[str(user_id)][i].get("custom"))

    def remove_by(self, user_id: int, key: str) -> Place | None:
        """Удаление по номеру (с 1) или по названию."""
        key = key.strip()
        if key.isdecimal():
            return self.remove(user_id, int(key) - 1)
        i = self.find_name(user_id, key)
        return None if i is None else self.remove(user_id, i)

    def remove(self, user_id: int, index: int) -> Place | None:
        items = self._data.get(str(user_id), [])
        if not 0 <= index < len(items):
            return None
        p = items.pop(index)
        self._save_safe()
        return Place(p["name"], float(p["lat"]), float(p["lon"]))

    def _save_safe(self) -> None:
        try:
            self.save()
        except Exception:
            logging.exception("не удалось сохранить %s", self.path)
