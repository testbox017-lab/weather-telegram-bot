"""Статистика использования бота для владельца (/stats).

Считается, что нажимали и какие команды писали: по дням (по Киеву), по пользователям и по виду действия.
Сам текст сообщений (названия городов) не сохраняется — только вид: команда, кнопка меню, город текстом,
геолокация, inline-кнопка. Хранится в bot.db, таблица usage (db.py).
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message

import db
from i18n import N_, _, wd

TEXT, LOCATION, VOICE = "text", "location", "voice"
TOP = 8
COMMAND = re.compile(r"^/([A-Za-z0-9_]{1,32})(?:@\w+)?(?:\s|$)")

# inline-кнопки по префиксу callback-данных (см. CLAUDE.md) → группа
CALLBACK_GROUPS = {
    "w": "place", "r": "refresh", "hr": "hourly", "pk": "pick", "fa": "places", "pl": "places",
    "su": "subs", "sb": "subs", "sh": "subs", "st": "subs", "si": "subs", "al": "alerts", "cfg": "settings",
    "rd": "radar", "md": "models", "rv": "review", "aq": "air", "we": "weekend", "tb": "table",
    "c": "date", "d": "date", "pg": "ping", "da": "dacha", "tr": "trips", "mo": "more",
}
NAMES = {
    TEXT: N_("город или координаты текстом"),
    LOCATION: N_("геолокация"),
    VOICE: N_("голосовое"),
    "cb:place": N_("кнопка: погода в месте"),
    "cb:refresh": N_("кнопка: 🔄 обновить"),
    "cb:hourly": N_("кнопка: ⏱ по часам"),
    "cb:pick": N_("кнопка: выбор города"),
    "cb:places": N_("кнопки: мои места"),
    "cb:subs": N_("кнопки: рассылки"),
    "cb:alerts": N_("кнопки: предупреждения"),
    "cb:settings": N_("кнопки: настройки"),
    "cb:radar": N_("кнопка: радар"),
    "cb:models": N_("кнопка: модели"),
    "cb:review": N_("кнопка: итоги недели"),
    "cb:air": N_("кнопка: воздух"),
    "cb:weekend": N_("кнопка: выходные"),
    "cb:table": N_("кнопка: таблица"),
    "cb:date": N_("кнопки: дата и календарь"),
    "cb:ping": N_("кнопка: связь"),
    "cb:dacha": N_("кнопка: дача"),
    "cb:trips": N_("кнопки: поездки"),
    "cb:more": N_("кнопки: ➕ ещё"),
    "cb:other": N_("другие кнопки"),
}


def today() -> date:
    import dates

    return datetime.now(dates.LOCAL_TZ).date()


def kind_of(event) -> str | None:
    """Вид действия для статистики; None — не считать (например, сообщение без текста)."""
    if isinstance(event, CallbackQuery):
        prefix = (event.data or "").split(":", 1)[0]
        return "cb:" + CALLBACK_GROUPS.get(prefix, "other")
    if not isinstance(event, Message):
        return None
    if event.location:
        return LOCATION
    if event.voice:
        return VOICE
    text = (event.text or "").strip()
    if not text:
        return None
    m = COMMAND.match(text)
    if m:
        return "/" + m.group(1).lower()
    import core

    for button in core.MENU_KEYS:
        if text in core.variants(button):
            return "btn:" + button  # русская подпись — ключ перевода
    return TEXT


def kind_name(kind: str) -> str:
    if kind.startswith("btn:"):
        return _(kind[4:])
    if kind.startswith("/"):
        return kind
    return _(NAMES.get(kind, NAMES["cb:other"]))


class Usage:
    """Счётчики (день, пользователь, вид) → сколько раз, в bot.db."""

    def __init__(self, data_dir: Path):
        self.conn = db.connect(db.db_path(data_dir))

    def record(self, user_id: int, kind: str, day: date | None = None) -> None:
        day = day or today()
        with db._lock:
            self.conn.execute(
                "INSERT INTO usage (day, user, kind, n) VALUES (?, ?, ?, 1) "
                "ON CONFLICT (day, user, kind) DO UPDATE SET n = n + 1", (day.isoformat(), str(user_id), kind))

    def _q(self, sql: str, args=()) -> list:
        with db._lock:
            return self.conn.execute(sql, args).fetchall()

    def summary(self, day: date | None = None) -> dict:
        """Цифры для /stats: пользователи и действия за сегодня / 7 / 30 дней / всё время, топы, по дням."""
        day = day or today()
        since = {"today": day, "week": day - timedelta(days=6), "month": day - timedelta(days=29)}
        out: dict = {"users": {}, "actions": {}}
        for name, start in [*since.items(), ("all", date.min)]:
            users, actions = self._q("SELECT count(DISTINCT user), coalesce(sum(n), 0) FROM usage WHERE day >= ?",
                                     (start.isoformat(),))[0]
            out["users"][name], out["actions"][name] = users, actions
        month = since["month"].isoformat()
        out["first"] = (self._q("SELECT min(day) FROM usage")[0][0])
        out["kinds"] = self._q("SELECT kind, sum(n) AS s FROM usage WHERE day >= ? GROUP BY kind "
                               "ORDER BY s DESC, kind LIMIT ?", (month, TOP))
        out["by_user"] = self._q("SELECT user, sum(n) AS s, max(day) FROM usage WHERE day >= ? GROUP BY user "
                                 "ORDER BY s DESC LIMIT ?", (month, TOP))
        rows = dict(self._q("SELECT day, sum(n) FROM usage WHERE day >= ? GROUP BY day", (since["week"].isoformat(),)))
        out["days"] = [(d, rows.get(d.isoformat(), 0)) for d in (since["week"] + timedelta(days=i) for i in range(7))]
        return out


class UsageMiddleware(BaseMiddleware):
    """Считает каждое сообщение и нажатие inline-кнопки. Сбой записи не мешает ответу."""

    def __init__(self, usage_getter):
        self.usage_getter = usage_getter

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user and not user.is_bot:
            try:
                kind = kind_of(event)
                if kind:
                    self.usage_getter().record(user.id, kind)
            except Exception:
                logging.exception("stats: не удалось записать")
        return await handler(event, data)


def _size(n: int) -> str:
    return _("{n} КБ", n=max(1, round(n / 1024))) if n < 1024 * 1024 else _("{n:.1f} МБ", n=n / 1024 / 1024)


def format_stats(s: dict, me: int, stored: dict, api: dict, db_size: int | None) -> str:
    """Текст /stats. stored — сколько записей в хранилищах, api — счётчики кэша клиента погоды."""
    u, a = s["users"], s["actions"]
    lines = [_("📊 <b>Статистика бота</b>")]
    if s.get("first"):
        lines.append(_("Считается с {d:%d.%m.%Y}", d=date.fromisoformat(s["first"])))
    lines += [
        "",
        _("👤 Пользователи: сегодня {t}, за 7 дней {w}, за 30 дней {m}, всего {all}",
          t=u["today"], w=u["week"], m=u["month"], all=u["all"]),
        _("💬 Запросы: сегодня {t}, за 7 дней {w}, за 30 дней {m}, всего {all}",
          t=a["today"], w=a["week"], m=a["month"], all=a["all"]),
    ]
    if any(n for _d, n in s["days"]):
        lines += ["", _("По дням:")]
        top = max(n for _d, n in s["days"]) or 1
        for d, n in s["days"]:
            bar = "▇" * max(1 if n else 0, round(8 * n / top))
            lines.append(f"<code>{wd(d.weekday())} {d:%d.%m}</code> {bar} {n}")
    if s["kinds"]:
        lines += ["", _("Чаще всего за 30 дней:")]
        lines += [f"• {kind_name(k)} — {n}" for k, n in s["kinds"]]
    if s["by_user"]:
        lines += ["", _("Кто пользовался за 30 дней:")]
        for user, n, last in s["by_user"]:
            who = _("{id} (вы)", id=user) if user == str(me) else user
            lines.append(_("• {who} — {n}, последний раз {d:%d.%m}", who=who, n=n, d=date.fromisoformat(last)))
    lines += ["", _("🗂 В базе: мест {places}, рассылок {subs}, мест с предупреждениями {alerts}, поездок {trips}, "
                    "пользователей с настройками {prefs}", **stored)]
    total = api.get("requests", 0) + api.get("hits", 0)
    if total:
        lines.append(_("🌐 Запросы к погодным API с запуска: {net} в сеть, {hits} из кэша ({pct}%), ошибок {err}",
                       net=api.get("requests", 0), hits=api.get("hits", 0),
                       pct=round(100 * api.get("hits", 0) / total), err=api.get("errors", 0)))
    if db_size is not None:
        lines.append(_("💾 Размер базы: {size}", size=_size(db_size)))
    return "\n".join(lines)
