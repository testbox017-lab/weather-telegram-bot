"""HTTP API для Android-приложения: просмотр, а для устройств с /app full — ещё и изменения.

Включается, только если в .env задан API_PORT; без него бот работает как раньше. Слушает внутри
контейнера, наружу порт публикуется на 127.0.0.1, а в приватную сеть Tailscale его отдаёт `tailscale serve`
(Docker обходит ufw, поэтому полагаться на ufw нельзя). Каждый запрос — с заголовком
`Authorization: Bearer <токен>`; токен выдаёт бот командой /app add (apptokens.py).

Ответы — те же тексты, что в Telegram (HTML, на языке из /settings), и те же графики (PNG в base64),
чтобы бот и приложение не расходились. Все пути — под /api/v1/.

Tailscale Funnel (по желанию): `tailscale funnel` отдаёт /api/v1 в интернет по https — для отдельного приложения
«Погода · Funnel», которому не нужен Tailscale на телефоне. tailscaled ставит на такие запросы заголовок
`Tailscale-Funnel-Request` (подделку снаружи стирает) и пишет настоящий адрес в X-Forwarded-For. Публичные
запросы: без API_FUNNEL_URL в .env — 403 (выключатель), лимит частоты на IP и лимит неверных токенов (429),
токен из QR — только для обмена на постоянный (POST /api/v1/link) и только 10 минут (неиспользованный
через 10 минут не действует и через Tailscale). Токен обычного приложения
(первый запрос пришёл прямо по Tailscale) через Funnel не принимается. API_FUNNEL_ACTIONS=0 — из интернета только просмотр.

Изменения (POST, тело JSON) идут через те же хранилища и функции, что кнопки бота, и только для устройств
уровня "full" (/app full), иначе 403. Каждое изменение дублируется в чат с пометкой «📱 Из приложения» —
так видно, что и когда поменяли с телефона. Ответ: {"ok": true, "message": тот же текст без пометки}.
"""
import asyncio
import base64
import logging
import os
import time
from collections import deque
from datetime import datetime, timezone
from html import escape

from aiohttp import web

import core
import dates
import push
import subs as subs_mod
import trips as trips_mod
from alerts import KINDS
from apptokens import FEED_LIMIT, AppTokens
from i18n import _
from places import NAME_LIMIT, coords_name, name_to_save
from prefs import current_user
from table import format_table
import weather as weather_mod
from weather import Place

VERSION = 1
TOKEN_KEY = web.AppKey("tokens", object)
BOT_KEY = web.AppKey("bot", object)
SEARCH_LIMIT = 10
RECORD_KEY = web.RequestKey("device", dict) if hasattr(web, "RequestKey") else "device"
LIMITER_KEY = web.AppKey("limiter", object)
PROBES_KEY = web.AppKey("probes", dict)
FUNNEL_HEADER = "Tailscale-Funnel-Request"
LINK_PATH = "/api/v1/link"


def port_from_env(env: dict | None = None) -> int | None:
    """API_PORT из .env: число 1–65535, иначе API выключен."""
    raw = ((os.environ if env is None else env).get("API_PORT") or "").strip()
    if not raw.isdigit() or not 0 < int(raw) < 65536:
        return None
    return int(raw)


def funnel_url_from_env(env: dict | None = None) -> str:
    """API_FUNNEL_URL из .env (https-адрес Funnel) или "" — тогда запросы через Funnel не принимаются."""
    url = ((os.environ if env is None else env).get("API_FUNNEL_URL") or "").strip().rstrip("/")
    return url if url.startswith("https://") else ""


def funnel_actions(env: dict | None = None) -> bool:
    """Можно ли менять что-то через Funnel. API_FUNNEL_ACTIONS=0 (false/no/off) — из интернета только просмотр."""
    raw = ((os.environ if env is None else env).get("API_FUNNEL_ACTIONS") or "").strip().lower()
    return raw not in ("0", "false", "no", "off")


def is_public(request: web.Request) -> bool:
    """Запрос пришёл из интернета через Tailscale Funnel (заголовок ставит tailscaled, снаружи его не подделать)."""
    return FUNNEL_HEADER in request.headers


def via(request: web.Request) -> str:
    """"web" — через https tailscaled (Funnel или тот же адрес изнутри tailnet, если на телефоне включён Tailscale:
    X-Forwarded-Host tailscaled ставит и там), "net" — прямо на порт API по Tailscale."""
    return "web" if is_public(request) or "X-Forwarded-Host" in request.headers else "net"


def client_ip(request: web.Request) -> str:
    """Настоящий адрес клиента Funnel: tailscaled перезаписывает X-Forwarded-For. Иначе — адрес соединения."""
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return fwd or request.remote or "?"


class Limiter:
    """Лимиты для публичных запросов (Funnel) по IP: не больше RATE запросов в минуту и не больше BAD неверных
    токенов за BAD_WINDOW секунд (дальше 429, пока окно не освободится). Всё в памяти: перезапуск сбрасывает."""

    RATE, RATE_WINDOW = 120, 60.0
    BAD, BAD_WINDOW = 20, 600.0
    MAX_IPS = 5000  # больше адресов — забываем всё (защита памяти от перебора адресов)

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._hits: dict[str, deque] = {}
        self._bad: dict[str, deque] = {}

    @staticmethod
    def _trim(q: deque, now: float, window: float) -> None:
        while q and now - q[0] >= window:
            q.popleft()

    def _queue(self, table: dict, ip: str) -> deque:
        if ip not in table and len(table) >= self.MAX_IPS:
            table.clear()
        return table.setdefault(ip, deque())

    def allow(self, ip: str) -> bool:
        """Учесть запрос; False — слишком часто."""
        now = self.clock()
        q = self._queue(self._hits, ip)
        self._trim(q, now, self.RATE_WINDOW)
        if len(q) >= self.RATE:
            return False
        q.append(now)
        return True

    def blocked(self, ip: str) -> bool:
        """С этого адреса слишком много неверных токенов? Верный токен проходит и отсюда: иначе приложение
        с отозванным токеном закрыло бы дорогу новому QR."""
        bad = self._bad.get(ip)
        if bad is None:
            return False
        self._trim(bad, self.clock(), self.BAD_WINDOW)
        if not bad:
            del self._bad[ip]
        return len(bad) >= self.BAD

    def failed(self, ip: str) -> None:
        """Неверный токен с этого адреса."""
        self._queue(self._bad, ip).append(self.clock())


def _error(status: int, text: str) -> web.Response:
    return web.json_response({"error": text}, status=status)


def _bearer(request: web.Request) -> str | None:
    head = request.headers.get("Authorization", "")
    return head[7:].strip() if head.lower().startswith("bearer ") else None


@web.middleware
async def auth_middleware(request: web.Request, handler):
    """Токен устройства → пользователь бота; его настройки (язык, модель) действуют на весь запрос.
    Запросы через Funnel: выключатель API_FUNNEL_URL, лимиты по IP, токен из QR — только для обмена."""
    public = is_public(request)
    if public:
        if not funnel_url_from_env():
            return _error(403, "funnel disabled")
        ip = client_ip(request)
        limiter = request.app[LIMITER_KEY]
        if not limiter.allow(ip):
            logging.warning("api: Funnel — лимит запросов для %s", ip)
            return _error(429, "too many requests")
    if request.path == "/api/v1/health":
        return await handler(request)
    tokens = request.app[TOKEN_KEY]
    token = _bearer(request)
    rec = tokens.check(token)
    if rec is not None and AppTokens.qr_expired(rec):
        rec = None  # QR никто не отсканировал за 10 минут — токен не действует и через Tailscale
    if rec is not None and public and "qr_until" in rec and not (
            request.path == LINK_PATH and AppTokens.qr_valid(rec)):
        rec = None  # токен из QR через интернет — только для обмена и недолго
    if rec is None and request.path == LINK_PATH:
        again = tokens.linked(token, client_ip(request))  # ответ на обмен потерялся — телефон повторяет
        if again:
            return web.json_response({"ok": True, "token": again})
    if rec is not None and "qr_until" not in rec and tokens.bind(token, via(request)) == "net" and public:
        rec = None  # токен обычного приложения (Tailscale) из интернета не принимаем
    if rec is None:
        if public:
            if limiter.blocked(ip):
                logging.warning("api: Funnel — много неверных токенов с %s", ip)
                return _error(429, "too many requests")
            limiter.failed(ip)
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
    level = "full" if _can_write(request) else "read"
    return web.json_response({"user": rec["user"], "device": rec["name"], "level": level,
                              "funnel": is_public(request),
                              "lang": p["lang"], "model": p["model"], "api": VERSION,
                              "push": bool(rec.get("fcm")) and push.fcm is not None,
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


async def widget(request: web.Request) -> web.Response:
    """Короткая сводка для виджета на главном экране: место из запроса, иначе первое из «Моих мест»,
    иначе последнее. Без графиков и длинного текста — виджет обновляется раз в 30 минут."""
    uid = _user(request)
    if "lat" in request.query or "lon" in request.query:
        place = _place(request)
    else:
        saved = core.saved.list(uid)
        place = saved[0] if saved else core.last_places.get(uid)
        if place is None:
            return _error(404, "no place")
    data = await core.client.fetch(place, 1)
    cur = data.get("current") or {}
    day = data.get("daily") or {}

    def first(key):
        v = day.get(key) or [None]
        return v[0]

    code = cur.get("weather_code")
    label, emoji = weather_mod.WMO.get(code, (None, "🌡"))
    rnd = (lambda v: round(v) if isinstance(v, (int, float)) else None)
    return web.json_response({
        "place": _place_json(place), "emoji": emoji, "text": _(label) if label else "",
        "temp": rnd(cur.get("temperature_2m")), "feels": rnd(cur.get("apparent_temperature")),
        "min": rnd(first("temperature_2m_min")), "max": rnd(first("temperature_2m_max")),
        "rain": first("precipitation_probability_max"), "wind": rnd(cur.get("wind_speed_10m")),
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


# ---------- Изменения (только устройства /app full) ----------

class Fail(Exception):
    """Отказ с кодом и машинным текстом ошибки (приложение показывает свой перевод)."""

    def __init__(self, status: int, error: str):
        super().__init__(error)
        self.status, self.error = status, error


def _can_write(request: web.Request) -> bool:
    return request[RECORD_KEY].get("level") == "full" and (not is_public(request) or funnel_actions())


def write(handler):
    """POST-обработчик изменений: проверка уровня, разбор JSON, ответ и дубль в Telegram."""
    async def wrapped(request: web.Request) -> web.Response:
        if not _can_write(request):
            return _error(403, "read only")
        try:
            body = await request.json()
        except Exception:
            body = None
        if not isinstance(body, dict):
            return _error(400, "json object required")
        try:
            message, extra = await handler(_user(request), body)
        except Fail as e:
            return _error(e.status, e.error)
        _background(_notify(request, message))  # ответ телефону не ждёт Telegram
        return web.json_response({"ok": True, "message": message, **extra})
    return wrapped


_tasks: set[asyncio.Task] = set()  # ссылки на фоновые задачи, иначе их может собрать GC


def _background(coro) -> None:
    """Сообщения в Telegram — в фоне. Язык и настройки пользователя задача берёт из текущего контекста (копия)."""
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _notify(request: web.Request, message: str) -> None:
    """Дубль изменения в личный чат пользователя: «📱 Из приложения: …»."""
    bot = request.app.get(BOT_KEY)
    if bot is None:
        return
    try:
        await push.send(bot, _user(request), escape(_("📱 Из приложения: {what}", what=message)), "action",
                        key="action")
    except Exception:
        logging.warning("api: не удалось отправить дубль изменения в чат %s", _user(request))


def _body_place(body: dict) -> Place:
    try:
        lat, lon = float(body["lat"]), float(body["lon"])
    except (KeyError, TypeError, ValueError):
        raise Fail(400, "lat and lon required")
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise Fail(400, "lat/lon out of range")
    name = " ".join(str(body.get("name") or "").split())[:NAME_LIMIT] or coords_name(lat, lon)
    return Place(name, lat, lon)


def _body_id(body: dict) -> int:
    try:
        return int(body["id"])
    except (KeyError, TypeError, ValueError):
        raise Fail(400, "id required")


PROBE_EVERY = 5.0     # проверка push из приложения — не чаще раза в столько секунд на телефон
PROBE_DELAY_MAX = 60  # отложенная проверка (успеть заблокировать телефон), с


async def _pause(seconds: float) -> None:
    await asyncio.sleep(seconds)


async def push_test(request: web.Request) -> web.Response:
    """«Проверить push» в приложении: пробный push только на этот телефон (любой уровень доступа).
    id — метка проверки: телефон по ней считает, за сколько push дошёл; delay — через сколько секунд слать."""
    try:
        body = await request.json()
        probe, delay = str(body["id"]), int(body.get("delay") or 0)
    except Exception:
        return _error(400, "id required")
    if not 1 <= len(probe) <= 64 or not 0 <= delay <= PROBE_DELAY_MAX:
        return _error(400, "id or delay out of range")
    rec = request[RECORD_KEY]
    fcm_token = rec.get("fcm")
    if push.fcm is None or not fcm_token:
        return _error(409, "no push")
    probes, now = request.app[PROBES_KEY], time.monotonic()
    if now - probes.get(fcm_token, -PROBE_EVERY) < PROBE_EVERY:
        return _error(429, "too many requests")
    probes[fcm_token] = now
    text = _("Проверка: push-уведомления от бота работают 👍")

    async def run(delays: tuple = ()) -> int:
        return await push.deliver(rec["user"], "test", text, key="test", silent=False, extra={"probe": probe},
                                  delays=delays, only=fcm_token)

    if delay:
        async def later():
            await _pause(delay)
            await run(push.RETRY_DELAYS)
        task = asyncio.create_task(later())
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
        return web.json_response({"ok": True})
    if await run():
        return web.json_response({"ok": True})
    # Google больше не знает этот телефон — запись о токене уже убрана: пусть пришлёт новый
    return _error(502, "push failed") if rec.get("fcm") else _error(409, "no push")


async def register_push(request: web.Request) -> web.Response:
    """Приложение присылает свой FCM-токен (или null — не присылать push). Можно и телефонам «только просмотр»."""
    try:
        body = await request.json()
    except Exception:
        body = None
    if not isinstance(body, dict) or not (body.get("token") is None or isinstance(body.get("token"), str)):
        return _error(400, "token required")
    request.app[TOKEN_KEY].set_push(_bearer(request), body.get("token"))
    return web.json_response({"ok": True, "enabled": push.fcm is not None})


async def _delete_qr(bot, chat_id: int, message_id: int) -> None:
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:
        logging.warning("api: QR %s:%s не удалось удалить", chat_id, message_id)
    core.app_qr.done(chat_id, message_id)


async def link(request: web.Request) -> web.Response:
    """Приложение сразу после сканирования меняет токен из QR на постоянный: токен из QR перестаёт работать,
    а сообщение с QR в чате удаляется сразу (не ждёт 5 минут). Уже постоянный токен возвращается как есть."""
    result = request.app[TOKEN_KEY].link(_bearer(request), client_ip(request))
    if result is None:
        return _error(401, "unauthorized")
    token, _rec, msg = result
    bot = request.app.get(BOT_KEY)
    if msg and bot is not None:
        _background(_delete_qr(bot, *msg))
    return web.json_response({"ok": True, "token": token})


async def logout(request: web.Request) -> web.Response:
    """Телефон отключается сам (кнопка в приложении): токен отзывается, как /app revoke. Можно с любым уровнем.
    Последний телефон чата — лента больше не нужна. В чат — дубль «📱 Из приложения»."""
    rec = request.app[TOKEN_KEY].revoke_token(_bearer(request))
    if rec is None:
        return _error(401, "unauthorized")
    uid = rec["user"]
    if not request.app[TOKEN_KEY].list(uid):
        core.app_feed.clear(uid)
    _background(_notify(request, _("📴 Устройство «{name}» отключено", name=rec["name"])))
    return web.json_response({"ok": True})


async def feed(request: web.Request) -> web.Response:
    """Лента сообщений, которые бот присылал сам (как в чате): сначала новые. ?before=<id> — более старые,
    ?limit= (по умолчанию и не больше 300). Заголовок — по виду, на языке из /settings."""
    try:
        before = int(request.query["before"]) if "before" in request.query else None
        limit = int(request.query.get("limit") or FEED_LIMIT)
    except ValueError:
        return _error(400, "bad number")
    limit = max(1, min(limit, FEED_LIMIT))
    rows = core.app_feed.list(_user(request), before, limit + 1)
    items = [{**r, "title": _(push.KINDS.get(r["kind"], push.KINDS["alert"]))} for r in rows[:limit]]
    return web.json_response({"items": items, "more": len(rows) > limit})


EVENTS_PAGE = 50
HEAD_LIMIT = 150


def event_item(r: dict) -> dict:
    """Запись ленты для уведомления на ПК: первая строка — заголовок; если она длинная, заголовок — по виду."""
    head, _sep, text = r["text"].strip().partition("\n")
    if not head or len(head) > HEAD_LIMIT:
        head, text = _(push.KINDS.get(r["kind"], push.KINDS["alert"])), r["text"]
    p = r.get("place")
    return {"id": r["id"], "ts": r["sent"], "cat": r["kind"], "head": head, "text": text.strip(),
            "key": "" if r["key"] == r["kind"] else r["key"],  # общий ключ вида — не «то же самое сообщение»
            "silent": bool(r.get("silent")), "open": f"{p['lat']};{p['lon']};{p['name']}" if p else ""}


async def events(request: web.Request) -> web.Response:
    """Лента для приложения на ПК: push у Windows нет, приложение спрашивает само раз в 30 с. Сообщения новее after,
    старые первыми; без after — только номер последнего. after больше последнего (лента начата заново) — reset."""
    uid = _user(request)
    last = core.app_feed.last_id(uid)
    try:
        after = int(request.query["after"]) if "after" in request.query else None
    except ValueError:
        return _error(400, "bad number")
    out = {"events": [], "last": last, "more": False, "reset": after is not None and after > last}
    if after is not None and not out["reset"]:
        rows = core.app_feed.after(uid, after, EVENTS_PAGE + 1)
        out.update(events=[event_item(r) for r in rows[:EVENTS_PAGE]], more=len(rows) > EVENTS_PAGE)
    return web.json_response(out)


async def search(request: web.Request) -> web.Response:
    """Поиск города для «добавить место»: тот же геокодер, что у бота (Open-Meteo + Nominatim)."""
    q = " ".join((request.query.get("q") or "").split())
    if len(q) < 2:
        return _error(400, "query too short")
    found, _obvious = await core.client.find_cities(q)
    return web.json_response({"places": [_place_json(p) for p in found[:SEARCH_LIMIT]]})


@write
async def place_add(uid: int, body: dict):
    place = name_to_save(_body_place(body))
    result = core.saved.add(uid, place)
    if result == "full":
        raise Fail(409, "limit")
    if result == "exists":
        return _("место «{name}» уже есть в «Моих местах»", name=place.name), {"result": result}
    if result == "updated":
        return _("место «{name}» обновлено в «Моих местах»", name=place.name), {"result": result}
    return _("место «{name}» добавлено в «Мои места»", name=place.name), {"result": result}


@write
async def place_rename(uid: int, body: dict):
    from handlers import places as places_handlers

    place = _body_place(body)
    new = " ".join(str(body.get("new_name") or "").split())
    if not new or len(new) > NAME_LIMIT:
        raise Fail(400, "bad name")
    i = core.saved.find(uid, place.lat, place.lon)
    if i is None:
        raise Fail(404, "not found")
    old = core.saved.list(uid)[i].name
    result = core.saved.rename(uid, place.lat, place.lon, new)
    if result == "taken":
        raise Fail(409, "name taken")
    places_handlers.rename_everywhere(uid, place.lat, place.lon, new)
    return _("«{old}» переименовано в «{new}»", old=old, new=new), {}


@write
async def place_delete(uid: int, body: dict):
    place = _body_place(body)
    i = core.saved.find(uid, place.lat, place.lon)
    removed = None if i is None else core.saved.remove(uid, i)
    if removed is None:
        raise Fail(404, "not found")
    return _("место «{name}» удалено из «Моих мест»", name=removed.name), {}


@write
async def alert_add(uid: int, body: dict):
    place = _body_place(body)
    a = core.alerts.add(uid, place)
    if a is None:
        raise Fail(409, "limit")
    return _("предупреждения для «{name}» включены", name=a.get("name", place.name)), {"id": a["id"]}


@write
async def alert_toggle(uid: int, body: dict):
    kind = str(body.get("kind") or "")
    if kind not in KINDS:
        raise Fail(400, "bad kind")
    a = core.alerts.toggle(uid, _body_id(body), kind)
    if a is None:
        raise Fail(404, "not found")
    on = kind in (a.get("kinds") or [])
    text = (_("«{kind}» для «{name}» включено", kind=_(KINDS[kind]), name=a.get("name", "")) if on
            else _("«{kind}» для «{name}» выключено", kind=_(KINDS[kind]), name=a.get("name", "")))
    return text, {"on": on}


@write
async def alert_delete(uid: int, body: dict):
    a = core.alerts.remove(uid, _body_id(body))
    if a is None:
        raise Fail(404, "not found")
    return _("предупреждения для «{name}» выключены", name=a.get("name", "")), {}


@write
async def sub_add(uid: int, body: dict):
    place = _body_place(body)
    sched = subs_mod.parse_schedule(str(body.get("schedule") or ""))
    if not sched:
        raise Fail(400, "bad schedule")
    cond = None
    if str(body.get("condition") or "").strip():
        cond = subs_mod.parse_condition(str(body["condition"]))
        if cond is None:
            raise Fail(400, "bad condition")
    try:
        tz = await core.client.timezone(place)
    except Exception:
        logging.exception("api: timezone error")
        raise Fail(502, "timezone unavailable")
    sub = core.subs.add(uid, place, sched, tz, datetime.now(timezone.utc), short=bool(body.get("short")), cond=cond)
    if sub is None:
        raise Fail(409, "limit")
    what = subs_mod.describe(sched)
    if cond:
        what += ", " + subs_mod.describe_cond(cond)
    return _("рассылка включена: {name} — {what}", name=place.name, what=what), {"id": sub["id"]}


@write
async def sub_short(uid: int, body: dict):
    s = core.subs.toggle_short(uid, _body_id(body))
    if s is None:
        raise Fail(404, "not found")
    text = (_("рассылка «{name}»: краткая сводка", name=s.get("name", "")) if s.get("short")
            else _("рассылка «{name}»: полная сводка", name=s.get("name", "")))
    return text, {"short": bool(s.get("short"))}


@write
async def sub_delete(uid: int, body: dict):
    s = core.subs.remove(uid, _body_id(body))
    if s is None:
        raise Fail(404, "not found")
    return _("рассылка «{name}» отключена", name=s.get("name", "")), {}


def build_app(tokens, bot=None) -> web.Application:
    """bot — для дублей изменений в Telegram (в тестах можно не передавать)."""
    app = web.Application(middlewares=[auth_middleware], client_max_size=64 * 1024)
    app[TOKEN_KEY] = tokens
    app[BOT_KEY] = bot
    app[LIMITER_KEY] = Limiter()
    app[PROBES_KEY] = {}
    app.router.add_get("/api/v1/health", health)
    app.router.add_get("/api/v1/me", me)
    app.router.add_get("/api/v1/places", places)
    app.router.add_get("/api/v1/weather", weather)
    app.router.add_get("/api/v1/table", table)
    app.router.add_get("/api/v1/widget", widget)
    app.router.add_get("/api/v1/alerts", alerts)
    app.router.add_get("/api/v1/subs", subscriptions)
    app.router.add_get("/api/v1/trips", trips)
    app.router.add_get("/api/v1/search", search)
    app.router.add_get("/api/v1/feed", feed)
    app.router.add_get("/api/v1/events", events)
    app.router.add_post("/api/v1/push", register_push)
    app.router.add_post("/api/v1/push/test", push_test)
    app.router.add_post("/api/v1/logout", logout)
    app.router.add_post(LINK_PATH, link)
    app.router.add_post("/api/v1/places", place_add)
    app.router.add_post("/api/v1/places/rename", place_rename)
    app.router.add_post("/api/v1/places/delete", place_delete)
    app.router.add_post("/api/v1/alerts", alert_add)
    app.router.add_post("/api/v1/alerts/toggle", alert_toggle)
    app.router.add_post("/api/v1/alerts/delete", alert_delete)
    app.router.add_post("/api/v1/subs", sub_add)
    app.router.add_post("/api/v1/subs/short", sub_short)
    app.router.add_post("/api/v1/subs/delete", sub_delete)
    return app


async def serve(tokens, port: int, host: str = "0.0.0.0", bot=None) -> None:
    """Запустить API и держать до отмены задачи (вызывается из bot.main)."""
    runner = web.AppRunner(build_app(tokens, bot), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, host, port)
    await site.start()
    logging.info("API для приложения слушает порт %s", port)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()
