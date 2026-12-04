"""Режим «Дача»: заморозки на неделю, осадки за прошлую и будущую неделю, почва и совет про полив.

Данные — один запрос Open-Meteo (WeatherClient.fetch_dacha): по дням за PAST_DAYS суток назад и
AHEAD_DAYS вперёд (сегодня — первый из них), по часам — температура и влажность почвы.
Влажность почвы у Open-Meteo — объёмная, м³/м³ (0.30 = 30 % объёма почвы занимает вода).
"""
from datetime import date

from i18n import _, wd

PAST_DAYS = 7
AHEAD_DAYS = 7
DAILY = ["temperature_2m_min", "temperature_2m_max", "precipitation_sum", "precipitation_probability_max",
         "et0_fao_evapotranspiration"]
HOURLY = ["soil_temperature_0cm", "soil_temperature_6cm", "soil_moisture_3_to_9cm", "soil_moisture_9_to_27cm"]

FROST_AIR = 0.0      # заморозок в воздухе: минимум 0° и ниже
LIGHT_FROST = -5.0   # слабее — совет укрыть растения
HARD_FROST = -10.0   # и ниже — «сильный мороз»
FROST_GROUND = 2.0   # при минимуме воздуха до +2° на почве может быть ниже нуля
COLD_SEASON = 5.0    # средний дневной максимум недели ниже — сезон полива закончен
DRY, MOIST, WET = 0.15, 0.25, 0.35  # пороги влажности почвы 3–9 см, м³/м³
RAIN_SOON = 5.0      # мм за 3 дня — полив можно отложить
DEFICIT = 15.0       # мм: испарилось за неделю настолько больше, чем выпало, — почва сохнет
HOT = 28.0


def _deg(t: float) -> str:
    t = round(t)
    return f"+{t}" if t > 0 else ("−" + str(-t) if t < 0 else "0")


def _vals(block: dict, key: str, a: int, b: int | None = None) -> list:
    return (block.get(key) or [])[a:b]


def _total(values: list) -> float:
    return sum(v for v in values if v is not None)


def split(data: dict) -> tuple[dict, dict, int]:
    """(прошлые дни, сегодня и дальше, индекс текущего часа в hourly). Сегодня — по current.time места."""
    d = data.get("daily") or {}
    times = d.get("time") or []
    today = ((data.get("current") or {}).get("time") or "")[:10]
    cut = next((i for i, t in enumerate(times) if t >= today), PAST_DAYS) if today else PAST_DAYS
    past = {k: v[:cut] for k, v in d.items() if isinstance(v, list)}
    ahead = {k: v[cut:] for k, v in d.items() if isinstance(v, list)}
    h = data.get("hourly") or {}
    now = ((data.get("current") or {}).get("time") or "")[:13]
    hour = next((i for i, t in enumerate(h.get("time") or []) if t[:13] >= now), None) if now else None
    return past, ahead, hour


def _day(iso: str) -> str:
    dt = date.fromisoformat(iso)
    return f"{wd(dt.weekday())} {dt:%d.%m}"


def frost_lines(ahead: dict, hourly: dict) -> list[str]:
    """Заморозки в воздухе по дням и «на почве возможны» по температуре поверхности почвы."""
    times, lows = ahead.get("time") or [], ahead.get("temperature_2m_min") or []
    air = [(t, lo) for t, lo in zip(times, lows) if lo is not None and lo <= FROST_AIR]
    lines = []
    if air:
        worst = min(lo for _t, lo in air)
        days = ", ".join(f"{_day(t)} ({_deg(lo)}°)" for t, lo in air)
        lines.append(_("❄️ Заморозки: {days}", days=days)
                     + (_(" — укройте теплолюбивые растения") if worst > LIGHT_FROST
                        else _(" — сильный мороз") if worst <= HARD_FROST else ""))
    # на почве: воздух чуть выше нуля, а поверхность почвы ночью остывает ниже
    soil = hourly.get("soil_temperature_0cm") or []
    htimes = hourly.get("time") or []
    ground = []
    for t, lo in zip(times, lows):
        if lo is None or lo <= FROST_AIR or lo > FROST_GROUND:
            continue
        night = [s for ht, s in zip(htimes, soil) if ht[:10] == t and s is not None]
        if night and min(night) <= 0:
            ground.append(t)
    if ground:
        lines.append(_("🌱 Заморозки на почве возможны: {days}", days=", ".join(_day(t) for t in ground)))
    if not lines:
        lines.append(_("❄️ Заморозков в ближайшие {n} дн. не ожидается", n=len(times) or AHEAD_DAYS))
    return lines


def soil_line(hourly: dict, hour: int | None) -> tuple[str | None, float | None]:
    """(«🌱 Почва: влажность 31 % (влажная), на поверхности +3°, на глубине 6 см +4°», влажность 3–9 см)."""
    if hour is None:
        return None, None

    def at(key):
        vals = hourly.get(key) or []
        return vals[hour] if hour < len(vals) else None

    moist, deep = at("soil_moisture_3_to_9cm"), at("soil_moisture_9_to_27cm")
    t0, t6 = at("soil_temperature_0cm"), at("soil_temperature_6cm")
    parts = []
    if moist is not None:
        if moist < DRY:
            state = _("сухая")
        elif moist < MOIST:
            state = _("в меру влажная")
        elif moist < WET:
            state = _("влажная")
        else:
            state = _("переувлажнена")
        text = _("влажность {p}% ({state})", p=round(moist * 100), state=state)
        if deep is not None:
            text += _(", глубже (9–27 см) {p}%", p=round(deep * 100))
        parts.append(text)
    if t0 is not None:
        parts.append(_("на поверхности {t}°", t=_deg(t0)))
    if t6 is not None:
        parts.append(_("на глубине 6 см {t}°", t=_deg(t6)))
    if not parts:
        return None, moist
    return _("🌱 Почва: {parts}", parts=", ".join(parts)), moist


def watering(past: dict, ahead: dict, moist: float | None) -> str:
    """Совет про полив: холодно → сезон окончен; скоро дождь → не нужен; сухо и испаряется → нужен."""
    highs = [v for v in _vals(ahead, "temperature_2m_max", 0) if v is not None]
    if highs and sum(highs) / len(highs) < COLD_SEASON:
        return _("💧 Полив не нужен: холодно, растения не растут и воду почти не берут")
    rain_soon = _total(_vals(ahead, "precipitation_sum", 0, 3))
    balance = _total(past.get("precipitation_sum") or []) - _total(past.get("et0_fao_evapotranspiration") or [])
    hot = highs and max(highs[:3]) >= HOT
    when = _(" Поливайте рано утром или вечером, не в жару.") if hot else _(" Лучше вечером.")
    if rain_soon >= RAIN_SOON:
        return _("💧 Полив можно отложить: в ближайшие 3 дня ожидается {mm:.0f} мм осадков", mm=rain_soon)
    if moist is not None and moist < DRY:
        return _("💧 Нужен полив: почва сухая.") + when
    if balance <= -DEFICIT and (moist is None or moist < MOIST):
        return _("💧 Нужен полив: за неделю испарилось на {mm:.0f} мм больше, чем выпало.", mm=-balance) + when
    if balance <= -DEFICIT / 2 and (moist is None or moist < WET):
        return _("💧 Скоро понадобится полив: почва подсыхает, проверьте грядки через день-два")
    return _("💧 Полив не нужен: почва достаточно влажная")


def format_dacha(name: str, data: dict) -> str:
    """Сводка «Дача» для места name (уже экранированного)."""
    past, ahead, hour = split(data)
    hourly = data.get("hourly") or {}
    lines = [_("🏡 <b>Дача — {name}</b>", name=name), ""]
    lines += frost_lines(ahead, hourly)
    rain_past = past.get("precipitation_sum") or []
    if rain_past:
        line = _("☔️ Осадки за {n} дн.: {mm:.1f} мм", n=len(rain_past), mm=_total(rain_past))
        et0 = past.get("et0_fao_evapotranspiration") or []
        if et0:
            line += _(", испарилось {mm:.1f} мм", mm=_total(et0))
        lines.append(line)
    rain_ahead = _vals(ahead, "precipitation_sum", 0)
    if rain_ahead:
        line = _("🌧 Прогноз на {n} дн.: {mm:.1f} мм", n=len(rain_ahead), mm=_total(rain_ahead))
        wettest = max(range(len(rain_ahead)), key=lambda i: rain_ahead[i] or 0)
        if (rain_ahead[wettest] or 0) >= 1 and wettest < len(ahead.get("time") or []):
            line += _(", больше всего {day} — {mm:.1f} мм", day=_day(ahead["time"][wettest]),
                      mm=rain_ahead[wettest])
        lines.append(line)
    soil, moist = soil_line(hourly, hour)
    if soil:
        lines.append(soil)
    lines += ["", watering(past, ahead, moist)]
    return "\n".join(lines)
