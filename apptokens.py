"""Токены устройств для Android-приложения (api.py).

Токен выдаёт бот командой /app add <имя> (QR-код), в bot.db хранится только его SHA-256:
по базе (и по бэкапу) войти в API нельзя. Уровни: read — только просмотр, full — ещё и действия
(действия появятся в следующем этапе; поле заведено сразу, чтобы не переделывать хранилище).
"""
import hashlib
import hmac
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import db

LEVELS = ("read", "full")
NAME_LIMIT = 32
DEVICE_LIMIT = 10
PUSH_TOKEN_LIMIT = 4096
FEED_LIMIT = 300  # сообщений в ленте приложения на чат
QR_KEY = re.compile(r"-?\d+:\d+")
LINK_REPEAT_TTL = 60  # повтор обмена с того же адреса (ответ потерялся в сети) отдаёт тот же постоянный токен
QR_LINK_TTL = 600  # токен из QR, которым не воспользовались за 10 минут, больше не действует (и через Tailscale тоже)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AppTokens:
    """sha256(токен) → {user, name, level, created, last}; хранилище «app_tokens» в bot.db."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._kv = db.KV(self.path)
        self._data: dict[str, dict] = {}
        self._linked: dict[str, tuple[float, str, str]] = {}  # хеш токена из QR → (до, IP, новый); только в памяти
        try:
            self._data = {k: v for k, v in self._kv.load().items()
                          if isinstance(v, dict) and {"user", "name"} <= v.keys()}
        except Exception:
            logging.exception("не удалось прочитать %s", self.path)

    def _save(self) -> None:
        try:
            self._kv.save(self._data)
        except Exception:
            logging.exception("не удалось сохранить %s", self.path)

    def list(self, user_id: int) -> list[dict]:
        """Устройства пользователя по времени выдачи (без хешей)."""
        rows = [v for v in self._data.values() if v["user"] == user_id]
        return sorted(rows, key=lambda v: v.get("created", ""))

    def issue(self, user_id: int, name: str, level: str = "read", now: datetime | None = None,
              qr: bool = False) -> str | None:
        """Новый токен (вернётся один раз, в базе — только хеш). То же имя — старый токен отзывается.
        qr=True — токен для QR-кода: приложение сразу меняет его на постоянный (link), через Funnel он годится
        только для обмена и QR_LINK_TTL секунд. None — уже DEVICE_LIMIT устройств."""
        name = " ".join(name.split())[:NAME_LIMIT] or "phone"
        level = level if level in LEVELS else "read"
        self._drop(user_id, name)
        if len(self.list(user_id)) >= DEVICE_LIMIT:
            return None
        token = secrets.token_urlsafe(32)
        now = now or datetime.now(timezone.utc)
        rec = {"user": user_id, "name": name, "level": level, "created": now.isoformat(timespec="seconds"), "last": None}
        if qr:
            rec["qr_until"] = (now + timedelta(seconds=QR_LINK_TTL)).isoformat(timespec="seconds")
        self._data[digest(token)] = rec
        self._save()
        return token

    @staticmethod
    def qr_valid(rec: dict, now: datetime | None = None) -> bool:
        """Токен из QR ещё можно обменять через Funnel?"""
        until = rec.get("qr_until")
        if not until:
            return False
        try:
            return (now or datetime.now(timezone.utc)) < datetime.fromisoformat(until)
        except ValueError:
            return False

    @staticmethod
    def qr_expired(rec: dict, now: datetime | None = None) -> bool:
        """Токен из QR, который никто не использовал за QR_LINK_TTL. Старое приложение (до POST /link) так и живёт
        с токеном из QR: у него есть время последнего запроса, такое устройство не трогаем."""
        return "qr_until" in rec and not rec.get("last") and not AppTokens.qr_valid(rec, now)

    def drop_expired(self, now: datetime | None = None) -> "list[dict]":  # в кавычках: имя list занято методом выше
        """Убрать неиспользованные токены из QR: иначе они висят в /app list и занимают место в DEVICE_LIMIT."""
        gone = {k: v for k, v in self._data.items() if self.qr_expired(v, now)}
        for k in gone:
            del self._data[k]
        if gone:
            self._save()
        return [*gone.values()]

    def set_qr_message(self, token: str, chat_id: int, message_id: int) -> None:
        """Где лежит сообщение с QR этого токена — после обмена его сразу удаляем."""
        rec = self._data.get(digest(token))
        if rec is not None:
            rec["qr_msg"] = [chat_id, message_id]
            self._save()

    def link(self, token: str | None, ip: str = "") -> "tuple[str, dict, list | None] | None":  # list занято методом
        """Обменять токен из QR на постоянный: прежний перестаёт работать. Возвращает (новый токен, запись,
        [чат, сообщение с QR] или None). Уже постоянный токен возвращается как есть. None — токен неизвестен."""
        rec = self.check(token)
        if rec is None:
            return None
        if "qr_until" not in rec:
            return token, rec, None
        msg = rec.pop("qr_msg", None)
        rec.pop("qr_until", None)
        new = secrets.token_urlsafe(32)
        self._data.pop(digest(token), None)
        self._data[digest(new)] = rec
        self._save()
        now = time.monotonic()
        self._linked = {k: v for k, v in self._linked.items() if v[0] > now}
        self._linked[digest(token)] = (now + LINK_REPEAT_TTL, ip, new)
        return new, rec, msg

    def linked(self, token: str | None, ip: str = "") -> str | None:
        """Повтор обмена: телефон не получил ответ и прислал тот же токен из QR ещё раз. LINK_REPEAT_TTL секунд
        и только с того же адреса — тот же постоянный токен (если его ещё не отозвали), иначе None."""
        until, addr, new = self._linked.get(digest(token), (0.0, "", "")) if token else (0.0, "", "")
        return new if new and addr == ip and time.monotonic() < until and self.check(new) else None

    def bind(self, token: str, via: str) -> str:
        """Запомнить путь первого запроса: "net" — прямо по Tailscale, "web" — https через tailscaled (Funnel).
        Возвращает запомненный: токен обычного приложения ("net") через интернет не принимаем (api.py)."""
        rec = self._data.get(digest(token))
        if rec is None:
            return via
        if rec.get("via") not in ("net", "web"):
            rec["via"] = via
            self._save()
        return rec["via"]

    def check(self, token: str | None) -> dict | None:
        """Запись устройства по токену или None. Сравнение хешей — за постоянное время."""
        if not token:
            return None
        want = digest(token)
        for key, rec in self._data.items():
            if hmac.compare_digest(key, want):
                return rec
        return None

    def touch(self, token: str, now: datetime | None = None) -> None:
        """Отметить время последнего запроса (пишем не чаще раза в минуту)."""
        rec = self._data.get(digest(token))
        if rec is None:
            return
        stamp = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        if (rec.get("last") or "")[:16] != stamp[:16]:
            rec["last"] = stamp
            self._save()

    def _drop(self, user_id: int, name: str) -> int:
        gone = [k for k, v in self._data.items() if v["user"] == user_id and v["name"].lower() == name.lower()]
        for k in gone:
            del self._data[k]
        return len(gone)

    def _find(self, user_id: int, key: str) -> dict | None:
        """Устройство по номеру из /app list (с 1) или по имени."""
        rows = self.list(user_id)
        key = key.strip()
        if key.isdecimal() and 1 <= int(key) <= len(rows):
            return rows[int(key) - 1]
        return next((v for v in rows if v["name"].lower() == key.lower()), None)

    def revoke(self, user_id: int, key: str) -> dict | None:
        """Отозвать по номеру из /app list (с 1) или по имени. Возвращает запись или None."""
        rec = self._find(user_id, key)
        if rec is None:
            return None
        self._drop(user_id, rec["name"])
        self._save()
        return rec

    def revoke_token(self, token: str | None) -> dict | None:
        """Отключить устройство по его же токену (кнопка «Отключить телефон» в приложении)."""
        rec = self.check(token)
        if rec is None:
            return None
        self._data.pop(digest(token), None)
        self._save()
        return rec

    def set_push(self, token: str, fcm_token: str | None) -> bool:
        """FCM-токен телефона (для push), присланный приложением; None — убрать."""
        rec = self._data.get(digest(token)) if token else None
        if rec is None:
            return False
        fcm_token = (fcm_token or "").strip()[:PUSH_TOKEN_LIMIT] or None
        if fcm_token:  # тот же телефон переподключили — старой записи push больше не нужен
            for other in self._data.values():
                if other is not rec and other.get("fcm") == fcm_token:
                    other.pop("fcm", None)
        if rec.get("fcm") != fcm_token:
            if fcm_token:
                rec["fcm"] = fcm_token
            else:
                rec.pop("fcm", None)
            self._save()
        return True

    def push_targets(self, user_id: int) -> "list[str]":  # в кавычках: имя list занято методом выше
        return [r["fcm"] for r in self.list(user_id) if r.get("fcm")]

    def drop_push(self, fcm_token: str) -> None:
        """FCM ответил, что токен устарел (приложение удалено) — больше не слать."""
        changed = False
        for rec in self._data.values():
            if rec.get("fcm") == fcm_token:
                rec.pop("fcm", None)
                changed = True
        if changed:
            self._save()

    def set_level(self, user_id: int, key: str, level: str) -> dict | None:
        """Права устройства: "read" — только просмотр, "full" — ещё и изменения. Токен прежний, QR не нужен."""
        if level not in LEVELS:
            return None
        rec = self._find(user_id, key)
        if rec is None:
            return None
        rec["level"] = level
        self._save()
        return rec


class QrQueue:
    """Сообщения с QR-кодом, которые надо удалить: «chat:message» → срок (UTC, ISO); хранилище «app_qr» в bot.db.

    Очередь в базе, а не sleep в задаче: деплой в эти 5 минут перезапускает бота, и QR с токеном остался бы в чате.
    При запуске бот дочищает просроченные (handlers/app.qr_cleaner)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._kv = db.KV(self.path)
        self._data: dict[str, str] = {}
        try:
            self._data = {k: v for k, v in self._kv.load().items() if isinstance(v, str) and QR_KEY.fullmatch(k)}
        except Exception:
            logging.exception("не удалось прочитать %s", self.path)

    def _save(self) -> None:
        try:
            self._kv.save(self._data)
        except Exception:
            logging.exception("не удалось сохранить %s", self.path)

    def add(self, chat_id: int, message_id: int, until: datetime) -> None:
        self._data[f"{chat_id}:{message_id}"] = until.isoformat(timespec="seconds")
        self._save()

    def due(self, now: datetime) -> list[tuple[int, int]]:
        """Просроченные (chat_id, message_id); запись с испорченным сроком тоже считается просроченной."""
        out = []
        for key, until in self._data.items():
            try:
                expired = datetime.fromisoformat(until) <= now
            except ValueError:
                expired = True
            if expired:
                chat, _sep, msg = key.partition(":")
                out.append((int(chat), int(msg)))
        return out

    def done(self, chat_id: int, message_id: int) -> None:
        if self._data.pop(f"{chat_id}:{message_id}", None) is not None:
            self._save()


class AppFeed:
    """Лента сообщений бота для приложения: id пользователя → последние FEED_LIMIT записей
    {id, kind, key, text, sent, place?, silent?}; хранилище «app_feed» в bot.db.

    Пишется только для чатов, где подключено приложение (/app add), — иначе лента копилась бы зря.
    Текст — уже без HTML (push.plain), как в уведомлении; заголовок приложение получает по виду (kind)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._kv = db.KV(self.path)
        self._data: dict[str, list[dict]] = {}
        try:
            self._data = {k: v for k, v in self._kv.load().items() if isinstance(v, list)}
        except Exception:
            logging.exception("не удалось прочитать %s", self.path)

    def _save(self) -> None:
        try:
            self._kv.save(self._data)
        except Exception:
            logging.exception("не удалось сохранить %s", self.path)

    def add(self, user_id: int, kind: str, key: str, text: str, place: dict | None = None,
            now: float | None = None, silent: bool = False) -> int:
        """Добавить сообщение; возвращает его номер (растёт в пределах чата)."""
        rows = self._data.setdefault(str(user_id), [])
        new_id = (rows[-1]["id"] + 1) if rows else 1
        row = {"id": new_id, "kind": kind, "key": key, "text": text, "sent": int(now if now is not None else time.time())}
        if place:
            row["place"] = place
        if silent:
            row["silent"] = True
        rows.append(row)
        del rows[:-FEED_LIMIT]
        self._save()
        return new_id

    def list(self, user_id: int, before: int | None = None, limit: int = FEED_LIMIT) -> list[dict]:
        """Сначала новые; before — только с номером меньше (подгрузка старых)."""
        rows = self._data.get(str(user_id), [])
        if before is not None:
            rows = [r for r in rows if r["id"] < before]
        return list(reversed(rows[-limit:])) if limit > 0 else []

    def after(self, user_id: int, last: int, limit: int) -> "list[dict]":  # в кавычках: имя list занято методом выше
        """Новее номера last, старые первыми."""
        return [r for r in self._data.get(str(user_id), []) if r["id"] > last][:limit]

    def last_id(self, user_id: int) -> int:
        rows = self._data.get(str(user_id))
        return rows[-1]["id"] if rows else 0

    def clear(self, user_id: int) -> None:
        if self._data.pop(str(user_id), None) is not None:
            self._save()
