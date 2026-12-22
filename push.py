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
            body = await r.json(content_type=None)
            if r.status != 200 or "access_token" not in body:
                raise RuntimeError(f"OAuth {r.status}: {body.get('error')}")
        self._token = body["access_token"]
        self._until = now + int(body.get("expires_in", 3600)) - 300
        return self._token

    async def send(self, session: aiohttp.ClientSession, device_token: str, data: dict[str, str]) -> str:
        """'ok' | 'gone' (токен устарел — приложение удалено) | 'error'."""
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
            return "error"


fcm: Fcm | None = None


def setup() -> bool:
    """Прочитать ключ из FCM_CREDENTIALS (вызывается при запуске бота)."""
    global fcm
    fcm = Fcm.from_env()
    if fcm:
        logging.info("push через Firebase включён (проект %s)", fcm.project)
    return fcm is not None


async def deliver(user_id: int, kind: str, text_html: str, key: str = "", silent: bool | None = None,
                  extra: dict[str, str] | None = None) -> int:
    """Push на все телефоны чата user_id с FCM-токеном. Возвращает, на сколько отправлено.
    extra — номер в ленте (id) и место (lat, lon, name): по нажатию приложение откроет погоду там."""
    devices = core.app_tokens.push_targets(user_id)
    if fcm is None or not devices:
        return 0
    data = {"kind": kind if kind in KINDS else "alert", "title": _(KINDS.get(kind, KINDS["alert"])),
            "body": "", "key": key or kind, "silent": "1" if (quiet() if silent is None else silent) else "0",
            "sent": str(int(time.time())), **(extra or {})}
    data["body"] = clip(plain(text_html), PUSH_BYTES - sum(len((k + v).encode("utf-8")) for k, v in data.items()))
    sent = 0
    session = core.client.session if getattr(core.client, "session", None) else None
    own = session is None
    if own:
        session = aiohttp.ClientSession()
    try:
        for fcm_token in devices:
            try:
                result = await fcm.send(session, fcm_token, data)
            except Exception:
                logging.exception("push: ошибка отправки")
                continue
            if result == "ok":
                sent += 1
            elif result == "gone":
                core.app_tokens.drop_push(fcm_token)
    finally:
        if own:
            await session.close()
    return sent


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
        msg_id = core.app_feed.add(user_id, kind, key or kind, plain(text_html), where)
    except Exception:  # лента — дополнение: сбой не должен мешать отправке
        logging.exception("push: не удалось записать сообщение в ленту")
        msg_id = 0
    if fcm is None or not core.app_tokens.push_targets(user_id):
        return
    extra = {"id": str(msg_id)}
    if where:
        extra.update(lat=str(where["lat"]), lon=str(where["lon"]), name=where["name"])
    task = asyncio.create_task(deliver(user_id, kind, text_html, key, extra=extra))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def send(bot, user_id: int, text: str, kind: str, key: str = "", place=None, **kw):
    """Единая точка для сообщений, которые бот присылает сам: Telegram + лента и push в приложение."""
    msg = await bot.send_message(user_id, text, **kw)
    feed(user_id, kind, text, key, place)
    return msg
