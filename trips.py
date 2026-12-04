"""Поездки: город или маршрут из нескольких городов с датами → прогноз на каждый день и напоминание накануне.

Без Telegram: разбор ввода («Львов 20.12–25.12», «Киев 20–22.12; Львов 22.12–25.12»), хранилище trips.json,
текст прогноза по дням и что взять с собой. Даты — по Киеву (dates.LOCAL_TZ), как в /date.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from advice import LAYERS, SNOW_CODES
from dates import FORECAST_AHEAD, parse_date
from i18n import N_, _, wd
from weather import Place, describe

TRIP_LIMIT = 5        # поездок у пользователя
MAX_LEGS = 5          # городов в маршруте
MAX_DAYS = 30         # дней в поездке
MAX_AHEAD = 366       # насколько вперёд можно запланировать
REMIND_HOUR = 18      # напоминание накануне в 18:00 по Киеву…
REMIND_UNTIL = 23     # …но не позже 23:00 (тихие часы)

BAD_DATES = N_("Не понял даты. Примеры: <code>Львов 20.12–25.12</code>, <code>Львов 20–25.12</code>, "
               "<code>Одесса завтра</code>, <code>Киев 20.12 на 3 дня</code>, маршрут — через «;»: "
               "<code>Киев 20.12–22.12; Львов 22.12–25.12</code>")
PAST = N_("Эти даты уже прошли — укажите будущие")
TOO_LONG = N_("Слишком длинная поездка: не больше {n} дней")
TOO_FAR = N_("Так далеко вперёд не загадываю: не дальше чем через год")
TOO_MANY_LEGS = N_("В маршруте может быть не больше {n} городов")
NO_CITY = N_("В маршруте у каждого города должны быть свои даты: <code>Киев 20.12–22.12; Львов 22.12–25.12</code>")

_DAY = r"(\d{1,2})[./](\d{1,2})(?:[./](\d{4}|\d{2}))?"
_WORD = r"[a-zа-яёіїєґ']+"
_SEP = r"\s*(?:-|–|—|\.\.|…|по|до|to|till|until)\s*|\s+"
_RANGE_RE = re.compile(rf"^(?:(?:с|з|from)\s+)?({_DAY}|{_WORD})(?:(?:{_SEP})({_DAY}|{_WORD}))?$")
_SHORT_RANGE_RE = re.compile(r"^(?:(?:с|з|from)\s+)?(\d{1,2})\s*(?:-|–|—|по|до)\s*" + _DAY + "$")  # «20–25.12»
_LENGTH_RE = re.compile(rf"^({_DAY}|{_WORD})\s+(?:на\s+)?(\d{{1,2}})\s*"
                        r"(?:дн[а-яі]*|день|сут[а-я]*|days?|d)$")  # «20.12 на 3 дня»
_LEG_SPLIT = re.compile(r"\s*(?:;|\n|→|->|—>|➡️?)\s*")


def _with_year(day: date, explicit: bool, today: date) -> date:
    """Без года дата, которая уже давно прошла, — это следующий год (в декабре «05.01» — январь)."""
    if not explicit and day < today - timedelta(days=MAX_DAYS):
        try:
            return day.replace(year=day.year + 1)
        except ValueError:  # 29.02
            return day
    return day


def _one(text: str, today: date) -> date | None:
    d = parse_date(text, today)
    if d is None:
        return None
    return _with_year(d, bool(re.fullmatch(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", text)), today)


def parse_range(text: str | None, today: date) -> tuple[date, date] | None:
    """«20.12–25.12», «20–25.12», «с 20.12 по 25.12», «завтра», «20.12 на 3 дня» → (начало, конец)."""
    t = re.sub(r"\s+", " ", (text or "").strip().lower())
    if not t:
        return None
    m = _SHORT_RANGE_RE.match(t)
    if m:
        d1, d2, mo, y = m.groups()
        tail = f".{mo}" + (f".{y}" if y else "")
        start, end = _one(d1 + tail, today), _one(d2 + tail, today)
        return (start, end) if start and end and start <= end else None
    m = _LENGTH_RE.match(t)
    if m:
        start, days = _one(m.group(1), today), int(m.group(5))
        return (start, start + timedelta(days=days - 1)) if start and days >= 1 else None
    m = _RANGE_RE.match(t)
    if not m:
        return None
    second = m.group(5)
    start = _one(m.group(1), today)
    if start is None:
        return None
    if second is None:
        return start, start
    end = _one(second, today)
    if end is None:
        return None
    if end < start and not re.fullmatch(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", second):  # «28.12–03.01»
        try:
            end = end.replace(year=end.year + 1)
        except ValueError:
            return None
    return (start, end) if start <= end else None


def _split_leg(text: str, today: date) -> tuple[str, tuple[date, date] | None]:
    """«Львов 20.12–25.12» → ("Львов", (…)); даты в конце или в начале."""
    tokens = text.split()
    for k in range(min(len(tokens), 5), 0, -1):
        r = parse_range(" ".join(tokens[-k:]), today)
        if r:
            return " ".join(tokens[:-k]).strip(" ,"), r
    for k in range(min(len(tokens), 5), 0, -1):
        r = parse_range(" ".join(tokens[:k]), today)
        if r:
            return " ".join(tokens[k:]).strip(" ,"), r
    return text.strip(), None


def parse_trip(text: str | None, today: date) -> tuple[list[tuple[str, date, date]], str | None]:
    """Маршрут → ([(город, начало, конец), …], None) или ([], текст ошибки N_). Город может быть пустым
    (только у одной поездки без маршрута — тогда берётся последнее место)."""
    parts = [p for p in _LEG_SPLIT.split((text or "").strip()) if p.strip()]
    if not parts:
        return [], BAD_DATES
    if len(parts) > MAX_LEGS:
        return [], TOO_MANY_LEGS
    legs = []
    for part in parts:
        name, r = _split_leg(part, today)
        if r is None:
            return [], NO_CITY if len(parts) > 1 else BAD_DATES
        if not name and len(parts) > 1:
            return [], NO_CITY
        legs.append((name, r[0], r[1]))
    legs.sort(key=lambda leg: leg[1])
    start, end = legs[0][1], max(leg[2] for leg in legs)
    if end < today:
        return [], PAST
    if (end - start).days + 1 > MAX_DAYS:
        return [], TOO_LONG
    if start > today + timedelta(days=MAX_AHEAD):
        return [], TOO_FAR
    return legs, None


def error_text(err: str) -> str:
    return _(err, n=MAX_DAYS if err == TOO_LONG else MAX_LEGS)


# ---------- Хранилище ----------

def trip_start(trip: dict) -> date:
    return min(date.fromisoformat(leg["start"]) for leg in trip["legs"])


def trip_end(trip: dict) -> date:
    return max(date.fromisoformat(leg["end"]) for leg in trip["legs"])


def leg_place(leg: dict) -> Place:
    return Place(leg["name"], float(leg["lat"]), float(leg["lon"]))


def short(name: str) -> str:
    return name.split(",")[0].strip() or name


def fmt_range(start: date, end: date) -> str:
    return f"{start:%d.%m}" if start == end else f"{start:%d.%m}–{end:%d.%m}"


def title(trip: dict) -> str:
    """«Киев → Львов, 20.12–25.12» (без HTML)."""
    names = []
    for leg in trip["legs"]:
        n = short(leg["name"])
        if not names or names[-1] != n:
            names.append(n)
    return f"{' → '.join(names)}, {fmt_range(trip_start(trip), trip_end(trip))}"


def remind_due(trip: dict, now: datetime) -> bool:
    """Пора напомнить: накануне начала, с REMIND_HOUR до REMIND_UNTIL по местному (киевскому) времени."""
    return (not trip.get("reminded") and now.date() == trip_start(trip) - timedelta(days=1)
            and REMIND_HOUR <= now.hour < REMIND_UNTIL)


class Trips:
    """user_id → [{id, legs: [{name, lat, lon, start, end}], reminded}] в JSON-файле."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._data: dict[str, list[dict]] = {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self._data = {str(k): [t for t in v if isinstance(t, dict) and t.get("legs") and "id" in t]
                          for k, v in raw.items() if isinstance(v, list)}
        except FileNotFoundError:
            pass
        except Exception:
            logging.exception("не удалось прочитать %s", self.path)

    def _save(self) -> None:
        try:
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            logging.exception("не удалось сохранить %s", self.path)

    def list(self, user_id: int) -> list[dict]:
        return sorted(self._data.get(str(user_id), []), key=trip_start)

    def get(self, user_id: int, trip_id: int) -> dict | None:
        return next((t for t in self._data.get(str(user_id), []) if t["id"] == trip_id), None)

    def add(self, user_id: int, legs: list[tuple[Place, date, date]], now: datetime) -> dict | None:
        """Новая поездка; None, если уже TRIP_LIMIT. Такая же (те же места и даты) — заменяется.
        Если накануне уже вечер или поездка началась, напоминать не нужно — прогноз только что показан."""
        items = self._data.setdefault(str(user_id), [])
        rows = [{"name": p.name, "lat": round(p.lat, 4), "lon": round(p.lon, 4),
                 "start": s.isoformat(), "end": e.isoformat()} for p, s, e in legs]
        key = [(r["lat"], r["lon"], r["start"], r["end"]) for r in rows]
        items[:] = [t for t in items if [(r["lat"], r["lon"], r["start"], r["end"]) for r in t["legs"]] != key]
        if len(items) >= TRIP_LIMIT:
            return None
        trip = {"id": max((t["id"] for t in items), default=0) + 1, "legs": rows}
        start = trip_start(trip)
        trip["reminded"] = now.date() >= start or (now.date() == start - timedelta(days=1)
                                                   and now.hour >= REMIND_HOUR)
        items.append(trip)
        self._save()
        return trip

    def remove(self, user_id: int, trip_id: int) -> dict | None:
        items = self._data.get(str(user_id), [])
        for i, t in enumerate(items):
            if t["id"] == trip_id:
                items.pop(i)
                if not items:
                    self._data.pop(str(user_id), None)
                self._save()
                return t
        return None

    def remove_all(self, user_id: int) -> int:
        n = len(self._data.pop(str(user_id), []))
        if n:
            self._save()
        return n

    def due(self, now: datetime) -> list[tuple[int, dict]]:
        return [(int(uid), t) for uid, items in self._data.items() for t in items if remind_due(t, now)]

    def mark_reminded(self, user_id: int, trip_id: int) -> None:
        trip = self.get(user_id, trip_id)
        if trip:
            trip["reminded"] = True
            self._save()

    def cleanup(self, today: date) -> int:
        """Удалить закончившиеся поездки (последний день — вчера или раньше)."""
        n = 0
        for uid in list(self._data):
            keep = [t for t in self._data[uid] if trip_end(t) >= today]
            n += len(self._data[uid]) - len(keep)
            if keep:
                self._data[uid] = keep
            else:
                del self._data[uid]
        if n:
            self._save()
        return n


# ---------- Прогноз по дням ----------

def fetch_window(trip: dict, today: date) -> list[tuple[int, date, date] | None]:
    """Для каждого города маршрута — какие дни запрашивать (не раньше сегодня, не дальше 16 дней) или None."""
    last = today + timedelta(days=FORECAST_AHEAD)
    out = []
    for i, leg in enumerate(trip["legs"]):
        s, e = max(date.fromisoformat(leg["start"]), today), min(date.fromisoformat(leg["end"]), last)
        out.append((i, s, e) if s <= e else None)
    return out


def _daily(data: dict | None) -> dict[str, dict]:
    """daily Open-Meteo → {"2026-12-20": {code, tmax, tmin, rain, prob, wind, gust, uv}}."""
    d = (data or {}).get("daily") or {}
    keys = {"code": "weather_code", "tmax": "temperature_2m_max", "tmin": "temperature_2m_min",
            "rain": "precipitation_sum", "prob": "precipitation_probability_max", "wind": "wind_speed_10m_max",
            "gust": "wind_gusts_10m_max", "uv": "uv_index_max"}
    out = {}
    for i, t in enumerate(d.get("time") or []):
        out[t] = {k: ((d.get(src) or [])[i] if i < len(d.get(src) or []) else None) for k, src in keys.items()}
    return out


def _t(v: float) -> str:
    r = round(v)
    return f"+{r}" if r > 0 else str(r).replace("-", "−")


def wet(day: dict) -> bool:
    return (day.get("rain") or 0) >= 1 or (day.get("prob") or 0) >= 60


def day_line(day: date, v: dict) -> str:
    """«<b>Пт 20.12</b> 🌧 Дождь, −3…+1°, ☔ 2.1 мм (60%), 💨 порывы 17 м/с»."""
    head = f"<b>{wd(day.weekday())} {day:%d.%m}</b>"
    parts = [describe(v["code"])] if v.get("code") is not None else []
    if v.get("tmin") is not None and v.get("tmax") is not None:
        parts.append(f"{_t(v['tmin'])}…{_t(v['tmax'])}°")
    rain, prob = v.get("rain"), v.get("prob")
    if (rain or 0) >= 0.1 or (prob or 0) >= 30:
        r = f"☔ {rain or 0:.1f} " + _("мм")
        if prob is not None:
            r += f" ({prob}%)"
        parts.append(r)
    if (v.get("gust") or 0) >= 15:
        parts.append(_("💨 порывы {g} м/с", g=round(v["gust"])))
    elif (v.get("wind") or 0) >= 8:
        parts.append(_("💨 ветер {w} м/с", w=round(v["wind"])))
    return f"{head} " + ", ".join(parts) if parts else head + " —"


def packing(days: list[dict]) -> str | None:
    """«🎒 С собой: тёплая куртка и шапка, зонт» по всем дням с прогнозом."""
    days = [v for v in days if v.get("tmin") is not None and v.get("tmax") is not None]
    if not days:
        return None
    coldest = min((v["tmin"] + v["tmax"]) / 2 for v in days)
    items = [_(next((text for limit, text in LAYERS if coldest <= limit), N_("лёгкая одежда, пейте больше воды")))]
    if max(v["tmax"] for v in days) >= 24 and coldest <= 18:
        items.append(_("одежда и на жару"))
    snow = [v for v in days if wet(v) and v.get("code") in SNOW_CODES]
    rainy = [v for v in days if wet(v) and v.get("code") not in SNOW_CODES]
    if rainy:
        items.append(_("зонт (осадки: {n} из {total} дн.)", n=len(rainy), total=len(days)))
    if snow or len(rainy) >= 2:
        items.append(_("непромокаемая обувь"))
    if any((v.get("gust") or 0) >= 15 for v in days):
        items.append(_("одежда от ветра"))
    if any((v.get("uv") or 0) >= 6 for v in days):
        items.append(_("крем от солнца и очки"))
    return _("🎒 С собой: {items}", items=", ".join(items))


def format_trip(trip: dict, forecasts: dict[int, dict | None], today: date) -> str:
    """Прогноз на каждый день поездки. forecasts: номер города → данные Open-Meteo (None — не ответил)."""
    start, end = trip_start(trip), trip_end(trip)
    lines = [_("🧳 <b>Поездка:</b> {title}", title=escape(title(trip)))]
    if start > today:
        n = (start - today).days
        lines.append(_("Завтра в путь!") if n == 1 else _("До начала: {n} дн.", n=n))
    elif end >= today:
        lines.append(_("День {n} из {total}", n=(today - start).days + 1, total=(end - start).days + 1))
    many = len(trip["legs"]) > 1
    shown: dict[date, dict] = {}  # день переезда — у двух городов, в «что взять» считаем один раз
    last = today + timedelta(days=FORECAST_AHEAD)
    for i, leg in enumerate(trip["legs"]):
        s, e = date.fromisoformat(leg["start"]), date.fromisoformat(leg["end"])
        if e < today:
            continue
        lines.append("")
        if many:
            lines.append(f"📍 <b>{escape(short(leg['name']))}</b> · {fmt_range(s, e)}")
        if i in forecasts and forecasts[i] is None:
            lines.append(_("⚠️ Прогноз сейчас не получить, попробуйте «🔄 Обновить» чуть позже"))
            continue
        days = _daily(forecasts.get(i))
        later = []
        d = max(s, today)
        while d <= e:
            v = days.get(d.isoformat())
            if v and v.get("tmax") is not None:
                lines.append(day_line(d, v))
                shown[d] = v
            elif d > last or i not in forecasts:
                later.append(d)
            else:
                lines.append(f"<b>{wd(d.weekday())} {d:%d.%m}</b> " + _("— нет данных"))
            d += timedelta(days=1)
        if later:
            lines.append(_("⏳ {days}: прогноз появится {when}", days=fmt_range(later[0], later[-1]),
                           when=f"{later[0] - timedelta(days=FORECAST_AHEAD):%d.%m}"))
    pack = packing(list(shown.values()))
    if pack:
        lines += ["", pack]
    return "\n".join(lines)
