"""Проверка связи (/ping): сервер бота, Telegram, Open-Meteo, рассылки — с замером времени."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from i18n import N_, _

STARTED = datetime.now(timezone.utc)
SLOW_MS = 2000          # дольше — «медленно»
TICK_STALE = 120        # планировщик считается живым, если «тикал» не позже 2 минут назад
last_tick: datetime | None = None   # обновляется планировщиком рассылок


def mark_tick(now: datetime | None = None) -> None:
    global last_tick
    last_tick = now or datetime.now(timezone.utc)


# ---------- Файл-метка для Docker HEALTHCHECK и мониторинга сервера ----------
# Раз в минуту бот пишет в DATA_DIR/heartbeat.json, когда последний раз «тикал» планировщик рассылок
# и отвечает ли Telegram. healthcheck.py читает файл; если метка устарела, Docker помечает контейнер
# unhealthy, и мониторинг сервера присылает алерт.

HEARTBEAT_FILE = "heartbeat.json"
HEARTBEAT_EVERY = 60        # как часто писать метку
HEARTBEAT_STALE = 180       # метка или планировщик старше — бот завис
TELEGRAM_FAIL_LIMIT = 600   # Telegram не отвечает дольше — проблема


def write_heartbeat(path: Path, tick: datetime | None, telegram_ok: bool, telegram_fail_since: float | None,
                    now: float | None = None) -> None:
    data = {"ts": now if now is not None else time.time(),
            "tick": tick.timestamp() if tick else None,
            "telegram_ok": telegram_ok, "telegram_fail_since": telegram_fail_since}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def heartbeat_problem(path: Path, now: float | None = None) -> str | None:
    """None — всё в порядке, иначе описание проблемы (его видно в docker inspect)."""
    now = now if now is not None else time.time()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "нет файла-метки: бот не запустился или не пишет её"
    except (OSError, ValueError) as e:
        return f"файл-метка не читается: {e}"
    ts = data.get("ts") or 0
    if now - ts > HEARTBEAT_STALE:
        return f"метка не обновлялась {int(now - ts)} с: бот завис"
    tick = data.get("tick")
    if tick is None or now - tick > HEARTBEAT_STALE:
        return "планировщик рассылок не отвечает" + (f" {int(now - tick)} с" if tick else "")
    fail = data.get("telegram_fail_since")
    if not data.get("telegram_ok") and fail and now - fail > TELEGRAM_FAIL_LIMIT:
        return f"Telegram не отвечает уже {int((now - fail) // 60)} мин"
    return None


async def heartbeat_loop(bot, path: Path, interval: float = HEARTBEAT_EVERY, once: bool = False) -> None:
    """Раз в interval секунд проверить Telegram (getMe) и записать метку."""
    fail_since: float | None = None
    while True:
        c = await measure("Telegram", lambda: bot.get_me(), timeout=10)
        now = time.time()
        if c.ok:
            fail_since = None
        elif fail_since is None:
            fail_since = now
            logging.warning("heartbeat: Telegram не отвечает: %s", c.detail)
        try:
            write_heartbeat(path, last_tick, c.ok, fail_since, now)
        except OSError:
            logging.exception("heartbeat: не удалось записать метку")
        if once:
            return
        await asyncio.sleep(interval)


@dataclass
class Check:
    name: str
    ok: bool
    ms: int
    detail: str = ""


async def measure(name: str, coro_factory, timeout: float = 5) -> Check:
    """Выполнить проверку с таймаутом и замерить время; ошибки не пробрасываются.

    coro_factory() может вернуть строку — она покажется как подробность (например, HTTP 200).
    """
    t0 = time.perf_counter()
    try:
        detail = await asyncio.wait_for(coro_factory(), timeout)
        return Check(name, True, round((time.perf_counter() - t0) * 1000), detail if isinstance(detail, str) else "")
    except asyncio.TimeoutError:
        return Check(name, False, round(timeout * 1000), N_("нет ответа"))
    except Exception as e:  # noqa: BLE001 — показываем пользователю тип ошибки
        return Check(name, False, round((time.perf_counter() - t0) * 1000), str(e)[:60] or type(e).__name__)


def bot_version(env: dict | None = None, repo: Path | None = None) -> str:
    """Версия: GIT_COMMIT из окружения (Docker), иначе git rev-parse, иначе "dev"."""
    env = os.environ if env is None else env
    commit = (env.get("GIT_COMMIT") or "").strip()
    if commit and commit != "unknown":
        date = (env.get("GIT_DATE") or "").strip()
        return f"{commit} ({date})" if date else commit
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%h (%cd)", "--date=format:%d.%m.%Y"],
                             cwd=repo or Path(__file__).parent, capture_output=True, text=True, timeout=3)
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except Exception:
        pass
    return "dev"


class RateLimiter:
    """Не чаще одного раза в `seconds` для каждого пользователя."""

    def __init__(self, seconds: float = 10):
        self.seconds = seconds
        self._last: dict[int, float] = {}

    def wait_left(self, user_id: int, now: float | None = None) -> float:
        """0 — можно (и время запоминается), иначе сколько секунд подождать."""
        now = time.monotonic() if now is None else now
        prev = self._last.get(user_id)
        if prev is not None and now - prev < self.seconds:
            return self.seconds - (now - prev)
        self._last[user_id] = now
        return 0


def uptime(now: datetime, started: datetime = STARTED) -> str:
    sec = max(0, int((now - started).total_seconds()))
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return _("{d} д {h} ч {m} мин", d=d, h=h, m=m)
    if h:
        return _("{h} ч {m} мин", h=h, m=m)
    return _("{m} мин", m=m) if m else _("{s} с", s=sec)


def _dot(ok: bool) -> str:
    return "🟢" if ok else "🔴"


def format_check(c: Check) -> str:
    if not c.ok:
        return _("🔴 {name}: ошибка — {detail}", name=c.name, detail=escape(_(c.detail)))
    extra = f"{c.detail}, " if c.detail else ""
    slow = _(" — медленно") if c.ms > SLOW_MS else ""
    return _("🟢 {name}: {extra}{ms} мс{slow}", name=c.name, extra=extra, ms=c.ms, slow=slow)


def format_report(checks: list[Check], now: datetime, *, version: str, subs_total: int,
                  next_send: datetime | None, tick: datetime | None, started: datetime = STARTED) -> str:
    sched_ok = tick is not None and (now - tick).total_seconds() < TICK_STALE
    all_ok = all(c.ok for c in checks) and sched_ok
    kyiv = now.astimezone(ZoneInfo("Europe/Kyiv"))
    lines = [
        _("📡 <b>Связь в порядке</b>") if all_ok else _("📡 <b>Есть проблемы со связью</b>"),
        "",
        _("🟢 Сервер бота: работает, аптайм {up}", up=uptime(now, started)),
        _("     время {now:%H:%M:%S} UTC · {kyiv:%H:%M:%S} Киев ({now:%d.%m.%Y})", now=now, kyiv=kyiv),
        *[format_check(c) for c in checks],
    ]
    if sched_ok:
        line = _("🟢 Рассылки: работают, активных {n}", n=subs_total)
        if next_send:
            nk = next_send.astimezone(ZoneInfo("Europe/Kyiv"))
            line += _(", ближайшая {t:%d.%m %H:%M} (Киев)", t=nk)
    else:
        line = _("🔴 Рассылки: планировщик не отвечает (активных {n})", n=subs_total)
    lines += [line, "", _("🏷 Версия бота: {v}", v=version)]

    return "\n".join(lines)
