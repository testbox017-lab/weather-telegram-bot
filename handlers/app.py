"""Роутер app: устройства Android-приложения — /app add|list|revoke, только в личном чате с ботом.

Телефон привязан к тому чату, где сделали /app add: видит его места, рассылки, предупреждения и настройки.
У каждого члена семьи — свой /app add в своей личке с ботом.

/app add <имя> — бот присылает QR-код с адресом API и токеном (и то же ссылкой weatherbot://link — для этого же
телефона: скопировать или открыть); приложение сканирует его один раз
и сразу меняет токен на постоянный (POST /api/v1/link) — тогда сообщение с QR удаляется сразу.
Сообщение с QR удаляется через QR_TTL секунд (очередь в базе — переживает перезапуск, apptokens.QrQueue),
в базе остаётся только хеш токена (apptokens.py). Токен, которым не воспользовались за 10 минут, удаляется сам.
"""
import asyncio
import io
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlencode

from aiogram import Bot, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import BufferedInputFile, Message

import api
import core
import push
from i18n import _

router = Router(name="app")
QR_TTL = 300  # 5 минут
CLEAN_EVERY = 20  # секунд между проверками очереди удаления


def qr_payload(url: str | None, token: str, funnel: str | None = None) -> str:
    """Что зашито в QR: версия, адрес API в Tailscale (API_PUBLIC_URL), адрес через Funnel (API_FUNNEL_URL, «f»)
    и токен. Один QR подходит обоим приложениям: обычное берёт url, «Погода · Funnel» — f."""
    data = {"v": 1, "url": url or "", "token": token}
    if funnel:
        data["f"] = funnel
    return json.dumps(data, separators=(",", ":"))


LINK_SCHEME = "weatherbot://link"


def link_url(url: str | None, token: str, funnel: str | None = None) -> str:
    """То же, что в QR, ссылкой — для подключения с того же телефона, где открыт Telegram (камерой свой экран
    не отсканировать): u — адрес в Tailscale, f — через Funnel, t — токен. Приложение берёт свой адрес."""
    params = {k: v for k, v in (("u", url or ""), ("f", funnel or ""), ("t", token)) if v}
    return LINK_SCHEME + "?" + urlencode(params)


def qr_png(text: str) -> bytes:
    import qrcode

    img = qrcode.make(text, box_size=8, border=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def usage_text() -> str:
    return _("📱 <b>Приложение для Android</b>\n\n"
             "Телефон увидит ваши места, рассылки, предупреждения и настройки из этого чата.\n\n"
             "/app add <i>имя</i> — подключить телефон (пришлю QR-код)\n"
             "/app list — подключённые устройства\n"
             "/app revoke <i>номер или имя</i> — отключить устройство\n"
             "/app full <i>номер или имя</i> — разрешить изменения из приложения (места, предупреждения, рассылки)\n"
             "/app read <i>номер или имя</i> — снова только просмотр\n"
             "/app test — пробное push-уведомление")


def list_text(user_id: int) -> str:
    rows = core.app_tokens.list(user_id)
    if not rows:
        return _("Подключённых устройств нет. Подключить: /app add <i>имя</i>")
    lines = [_("📱 <b>Устройства</b>")]
    for i, r in enumerate(rows, 1):
        last = (r.get("last") or "")[:16].replace("T", " ") or _("ещё не подключалось")
        mark = ("✏️" if r.get("level") == "full" else "👁") + (" 🔔" if r.get("fcm") else "")
        lines.append(_("{i}. {mark} {name} — выдан {created}, последний запрос: {last}", i=i, mark=mark,
                       name=escape(r["name"]), created=(r.get("created") or "")[:10], last=last))
    lines.append(_("👁 — только просмотр, ✏️ — можно менять места, предупреждения и рассылки"))
    if any(r.get("fcm") for r in rows):
        lines.append(_("🔔 — получает push-уведомления (проверить: /app test)"))
    return "\n".join(lines)


async def clean_due(bot: Bot, now: datetime | None = None) -> int:
    """Удалить просроченные сообщения с QR из очереди в базе. Возвращает, сколько обработано."""
    queue = core.app_qr
    due = queue.due(now or datetime.now(timezone.utc))
    for chat_id, message_id in due:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
        except Exception:  # уже удалено вручную или старше 48 ч — Telegram не даст удалить
            logging.warning("QR %s:%s не удалось удалить", chat_id, message_id)
        queue.done(chat_id, message_id)
    return len(due)


async def qr_cleaner(bot: Bot, every: float = CLEAN_EVERY) -> None:
    """Фоновая задача: при запуске дочищает QR, оставшиеся с прошлого запуска, потом проверяет раз в every с."""
    while True:
        try:
            for rec in core.app_tokens.drop_expired():
                logging.info("/app add: QR для «%s» не отсканировали за 10 минут, токен удалён", rec["name"])
            await clean_due(bot)
        except Exception:
            logging.exception("qr cleaner error")
        await asyncio.sleep(every)


@router.message(Command("app"))
async def app_cmd(m: Message, command: CommandObject):
    if getattr(m.chat, "type", "private") != "private":
        await m.answer(_("Приложение подключается в личном чате с ботом: телефон получает места и настройки "
                         "того чата, где сделали /app add"))
        return
    sub, _sep, rest = (command.args or "").strip().partition(" ")
    sub, rest = sub.lower(), rest.strip()
    if sub == "add":
        await add_device(m, rest or "phone")
    elif sub == "list":
        await m.answer(list_text(m.from_user.id))
    elif sub == "revoke" and rest:
        rec = core.app_tokens.revoke(m.from_user.id, rest)
        if rec and not core.app_tokens.list(m.from_user.id):
            core.app_feed.clear(m.from_user.id)  # последний телефон отключён — лента больше не нужна
        await m.answer(_("📴 Устройство «{name}» отключено", name=escape(rec["name"])) if rec
                       else _("Нет такого устройства. Список: /app list"))
    elif sub == "test":
        await m.answer(await test_push(m.from_user.id))
    elif sub in ("full", "read") and rest:
        rec = core.app_tokens.set_level(m.from_user.id, rest, sub)
        if rec is None:
            await m.answer(_("Нет такого устройства. Список: /app list"))
        elif sub == "full":
            await m.answer(_("✏️ «{name}» может менять места, предупреждения и рассылки. Каждое изменение "
                             "придёт сюда с пометкой «📱 Из приложения». Вернуть только просмотр: /app read {key}",
                             name=escape(rec["name"]), key=escape(rest)))
        else:
            await m.answer(_("👁 «{name}» снова только просматривает", name=escape(rec["name"])))
    else:
        await m.answer(usage_text())


async def test_push(user_id: int) -> str:
    """Пробный push на телефоны этого чата (и только этого)."""
    if push.fcm is None:
        return _("Push выключены: на сервере не задан ключ Firebase (FCM_CREDENTIALS в .env).")
    if not core.app_tokens.push_targets(user_id):
        return _("Ни один телефон этого чата ещё не прислал токен для push. Откройте приложение и разрешите уведомления.")
    n = await push.deliver(user_id, "test", _("Проверка: push-уведомления от бота работают 👍"), key="test",
                           silent=False)
    return _("🔔 Отправлено на телефонов: {n}", n=n) if n else _("Не удалось отправить push — подробности в логе бота.")


async def add_device(m: Message, name: str) -> None:
    token = core.app_tokens.issue(m.from_user.id, name, qr=True)
    if token is None:
        await m.answer(_("Уже подключено слишком много устройств. Отключите лишнее: /app list"))
        return
    url = (os.getenv("API_PUBLIC_URL") or "").strip().rstrip("/")
    funnel = api.funnel_url_from_env()
    lines = [_("📱 Отсканируйте код в приложении. Сообщение удалится через 5 минут.")]
    if funnel:
        lines.append(_("Код подходит обоим приложениям: обычному (через Tailscale) и «Погода · Funnel» (без Tailscale). "
                       "Для второго телефона или второго приложения — другое имя: /app add <i>имя</i>"))
    lines.append(_("Этот же телефон? Нажмите на ссылку ниже — она скопируется, — и в приложении выберите "
                   "«📋 Вставить ссылку». Или сохраните снимок экрана и выберите «🖼 QR из фото»."))
    lines.append(f"<code>{escape(link_url(url, token, funnel))}</code>")
    if not url and not funnel:
        lines.append(_("Адрес API не задан (API_PUBLIC_URL в .env) — приложение попросит ввести его вручную."))
    if api.port_from_env() is None:
        lines.append(_("⚠️ API сейчас выключен: в .env нет API_PORT."))
    try:
        png = await asyncio.to_thread(qr_png, qr_payload(url, token, funnel))
        sent = await m.answer_photo(BufferedInputFile(png, filename="app.png"), caption="\n".join(lines))
    except Exception:
        logging.exception("app qr error")
        core.app_tokens.revoke_token(token)  # не по имени: «2» — это ещё и номер чужого устройства в списке
        await m.answer(_("Не удалось сделать QR-код, попробуйте позже 🙏"))
        return
    core.app_qr.add(m.chat.id, sent.message_id, datetime.now(timezone.utc) + timedelta(seconds=QR_TTL))
    core.app_tokens.set_qr_message(token, m.chat.id, sent.message_id)  # после обмена токена QR удалится сразу
