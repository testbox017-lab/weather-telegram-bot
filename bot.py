"""Погодный Telegram-бот. Запуск: python bot.py (токен в .env)

Обработчики разложены по роутерам в handlers/: places, dates, subs, settings, extras, trips и weather;
общее (хранилища, клиент Open-Meteo, кнопки, состояния ожидания ввода) — в core.py.
"""
import asyncio
import logging
import os

import aiohttp
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties

import api
import push
import core
import i18n
import databackup
import fsmstore
import health
import stats
import stt
from core import CurrentUserMiddleware, ResetInputMiddleware
from handlers import app, dates, extras, places, settings, subs, trips, weather
from handlers.settings import alert_checker
from handlers.subs import scheduler
from weather import WeatherClient

ROUTERS = (app.router, places.router, dates.router, subs.router, settings.router, extras.router, trips.router,
           weather.router)  # weather последним: его обработчик текста ловит всё остальное


def build_dispatcher() -> Dispatcher:
    """Диспетчер с роутерами; ожидание ввода хранится в bot.db и переживает перезапуск."""
    dp = Dispatcher(storage=fsmstore.DbStorage(core.DATA_DIR / "fsm.json"))
    dp.update.outer_middleware(CurrentUserMiddleware())
    counter = stats.UsageMiddleware(lambda: core.usage)  # /stats
    dp.message.outer_middleware(counter)
    dp.callback_query.outer_middleware(counter)
    dp.message.middleware(ResetInputMiddleware())
    dp.include_routers(*ROUTERS)
    return dp


def log_crash(task: asyncio.Task) -> None:
    """Фоновая задача упала (например, порт API занят) — в лог, иначе об этом никто не узнает."""
    if not task.cancelled() and task.exception() is not None:
        logging.error("фоновая задача остановилась: %s", task.get_name(), exc_info=task.exception())


async def main():
    logging.basicConfig(level=logging.INFO)
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("Не найден BOT_TOKEN: создайте файл .env рядом с bot.py со строкой BOT_TOKEN=ваш_токен")
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    bot.session.middleware(core.skip_old_query)
    dp = build_dispatcher()
    try:
        await bot.set_my_commands(core.bot_commands())  # по-русски; другой язык из /settings ставит свои
        # подписи для своего чата (handlers.settings.on_language_changed) — их Telegram помнит сам
        for code in ("uk", "en"):  # а до выбора — по языку интерфейса Telegram
            with i18n.use(code):
                await bot.set_my_commands(core.bot_commands(), language_code=code)
    except Exception:
        logging.exception("set_my_commands error")
    async with aiohttp.ClientSession() as session:
        core.client = WeatherClient(session)
        core.client.model_hook = lambda: core.prefs.current()["model"]
        tasks = [asyncio.create_task(scheduler(bot)), asyncio.create_task(alert_checker(bot)),
                 asyncio.create_task(extras.forecast_logger(bot)), asyncio.create_task(trips.trip_reminder(bot)),
                 asyncio.create_task(health.heartbeat_loop(bot, core.DATA_DIR / health.HEARTBEAT_FILE)),
                 asyncio.create_task(databackup.backup_loop(bot, core.DATA_DIR)),
                 asyncio.create_task(app.qr_cleaner(bot)),  # QR из /app add — удалить через 5 мин, и после рестарта
                 asyncio.create_task(stt.preload())]  # модель для голосовых — заранее, в фоне
        push.setup()  # push в приложение — только если задан FCM_CREDENTIALS
        port = api.port_from_env()  # API для Android-приложения — только если задан API_PORT
        if port:
            tasks.append(asyncio.create_task(api.serve(core.app_tokens, port, bot=bot)))
        for task in tasks:
            task.set_name(task.get_coro().__name__)
            task.add_done_callback(log_crash)
        try:
            await dp.start_polling(bot)
        finally:
            for task in tasks:
                task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
