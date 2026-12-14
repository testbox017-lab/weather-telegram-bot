"""Графики погоды (PNG в память) на matplotlib."""
import functools
import io
import threading
from datetime import datetime

import matplotlib

matplotlib.use("Agg")  # без окон, только рендер в файл
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

from i18n import N_, _, wd  # noqa: E402

TEMP = "#e8590c"
TEMP_MIN = "#1c7ed6"
RAIN = "#74c0fc"


# pyplot хранит фигуры в общем состоянии и не рассчитан на потоки, а графики рисуются через
# asyncio.to_thread — рассылка и ответ пользователю могут попасть в одно время. Рисуем по одному.
_lock = threading.RLock()


def _locked(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with _lock:
            return func(*args, **kwargs)
    return wrapper


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    return buf.getvalue()


def _style(ax, title: str):
    ax.set_title(title, fontsize=13, loc="left", pad=10)
    ax.grid(axis="y", alpha=0.3)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def _next_hours(data: dict, hours: int):
    """Срез почасовых рядов, начиная с текущего часа: (времена, slice)."""
    times = [datetime.fromisoformat(t) for t in data["hourly"]["time"]]
    if "current" not in data:  # данные за выбранную дату — весь день с 00:00
        return times[:hours], slice(0, hours)
    now = datetime.fromisoformat(data["current"]["time"]).replace(minute=0)
    start = next((i for i, t in enumerate(times) if t >= now), 0)
    sl = slice(start, start + hours)
    return times[sl], sl


@_locked
def hourly_chart(name: str, data: dict, hours: int = 24, title: str | None = None) -> bytes:
    """Температура (линия) и осадки (столбики): вероятность, %, или (в архиве) количество, мм."""
    h = data["hourly"]
    t, sl = _next_hours(data, hours)
    pairs = [(x, v) for x, v in zip(t, h["temperature_2m"][sl]) if v is not None]
    if not pairs:
        raise ValueError("нет почасовой температуры")
    probs = h.get("precipitation_probability")
    use_prob = bool(probs) and any(p is not None for p in probs[sl])
    rain = [p or 0 for p in (probs if use_prob else h.get("precipitation") or [0] * len(h["time"]))[sl]]

    fig, ax = plt.subplots(figsize=(9, 4.2))
    ax2 = ax.twinx()
    ax2.bar(t, rain, width=1 / 26, color=RAIN, alpha=0.45)
    if use_prob:
        ax2.set_ylim(0, 100)
        ax2.set_ylabel(_("Вероятность осадков, %"), color="#4dabf7")
    else:
        ax2.set_ylim(0, max(max(rain, default=0) * 2.5, 2))
        ax2.set_ylabel(_("Осадки, мм"), color="#4dabf7")
    t, temp = [x for x, _ in pairs], [v for _, v in pairs]
    ax2.spines["top"].set_visible(False)
    ax.set_zorder(ax2.get_zorder() + 1)
    ax.patch.set_visible(False)

    ax.plot(t, temp, color=TEMP, lw=2.5, marker="o", ms=3.5)
    for i in range(0, len(t), 3):
        ax.annotate(f"{round(temp[i])}°", (t[i], temp[i]), textcoords="offset points",
                    xytext=(0, 8), ha="center", fontsize=9, color=TEMP)
    lo, hi = min(temp), max(temp)
    ax.set_ylim(lo - 2, hi + 3)
    ax.set_ylabel(_("Температура, °C"), color=TEMP)
    ax.xaxis.set_major_locator(mdates.HourLocator(interval=3))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    _style(ax, title or _("{name}: ближайшие {n} ч", name=name, n=hours))
    return _png(fig)


@_locked
def daily_chart(name: str, data: dict, days: int = 7) -> bytes:
    """Мин/макс температура по дням (полоса между ними) и сумма осадков."""
    d = data["daily"]
    dates = [datetime.fromisoformat(x) for x in d["time"][:days]]
    tmax, tmin = d["temperature_2m_max"][:days], d["temperature_2m_min"][:days]
    rain = [x or 0 for x in d.get("precipitation_sum", [0] * days)[:days]]
    labels = [f"{wd(x.weekday())}\n{x:%d.%m}" for x in dates]
    xs = range(len(dates))

    fig, ax = plt.subplots(figsize=(9, 4.2))
    ax2 = ax.twinx()
    ax2.bar(xs, rain, width=0.5, color=RAIN, alpha=0.45)
    ax2.set_ylim(0, max(max(rain) * 2.5, 5))
    ax2.set_ylabel(_("Осадки, мм"), color="#4dabf7")
    ax2.spines["top"].set_visible(False)
    ax.set_zorder(ax2.get_zorder() + 1)
    ax.patch.set_visible(False)

    ax.fill_between(xs, tmin, tmax, color=TEMP, alpha=0.12)
    ax.plot(xs, tmax, color=TEMP, lw=2.5, marker="o", label=_("Днём (макс.)"))
    ax.plot(xs, tmin, color=TEMP_MIN, lw=2.5, marker="o", label=_("Ночью (мин.)"))
    for i in xs:
        ax.annotate(f"{round(tmax[i])}°", (i, tmax[i]), textcoords="offset points",
                    xytext=(0, 8), ha="center", fontsize=9, color=TEMP)
        ax.annotate(f"{round(tmin[i])}°", (i, tmin[i]), textcoords="offset points",
                    xytext=(0, -15), ha="center", fontsize=9, color=TEMP_MIN)
    ax.set_ylim(min(tmin) - 4, max(tmax) + 4)
    ax.set_xticks(list(xs), labels)
    ax.set_ylabel(_("Температура, °C"))
    ax.legend(loc="upper left", frameon=False, fontsize=9, ncol=2)
    _style(ax, _("{name}: прогноз на {n} дн.", name=name, n=len(dates)))
    return _png(fig)


WIND = "#2f9e44"
GUST = "#868e96"
HUM = "#1971c2"
COMPASS = [N_("С"), N_("СВ"), N_("В"), N_("ЮВ"), N_("Ю"), N_("ЮЗ"), N_("З"), N_("СЗ")]


def compass(deg: float) -> str:
    """Направление, ОТКУДА дует ветер: 0° = северный."""
    return _(COMPASS[round(deg / 45) % 8])


def _clean(xs):
    return [0 if x is None else x for x in xs]


@_locked
def wind_humidity_chart(name: str, data: dict, days: int = 1, hours: int = 24,
                        title: str | None = None) -> bytes:
    """Две панели: ветер (скорость, порывы, стрелки направления) и влажность.

    days == 1 — почасово на ближайшие сутки, иначе — по дням.
    """
    if days <= 1:
        h = data["hourly"]
        xs, sl = _next_hours(data, hours)
        speed, gust = _clean(h["wind_speed_10m"][sl]), _clean(h["wind_gusts_10m"][sl])
        direction = _clean(h["wind_direction_10m"][sl])
        hum = _clean(h["relative_humidity_2m"][sl])
        hum_lo = hum_hi = None
        step, labels = 3, None
        title = title or _("{name}: ветер и влажность, {n} ч", name=name, n=hours)
    else:
        d = data["daily"]
        dates = [datetime.fromisoformat(x) for x in d["time"][:days]]
        xs = list(range(len(dates)))
        speed = _clean(d["wind_speed_10m_max"][:days])
        gust = _clean(d["wind_gusts_10m_max"][:days])
        direction = _clean(d["wind_direction_10m_dominant"][:days])
        hum = _clean(d["relative_humidity_2m_mean"][:days])
        hum_lo = _clean(d.get("relative_humidity_2m_min", hum)[:days])
        hum_hi = _clean(d.get("relative_humidity_2m_max", hum)[:days])
        step = 1
        labels = [f"{wd(x.weekday())}\n{x:%d.%m}" for x in dates]
        title = title or _("{name}: ветер и влажность на {n} дн.", name=name, n=len(dates))

    fig, (aw, ah) = plt.subplots(2, 1, figsize=(9, 6), sharex=True,
                                 gridspec_kw={"height_ratios": [3, 2], "hspace": 0.12})

    # --- ветер
    top = max(max(gust), max(speed), 1) * 1.6
    aw.fill_between(xs, speed, gust, color=GUST, alpha=0.12)
    aw.plot(xs, gust, color=GUST, lw=1.5, ls="--", label=_("Порывы"))
    aw.plot(xs, speed, color=WIND, lw=2.5, marker="o", ms=3.5 if days <= 1 else 6,
            label=_("Ветер (макс.)") if days > 1 else _("Ветер"))
    aw.set_ylim(0, top)
    aw.set_ylabel(_("Ветер, м/с"), color=WIND)
    row = top * 0.86
    for i in range(0, len(xs), step):
        # стрелка показывает, КУДА дует ветер (метео-направление + 180°)
        # «→» смотрит на восток (0°); азимут b соответствует повороту 90 - b
        aw.text(xs[i], row, "→", rotation=90 - (direction[i] + 180), rotation_mode="anchor",
                ha="center", va="center", fontsize=17, color="#495057")
        aw.annotate(f"{compass(direction[i])}\n{round(speed[i])}", (xs[i], row),
                    textcoords="offset points", xytext=(0, -32), ha="center",
                    fontsize=8, color="#495057")
    aw.legend(loc="upper left", frameon=False, fontsize=9, ncol=2, bbox_to_anchor=(0, 1.02))
    _style(aw, title)

    # --- влажность
    if hum_lo is not None:
        ah.fill_between(xs, hum_lo, hum_hi, color=HUM, alpha=0.12, label=_("Мин–макс"))
    else:
        ah.fill_between(xs, 0, hum, color=HUM, alpha=0.10)
    ah.plot(xs, hum, color=HUM, lw=2.5, marker="o", ms=3.5 if days <= 1 else 6,
            label=_("Средняя") if days > 1 else None)
    for i in range(0, len(xs), step):
        ah.annotate(f"{round(hum[i])}%", (xs[i], hum[i]), textcoords="offset points",
                    xytext=(0, 7), ha="center", fontsize=8, color=HUM)
    ah.set_ylim(0, 112)
    ah.set_yticks([0, 25, 50, 75, 100])
    ah.set_ylabel(_("Влажность, %"), color=HUM)
    if hum_lo is not None:
        ah.legend(loc="lower left", frameon=False, fontsize=9, ncol=2)
    ah.grid(axis="y", alpha=0.3)
    for side in ("top", "right"):
        ah.spines[side].set_visible(False)

    if labels:
        ah.set_xticks(xs, labels)
    else:
        ah.xaxis.set_major_locator(mdates.HourLocator(interval=3))
        ah.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    return _png(fig)


COMPARE_COLORS = ["#e8590c", "#1c7ed6", "#2f9e44", "#ae3ec9", "#f08c00", "#0c8599", "#c2255c", "#5f3dc4",
                  "#495057", "#66a80f"]


@_locked
def compare_chart(series: list[tuple[str, list[str], list, list]], days: int = 7) -> bytes:
    """Несколько мест на одних осях: [(название, даты ISO, макс., мин.)] — сплошная линия днём,
    пунктир той же краской ночью."""
    fig, ax = plt.subplots(figsize=(9, 4.6))
    labels = []
    for k, (name, times, tmax, tmin) in enumerate(series):
        color = COMPARE_COLORS[k % len(COMPARE_COLORS)]
        xs = list(range(min(days, len(times))))
        hi, lo = _clean(tmax[:len(xs)]), _clean(tmin[:len(xs)])
        ax.plot(xs, hi, color=color, lw=2.3, marker="o", ms=4, label=name)
        ax.plot(xs, lo, color=color, lw=1.4, ls="--", alpha=0.8)
        if len(times) > len(labels):
            labels = [f"{wd(datetime.fromisoformat(t).weekday())}\n{datetime.fromisoformat(t):%d.%m}"
                      for t in times[:len(xs)]]
    ax.set_xticks(list(range(len(labels))), labels)
    ax.set_ylabel(_("Температура, °C"))
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False, fontsize=9)
    _style(ax, _("Мои места: днём (линия) и ночью (пунктир)"))
    return _png(fig)


MODEL_COLORS = {"ecmwf_ifs025": "#e8590c", "icon_seamless": "#1c7ed6", "gfs_seamless": "#2f9e44", "owm": "#ae3ec9"}


@_locked
def models_chart(name: str, data: dict, models: list[str], labels: dict[str, str]) -> bytes:
    """Почасовая температура каждой модели (линии) и общий разброс (заливка), под ней — осадки по дням."""
    hourly, daily = data.get("hourly") or {}, data.get("daily") or {}
    times = [datetime.fromisoformat(t) for t in hourly.get("time") or []]
    if not times:
        raise ValueError("нет почасовых данных")
    fig, (ax, ar) = plt.subplots(2, 1, figsize=(9, 6), height_ratios=[3, 1.3], sharex=False)
    cols = {m: hourly.get(f"temperature_2m_{m}") or [] for m in models}
    lo, hi, xs = [], [], []
    for i, t in enumerate(times):
        vals = [c[i] for c in cols.values() if i < len(c) and c[i] is not None]
        if len(vals) >= 2:
            xs.append(t), lo.append(min(vals)), hi.append(max(vals))
    if xs:
        ax.fill_between(xs, lo, hi, color="#adb5bd", alpha=0.3, lw=0, label=_("разброс"))
    for m in models:
        pts = [(t, v) for t, v in zip(times, cols[m]) if v is not None]
        if pts:
            ax.plot([p[0] for p in pts], [p[1] for p in pts], color=MODEL_COLORS.get(m, "#495057"), lw=1.6,
                    label=labels.get(m, m))
    ax.set_ylabel(_("Температура, °C"))
    ax.xaxis.set_major_locator(mdates.DayLocator())
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    ax.legend(loc="upper left", bbox_to_anchor=(1.01, 1), frameon=False, fontsize=9)
    _style(ax, _("{name}: прогноз разных моделей", name=name))

    days = [datetime.fromisoformat(t) for t in daily.get("time") or []]
    width = 0.8 / max(len(models), 1)
    for k, m in enumerate(models):
        col = daily.get(f"precipitation_sum_{m}") or []
        pos = [j + (k - (len(models) - 1) / 2) * width for j in range(len(days))]
        ar.bar(pos, [(col[j] if j < len(col) and col[j] is not None else 0) for j in range(len(days))],
               width=width, color=MODEL_COLORS.get(m, "#495057"), alpha=0.75)
    ar.set_xticks(list(range(len(days))), [f"{wd(d.weekday())}\n{d:%d.%m}" for d in days], fontsize=8)
    ar.set_ylabel(_("Осадки, мм"))
    ar.set_ylim(0, max(2, ar.get_ylim()[1]))
    _style(ar, _("Осадки за сутки"))

    fig.tight_layout()
    return _png(fig)
