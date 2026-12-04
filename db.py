"""Данные бота в SQLite: один файл bot.db в DATA_DIR вместо россыпи JSON-файлов.

Хранилища (места, рассылки, предупреждения, настройки, нормы, журнал прогнозов, ожидание ввода) работают
как раньше — со своим словарём в памяти, — но сохраняют его сюда: таблица kv, одна строка на ключ верхнего
уровня (обычно это пользователь), значение — JSON. Пишутся только изменившиеся строки, в одной транзакции,
поэтому файл не бывает «наполовину записанным», как мог бы JSON при сбое посреди записи.

Переезд: при первом чтении хранилища, если в базе его ещё нет, а рядом лежит старый name.json, данные
переносятся в базу, а файл переименовывается в name.json.migrated (остаётся как копия). Отметка о переезде
лежит в таблице meta — второй раз JSON не читается, даже если файл вернуть.

Ещё здесь статистика использования (таблица usage, см. stats.py).
"""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable

DB_NAME = "bot.db"
SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    store TEXT NOT NULL,
    key   TEXT NOT NULL,
    value TEXT NOT NULL,
    PRIMARY KEY (store, key)
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
    day  TEXT NOT NULL,
    user TEXT NOT NULL,
    kind TEXT NOT NULL,
    n    INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, user, kind)
);
"""

_conns: dict[Path, sqlite3.Connection] = {}
_lock = threading.RLock()  # графики рисуются в потоках; на всякий случай база — по одному


def connect(path: Path) -> sqlite3.Connection:
    """Соединение с базой (одно на файл на весь процесс); при первом открытии создаёт таблицы."""
    path = Path(path).resolve()
    with _lock:
        conn = _conns.get(path)
        if conn is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
            conn.execute("PRAGMA busy_timeout = 10000")
            conn.executescript(SCHEMA)
            _conns[path] = conn
        return conn


def close_all() -> None:
    with _lock:
        for conn in _conns.values():
            conn.close()
        _conns.clear()


def db_path(data_dir: Path) -> Path:
    return Path(data_dir) / DB_NAME


class KV:
    """Словарь «ключ → JSON-значение» одного хранилища в bot.db, который лежит рядом с прежним JSON-файлом."""

    def __init__(self, json_path: Path, legacy: Callable[[Any], dict] | None = None):
        self.json_path = Path(json_path)
        self.store = self.json_path.stem
        self.path = db_path(self.json_path.parent)
        self.conn = connect(self.path)
        self.legacy = legacy  # как превратить содержимое старого JSON в словарь (если это не словарь)
        self._saved: dict[str, str] = {}

    def load(self) -> dict:
        """Все записи хранилища. В первый раз переносит данные из старого JSON-файла."""
        with _lock:
            self._migrate()
            rows = self.conn.execute("SELECT key, value FROM kv WHERE store = ?", (self.store,)).fetchall()
        out, self._saved = {}, {}
        for key, value in rows:
            try:
                out[key] = json.loads(value)
                self._saved[key] = value
            except ValueError:
                logging.error("bot.db: испорченная запись %s/%s пропущена", self.store, key)
        return out

    def save(self, data: dict) -> None:
        """Записать словарь целиком: изменённые ключи — обновить, пропавшие — удалить (одна транзакция)."""
        new = {str(k): json.dumps(v, ensure_ascii=False, separators=(",", ":")) for k, v in data.items()}
        changed = [(self.store, k, v) for k, v in new.items() if self._saved.get(k) != v]
        gone = [(self.store, k) for k in self._saved if k not in new]
        if not changed and not gone:
            return
        with _lock:
            with Transaction(self.conn):
                if gone:
                    self.conn.executemany("DELETE FROM kv WHERE store = ? AND key = ?", gone)
                if changed:
                    self.conn.executemany(
                        "INSERT INTO kv (store, key, value) VALUES (?, ?, ?) "
                        "ON CONFLICT (store, key) DO UPDATE SET value = excluded.value", changed)
        self._saved = new

    def _migrate(self) -> None:
        """Однократный перенос name.json в базу. Испорченный файл не переносится и остаётся как есть."""
        mark = f"migrated:{self.store}"
        if self.conn.execute("SELECT 1 FROM meta WHERE key = ?", (mark,)).fetchone():
            return
        rows, ok = {}, False
        if self.json_path.exists():
            try:
                raw = json.loads(self.json_path.read_text(encoding="utf-8"))
                rows = self.legacy(raw) if self.legacy else raw
                if not isinstance(rows, dict):
                    raise ValueError(f"ожидался словарь, а не {type(rows).__name__}")
                ok = True
            except Exception:
                logging.exception("bot.db: не удалось перенести %s — файл оставлен как есть", self.json_path)
                rows = {}
        with Transaction(self.conn):
            self.conn.executemany(
                "INSERT OR REPLACE INTO kv (store, key, value) VALUES (?, ?, ?)",
                [(self.store, str(k), json.dumps(v, ensure_ascii=False, separators=(",", ":")))
                 for k, v in rows.items()])
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (mark, str(len(rows))))
        if ok:
            logging.info("bot.db: %s перенесён (%d записей)", self.json_path.name, len(rows))
            try:
                self.json_path.replace(self.json_path.with_name(self.json_path.name + ".migrated"))
            except OSError:
                logging.exception("bot.db: не удалось переименовать %s", self.json_path)


class Transaction:
    """BEGIN … COMMIT (или ROLLBACK при ошибке) для соединения в режиме autocommit."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def __enter__(self):
        self.conn.execute("BEGIN IMMEDIATE")
        return self.conn

    def __exit__(self, exc_type, *exc):
        self.conn.execute("ROLLBACK" if exc_type else "COMMIT")
        return False


def keys(data_dir: Path, stores: tuple[str, ...]) -> set[str]:
    """Ключи (обычно id пользователей) в этих хранилищах — без переезда и без создания базы."""
    path = db_path(data_dir)
    if not path.exists():
        return set()
    with _lock:
        conn = connect(path)
        marks = ",".join("?" * len(stores))
        return {k for (k,) in conn.execute(f"SELECT DISTINCT key FROM kv WHERE store IN ({marks})", stores)}


def snapshot(data_dir: Path) -> bytes | None:
    """Согласованная копия bot.db (через backup API SQLite, даже пока бот пишет). None — базы нет."""
    path = db_path(data_dir)
    if not path.exists():
        return None
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / DB_NAME
        dst = sqlite3.connect(out)
        try:
            with _lock:
                connect(path).backup(dst)
        finally:
            dst.close()
        return out.read_bytes()


def export(data_dir: Path) -> dict[str, dict]:
    """Все хранилища как словари (для читаемой копии в бэкапе): {store: {key: value}}."""
    path = db_path(data_dir)
    if not path.exists():
        return {}
    out: dict[str, dict] = {}
    with _lock:
        for store, key, value in connect(path).execute("SELECT store, key, value FROM kv ORDER BY store, key"):
            try:
                out.setdefault(store, {})[key] = json.loads(value)
            except ValueError:
                pass
    return out
