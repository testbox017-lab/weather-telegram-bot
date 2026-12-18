"""HTTP API для Android-приложения (пока только чтение).

Включается, только если в .env задан API_PORT; без него бот работает как раньше. Слушает внутри
контейнера, наружу порт публикуется на 127.0.0.1, а в приватную сеть Tailscale его отдаёт `tailscale serve`
(Docker обходит ufw, поэтому полагаться на ufw нельзя). Каждый запрос — с заголовком
`Authorization: Bearer <токен>`; токен выдаёт бот командой /app add (apptokens.py).

Ответы — те же тексты, что в Telegram (HTML, на языке из /settings), и те же графики (PNG в base64),
чтобы бот и приложение не расходились. Все пути — под /api/v1/.
"""
import asyncio
import base64
import logging
import os
from datetime import datetime, timezone
from html import escape

from aiohttp import web

import core
import dates
import subs as subs_mod
import trips as trips_mod
from alerts import KINDS
from i18n import _
from prefs import current_user
from table import format_table
from weather import Place

VERSION = 1
TOKEN_KEY = web.AppKey("tokens", object)
RECORD_KEY = web.RequestKey("device", dict) if hasattr(web, "RequestKey") else "device"


def port_from_env(env: dict | None = None) -> int | None:
    """API_PORT из .env: число 1–65535, иначе API выключен."""
    raw = ((os.environ if env is None else env).get("API_PORT") or "").strip()
    if not raw.isdigit() or not 0 < int(raw) < 65536:
        return None
    return int(raw)


def _error(status: int, text: str) -> web.Response:
    return web.json_response({"error": text}, status=status)


def _bearer(request: web.Request) -> str | None:
    head = request.headers.get("Authorization", "")
    return head[7:].strip() if head.lower().startswith("bearer ") else None


@web.middleware
async def auth_middleware(request: web.Request, handler):
    """Токен устройства → пользователь бота; его настройки (язык, модель) действуют на весь запрос."""
    if request.path == "/api/v1/health":
        return await handler(request)
    tokens = request.app[TOKEN_KEY]
    token = _bearer(request)
    rec = tokens.check(token)
    if rec is None:
        return _error(401, "unauthorized")
    tokens.touch(token)
    request[RECORD_KEY] = rec
    ctx = current_user.set(rec["user"])
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception:
        logging.exception("api: ошибка в %s", request.path)
        return _error(500, "internal error")
    finally:
        current_user.reset(ctx)


def _user(request: web.Request) -> int:
    return request[RECORD_KEY]["user"]


def _place_json(p: Place, **extra) -> dict:
    return {"name": p.name, "lat": round(p.lat, 4), "lon": round(p.lon, 4), **extra}


def _coords(request: web.Request) -> tuple[float, float]:
    """lat и lon из запроса; неверные — 400."""
    try:
        lat, lon = float(request.query["lat"]), float(request.query["lon"])
    except (KeyError, ValueError):
        raise web.HTTPBadRequest(text='{"error": "lat and lon required"}', content_type="application/json")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise web.HTTPBadRequest(text='{"error": "lat/lon out of range"}', content_type="application/json")
    return lat, lon


def _place(request: web.Request) -> Place:
    """Точка из запроса с названием, как его показал бы бот («Мои места», недавние, рассылки…)."""
    lat, lon = _coords(request)
    return Place(core.place_name(_user(request), lat, lon), lat, lon)


async def health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "api": VERSION})


async def me(request: web.Request) -> web.Response:
    rec = request[RECORD_KEY]
    p = core.prefs.get(rec["user"])
    return web.json_response({"user": rec["user"], "device": rec["name"], "level": rec.get("level", "read"),
                              "lang": p["lang"], "model": p["model"], "api": VERSION,
                              "version": os.getenv("GIT_COMMIT", "unknown")})


async def places(request: web.Request) -> web.Response:
    uid = _user(request)
    saved = [_place_json(p, custom=core.saved.is_custom(uid, p.lat, p.lon)) for p in core.saved.list(uid)]
    last = core.last_places.get(uid)
    recent = [_place_json(p) for p in core.last_places.recent(uid)]
    return web.json_response({"places": saved, "last": _place_json(last) if last else None, "recent": recent})


async def weather(request: web.Request) -> web.Response:
    """Сводка как в Telegram: HTML-текст + графики. days=1 (сегодня) или 7; charts=0 — без картинок."""
    place = _place(request)
    days = 7 if request.query.get("days") == "7" else 1
    data, text, pngs, short = await core.build_weather(place, days)
    with_charts = request.query.get("charts", "1") != "0"
    charts = [base64.b64encode(png).decode("ascii") for png in (pngs or [])] if with_charts else []
    cur = data.get("current") or {}
    return web.json_response({
        "place": _place_json(place), "days": days, "text": text, "short": short, "charts": charts,
        "current": {k: cur.get(k) for k in ("time", "temperature_2m", "apparent_temperature", "weather_code",
                                            "wind_speed_10m", "wind_gusts_10m", "relative_humidity_2m",
                                            "precipitation", "is_day") if k in cur},
        "timezone": data.get("timezone"),
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })


async def table(request: web.Request) -> web.Response:
    """Таблица на 3 дня (утро/день/вечер/ночь) — тот же <pre>-текст, что /table."""
    place = _place(request)
    data = await core.client.fetch(place, 4)  # ночь третьего дня — уже четвёртые сутки
    return web.json_response({"place": _place_json(place), "text": format_table(escape(place.name), data)})


async def alerts(request: web.Request) -> web.Response:
    rows = []
    for a in core.alerts.list(_user(request)):
        on = set(a.get("kinds") or [])
        rows.append({"id": a["id"], "name": a.get("name", ""), "lat": a["lat"], "lon": a["lon"],
                     "kinds": [{"code": k, "label": _(label), "on": k in on} for k, label in KINDS.items()]})
    return web.json_response({"alerts": rows})


async def subscriptions(request: web.Request) -> web.Response:
    rows = []
    for s in core.subs.list(_user(request)):
        rows.append({"id": s["id"], "name": s.get("name", ""), "lat": s["lat"], "lon": s["lon"],
                     "schedule": subs_mod.describe(s["sched"]), "short": bool(s.get("short")),
                     "condition": subs_mod.describe_cond(s.get("cond")) if s.get("cond") else None,
                     "next": s.get("next")})
    return web.json_response({"subs": rows})


async def trips(request: web.Request) -> web.Response:
    rows = [{"id": t["id"], "title": trips_mod.title(t), "legs": t["legs"],
             "start": trips_mod.trip_start(t).isoformat(), "end": trips_mod.trip_end(t).isoformat()}
            for t in core.trips.list(_user(request))]
    return web.json_response({"trips": rows, "today": dates.today().isoformat()})


def build_app(tokens) -> web.Application:
    app = web.Application(middlewares=[auth_middleware], client_max_size=64 * 1024)
    app[TOKEN_KEY] = tokens
    app.router.add_get("/api/v1/health", health)
    app.router.add_get("/api/v1/me", me)
    app.router.add_get("/api/v1/places", places)
    app.router.add_get("/api/v1/weather", weather)
    app.router.add_get("/api/v1/table", table)
    app.router.add_get("/api/v1/alerts", alerts)
    app.router.add_get("/api/v1/subs", subscriptions)
    app.router.add_get("/api/v1/trips", trips)
    return app


async def serve(tokens, port: int, host: str = "0.0.0.0") -> None:
    """Запустить API и держать до отмены задачи (вызывается из bot.main)."""
    runner = web.AppRunner(build_app(tokens), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    logging.info("API для приложения слушает порт %s", port)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
