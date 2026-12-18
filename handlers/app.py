"""Роутер app: устройства Android-приложения — /app add|list|revoke (только владельцу бота).

/app add <имя> — бот присылает QR-код с адресом API и токеном; приложение сканирует его один раз.
Сообщение с QR удаляется через QR_TTL секунд, в базе остаётся только хеш токена (apptokens.py).
"""
import asyncio
import io
import json
import logging
import os
from html import escape

from aiogram import Bot, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, Message

import api
import core
import databackup
from i18n import _

router = Router(name="app")
QR_TTL = 300  # 5 минут


def qr_payload(url: str | None, token: str) -> str:
    """Что зашито в QR: версия, адрес API (если задан API_PUBLIC_URL) и токен."""
    return json.dumps({"v": 1, "url": url or "", "token": token}, separators=(",", ":"))


def qr_png(text: str) -> bytes:
    import qrcode

    img = qrcode.make(text, box_size=8, border=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def usage_text() -> str:
    return _("📱 <b>Приложение для Android</b>\n\n"
             "/app add <i>имя</i> — подключить телефон (пришлю QR-код)\n"
             "/app list — подключённые устройства\n"
             "/app revoke <i>номер или имя</i> — отключить устройство")


def list_text(user_id: int) -> str:
    rows = core.app_tokens.list(user_id)
    if not rows:
        return _("Подключённых устройств нет. Подключить: /app add <i>имя</i>")
    lines = [_("📱 <b>Устройства</b>")]
    for i, r in enumerate(rows, 1):
        last = (r.get("last") or "")[:16].replace("T", " ") or _("ещё не подключалось")
        lines.append(_("{i}. {name} — выдан {created}, последний запрос: {last}", i=i, name=escape(r["name"]),
                       created=(r.get("created") or "")[:10], last=last))
    return "\n".join(lines)


async def delete_later(bot: Bot, chat_id: int, message_id: int, delay: float = QR_TTL) -> None:
    await asyncio.sleep(delay)
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
    except Exception:  # уже удалено вручную
        pass


@router.message(Command("app"))
async def app_cmd(m: Message, command: CommandObject):
    if databackup.owner(core.DATA_DIR) != m.chat.id:
        await m.answer(_("Эта команда только для владельца бота"))
        return
    sub, _sep, rest = (command.args or "").strip().partition(" ")
    sub, rest = sub.lower(), rest.strip()
    if sub == "add":
        await add_device(m, rest or "phone")
    elif sub == "list":
        await m.answer(list_text(m.from_user.id))
    elif sub == "revoke" and rest:
        rec = core.app_tokens.revoke(m.from_user.id, rest)
        await m.answer(_("📴 Устройство «{name}» отключено", name=escape(rec["name"])) if rec
                       else _("Нет такого устройства. Список: /app list"))
    else:
        await m.answer(usage_text())


async def add_device(m: Message, name: str) -> None:
    token = core.app_tokens.issue(m.from_user.id, name)
    if token is None:
        await m.answer(_("Уже подключено слишком много устройств. Отключите лишнее: /app list"))
        return
    url = (os.getenv("API_PUBLIC_URL") or "").strip().rstrip("/")
    lines = [_("📱 Отсканируйте код в приложении. Сообщение удалится через 5 минут.")]
    if not url:
        lines.append(_("Адрес API не задан (API_PUBLIC_URL в .env) — приложение попросит ввести его вручную."))
    if api.port_from_env() is None:
        lines.append(_("⚠️ API сейчас выключен: в .env нет API_PORT."))
    try:
        png = await asyncio.to_thread(qr_png, qr_payload(url, token))
        sent = await m.answer_photo(BufferedInputFile(png, filename="app.png"), caption="\n".join(lines))
    except Exception:
        logging.exception("app qr error")
        core.app_tokens.revoke(m.from_user.id, name)
        await m.answer(_("Не удалось сделать QR-код, попробуйте позже 🙏"))
        return
    try:
        asyncio.create_task(delete_later(m.bot, m.chat.id, sent.message_id))
    except AttributeError:  # подменённые сообщения в тестах
        pass
