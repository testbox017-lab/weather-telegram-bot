"""Push-уведомления в Android-приложение через Firebase Cloud Messaging (HTTP v1).

Выключено, пока в .env нет FCM_CREDENTIALS — пути к JSON-ключу сервисного аккаунта Firebase (внутри
контейнера; файл лежит на сервере с правами 600 и монтируется только для чтения). Без ключа бот работает как раньше.

Лента: всё, что бот присылает сам (предупреждения, рассылки, поездки, итоги недели, бэкап, дубли изменений
из приложения), проходит через feed(): сообщение уходит в Telegram как раньше, а копия — push на телефоны этого
чата, у которых приложение прислало свой FCM-токен (POST /api/v1/push). Вид сообщения (kind) приложение
использует для канала уведомлений и фильтра; ночью (тихие часы по Киеву) push приходит без звука.

Каждое такое сообщение ещё и попадает в ленту приложения (core.app_feed, до 300 последних, GET /api/v1/feed) —
и без Firebase. Push несёт номер в ленте и место (если есть): нажатие откроет погоду там.

Сообщения — только data (без notification): уведомление строит само приложение, само оно по push не открывается.
"""
import asyncio
import base64
import json
import logging
import os
import re
import time
from datetime import datetime
from html import unescape

import aiohttp

import core
import dates
from i18n import _, N_

KINDS = {  # вид → заголовок уведомления
    "alert": N_("⚠️ Предупреждение"),
    "sub": N_("🔔 Рассылка"),
    "trip": N_("🧳 Поездка"),
    "report": N_("📊 Отчёт"),
    "backup": N_("💾 Бэкап"),
    "action": N_("📱 Изменение"),
    "test": N_("🔔 Проверка"),
}
QUIET_FROM, QUIET_TO = 23, 7  # тихие часы, как у рассылок и предупреждений
BODY_LIMIT = 3000  # знаков в ленте приложения
PUSH_BYTES = 3800  # data-сообщение FCM — не больше 4096 байт, а русская буква — 2 байта; длиннее Google отклоняет
TOKEN_URL = "https://oauth2.googleapis.com/token"
SEND_URL = "https://fcm.googleapis.com/v1/projects/{project}/messages:send"
SCOPE = "https://www.googleapis.com/auth/firebase.messaging"

_tasks: set[asyncio.Task] = set()  # держим ссылки на фоновые отправки, иначе их может собрать GC


def plain(html: str) -> str:
    """Текст Telegram (HTML) → обычный текст для уведомления."""
    text = re.sub(r"<br\s*/?>", "\n", html or "")
    text = unescape(re.sub(r"<[^>]+>", "", text)).strip()
    return text if len(text) <= BODY_LIMIT else text[:BODY_LIMIT - 1] + "…"


def clip(text: str, limit: int) -> str:
    """Обрезать по байтам UTF-8 (не разрывая букву), в конце — «…»."""
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[:max(0, limit - 3)].decode("utf-8", "ignore") + "…"


def quiet(now: datetime | None = None) -> bool:
    hour = (now or datetime.now(dates.LOCAL_TZ)).astimezone(dates.LOCAL_TZ).hour
    return hour >= QUIET_FROM or hour < QUIET_TO


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


RETRY_DELAYS = (2, 5, 15, 30, 60)  # паузы (с) между повторами, если Google или сеть временно недоступны
EARLY_TTL = 2 * 3600               # столько помним push, ушедший раньше неудачной отправки в Telegram
EARLY_TTL_SUB = 1800               # рассылку повторяют 10 минут, а следующая («каждый час») — уже новая


class Temporary(Exception):
    """Google временно не отвечает (5xx, 429) — стоит повторить."""


def _temporary(status: int) -> bool:
    return status == 429 or status >= 500


class Fcm:
    """Отправка через FCM HTTP v1: JWT сервисного аккаунта → OAuth-токен (кэш ~55 мин) → messages:send."""

    def __init__(self, creds: dict):
        self.creds = creds
        self.project = creds["project_id"]
        self._token: str | None = None
        self._until = 0.0

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Fcm | None":
        path = ((os.environ if env is None else env).get("FCM_CREDENTIALS") or "").strip()
        if not path:
            return None
        try:
            with open(path, encoding="utf-8") as f:
                creds = json.load(f)
            if not {"project_id", "client_email", "private_key"} <= creds.keys():
                raise ValueError("не хватает полей project_id/client_email/private_key")
            return cls(creds)
        except Exception:
            logging.exception("push: не удалось прочитать ключ Firebase %s — push выключен", path)
            return None

    def _assertion(self, now: float) -> str:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import padding

        head = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        claims = _b64(json.dumps({"iss": self.creds["client_email"], "scope": SCOPE, "aud": TOKEN_URL,
                                  "iat": int(now), "exp": int(now) + 3600}).encode())
        key = serialization.load_pem_private_key(self.creds["private_key"].encode(), password=None)
        sig = key.sign(f"{head}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{claims}.{_b64(sig)}"

    async def _access_token(self, session: aiohttp.ClientSession) -> str:
        now = time.time()
        if self._token and now < self._until:
            return self._token
        form = {"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": self._assertion(now)}
        async with session.post(TOKEN_URL, data=form, timeout=aiohttp.ClientTimeout(total=20)) as r:
            if _temporary(r.status):
                raise Temporary(f"OAuth {r.status}")
            body = await r.json(content_type=None)
            if r.status != 200 or "access_token" not in body:
                raise RuntimeError(f"OAuth {r.status}: {body.get('error')}")
        self._token = body["access_token"]
        self._until = now + int(body.get("expires_in", 3600)) - 300
        return self._token

    async def send(self, session: aiohttp.ClientSession, device_token: str, data: dict[str, str]) -> str:
        """Одна попытка: 'ok' | 'gone' (токен устарел — приложение удалено) | 'retry' (Google временно
        не отвечает) | 'error'. Обрыв сети — исключение aiohttp."""
        msg = {"message": {"token": device_token, "data": data, "android": {"priority": "high", "ttl": "86400s"}}}
        headers = {"Authorization": f"Bearer {await self._access_token(session)}"}
        async with session.post(SEND_URL.format(project=self.project), json=msg, headers=headers,
                                timeout=aiohttp.ClientTimeout(total=20)) as r:
            if r.status == 200:
                return "ok"
            text = await r.text()
            if r.status == 404 or "UNREGISTERED" in text:
                return "gone"
            logging.warning("push: FCM ответил %s: %s", r.status, text[:300])
            if r.status == 401:  # токен доступа отозван раньше срока — взять новый
                self._token = None
            return "retry" if r.status == 401 or _temporary(r.status) else "error"


fcm: Fcm | None = None


def setup() -> bool:
    """Прочитать ключ из FCM_CREDENTIALS (вызывается при запуске бота)."""
    global fcm
    fcm = Fcm.from_env()
    if fcm:
        logging.info("push через Firebase включён (проект %s)", fcm.project)
    return fcm is not None


async def _deliver_one(session, fcm_token: str, data: dict[str, str], delays: tuple) -> bool:
    """Push на один телефон; временный сбой — повторы через delays секунд."""
    for delay in (*delays, None):
        try:
            result = await fcm.send(session, fcm_token, data)
        except (aiohttp.ClientError, asyncio.TimeoutError, Temporary) as e:
            logging.warning("push: %s", e or type(e).__name__)
            result = "retry"
        except Exception:
            logging.exception("push: ошибка отправки")
            return False
        if result == "gone":
            core.app_tokens.drop_push(fcm_token)
        if result != "retry":
            return result == "ok"
        if delay is not None:
            await asyncio.sleep(delay)
    if delays:
        logging.warning("push: сообщение не ушло, попытки кончились")
    return False


async def deliver(user_id: int, kind: str, text_html: str, key: str = "", silent: bool | None = None,
                  extra: dict[str, str] | None = None, delays: tuple = (), only: str | None = None) -> int:
    """Push на все телефоны чата user_id с FCM-токеном. Возвращает, на сколько отправлено.
    delays — паузы между повторами при временном сбое (пусто — одна попытка: /app test ждёт ответа).
    only — лишь на телефон с этим FCM-токеном.
    extra — номер в ленте (id) и место (lat, lon, name): по нажатию приложение откроет погоду там."""
    devices = [t for t in core.app_tokens.push_targets(user_id) if only in (None, t)]
    if fcm is None or not devices:
        return 0
    data = {"kind": kind if kind in KINDS else "alert", "title": _(KINDS.get(kind, KINDS["alert"])),
            "body": "", "key": key or kind, "silent": "1" if (quiet() if silent is None else silent) else "0",
            "sent": str(int(time.time())), **(extra or {})}
    data["body"] = clip(plain(text_html), PUSH_BYTES - sum(len((k + v).encode("utf-8")) for k, v in data.items()))
    session = core.client.session if getattr(core.client, "session", None) else None
    own = session is None
    if own:
        session = aiohttp.ClientSession()
    try:
        # телефоны независимо: повторы для одного не задерживают остальные
        return sum(await asyncio.gather(*(_deliver_one(session, t, data, delays) for t in devices)))
    finally:
        if own:
            await session.close()


def place_json(place) -> dict | None:
    """Место для ленты и push: по нему приложение откроет погоду."""
    if place is None:
        return None
    return {"name": place.name, "lat": round(place.lat, 4), "lon": round(place.lon, 4)}


def feed(user_id: int, kind: str, text_html: str, key: str = "", place=None) -> None:
    """Копия сообщения бота в приложение: запись в ленту (если телефон подключён) и push — в фоне,
    чтобы не задерживать Telegram. place — место, погоду которого откроет нажатие."""
    if not core.app_tokens.list(user_id):
        return
    kind = kind if kind in KINDS else "alert"
    where = place_json(place)
    try:
        msg_id = core.app_feed.add(user_id, kind, key or kind, plain(text_html), where, silent=quiet())
    except Exception:  # лента — дополнение: сбой не должен мешать отправке
        logging.exception("push: не удалось записать сообщение в ленту")
        msg_id = 0
    if fcm is None or not core.app_tokens.push_targets(user_id):
        return
    extra = {"id": str(msg_id)}
    if where:
        extra.update(lat=str(where["lat"]), lon=str(where["lon"]), name=where["name"])
    task = asyncio.create_task(deliver(user_id, kind, text_html, key, extra=extra, delays=RETRY_DELAYS))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# Push, которые ушли, а отправка в Telegram после них — ещё нет или не удалась: {сообщение: время}.
# Рассылки и предупреждения бот после сбоя Telegram повторяет целиком — второй push тогда не нужен.
_early: dict[tuple, float] = {}


def _ident(user_id: int, kind: str, text_html: str, key: str) -> tuple:
    # у рассылки и поездки key — одно сообщение, а прогноз в тексте к повтору может измениться
    return (user_id, kind, key) if kind in ("sub", "trip") and key else (user_id, kind, key, text_html)


def feed_first(user_id: int, kind: str, text_html: str, key: str = "", place=None) -> tuple:
    """feed() до отправки в Telegram: его сбой или задержка не задерживают push. После удачной отправки
    вызвать told(результат); без этого повтор того же сообщения в течение EARLY_TTL push не дублирует."""
    now = time.monotonic()
    for k in [k for k, at in _early.items() if now - at >= (EARLY_TTL_SUB if k[1] == "sub" else EARLY_TTL)]:
        del _early[k]
    ident = _ident(user_id, kind, text_html, key)
    if ident not in _early:
        _early[ident] = now
        feed(user_id, kind, text_html, key, place)
    return ident


def told(ident: tuple) -> None:
    """Сообщение дошло и в Telegram: следующее такое же — уже новое."""
    _early.pop(ident, None)


async def send(bot, user_id: int, text: str, kind: str, key: str = "", place=None, **kw):
    """Единая точка для сообщений, которые бот присылает сам: лента и push в приложение + Telegram."""
    ident = feed_first(user_id, kind, text, key, place)
    msg = await bot.send_message(user_id, text, **kw)
    told(ident)
    return msg
