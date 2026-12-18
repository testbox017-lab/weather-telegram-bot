"""Токены устройств для Android-приложения (api.py).

Токен выдаёт бот командой /app add <имя> (QR-код), в bot.db хранится только его SHA-256:
по базе (и по бэкапу) войти в API нельзя. Уровни: read — только просмотр, full — ещё и действия
(действия появятся в следующем этапе; поле заведено сразу, чтобы не переделывать хранилище).
"""
import hashlib
import hmac
import logging
import secrets
from datetime import datetime, timezone
from pathlib import Path

import db

LEVELS = ("read", "full")
NAME_LIMIT = 32
DEVICE_LIMIT = 10


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AppTokens:
    """sha256(токен) → {user, name, level, created, last}; хранилище «app_tokens» в bot.db."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._kv = db.KV(self.path)
        self._data: dict[str, dict] = {}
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

    def issue(self, user_id: int, name: str, level: str = "read", now: datetime | None = None) -> str | None:
        """Новый токен (вернётся один раз, в базе — только хеш). То же имя — старый токен отзывается.
        None — уже DEVICE_LIMIT устройств."""
        name = " ".join(name.split())[:NAME_LIMIT] or "phone"
        level = level if level in LEVELS else "read"
        self._drop(user_id, name)
        if len(self.list(user_id)) >= DEVICE_LIMIT:
            return None
        token = secrets.token_urlsafe(32)
        stamp = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
        self._data[digest(token)] = {"user": user_id, "name": name, "level": level, "created": stamp, "last": None}
        self._save()
        return token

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

    def revoke(self, user_id: int, key: str) -> dict | None:
        """Отозвать по номеру из /app list (с 1) или по имени. Возвращает запись или None."""
        rows = self.list(user_id)
        key = key.strip()
        rec = None
        if key.isdigit() and 1 <= int(key) <= len(rows):
            rec = rows[int(key) - 1]
        else:
            rec = next((v for v in rows if v["name"].lower() == key.lower()), None)
        if rec is None:
            return None
        self._drop(user_id, rec["name"])
        self._save()
        return rec
