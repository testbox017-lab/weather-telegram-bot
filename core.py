"""Общее для всех роутеров: настройки, хранилища, клиент Open-Meteo, кнопки меню, ожидание ввода (FSM)
и помощники, которыми пользуются несколько роутеров (выбор места, отправка прогноза)."""
import asyncio
import itertools
import logging
import os
import re
from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace
from datetime import date
from html import escape, unescape
from pathlib import Path

from aiogram import BaseMiddleware, Bot, F
from aiogram.dispatcher.flags import get_flag
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.state import State, StatesGroup
from aiogram.methods import AnswerCallbackQuery
from aiogram.types import (BotCommand, BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup, InputMediaPhoto,
                           KeyboardButton, Message, ReplyKeyboardMarkup)

import ensemble
import i18n
from alerts import ALERT_LIMIT, Alerts
from apptokens import AppFeed, AppTokens, QrQueue
from astro import astro_text
from charts import daily_chart, hourly_chart, wind_humidity_chart
from dates import build_cal_cb
from i18n import N_, _, variants
from normals import Normals, norm_text
from places import FAV_LIMIT, Favorites, LastPlaces, build_cb, coords_name, parse_coords
from prefs import Prefs, current_user, model_label
from review import ForecastLog
from stats import Usage
from subs import SUB_LIMIT, Subscriptions
from trips import Trips
from weather import Place, WeatherClient, format_forecast

client: WeatherClient  # создаётся в bot.main(); в других модулях — только через core.client


def load_env_file(path: Path = Path(__file__).with_name(".env")) -> None:
    """Читает KEY=VALUE из .env рядом с bot.py (не перезаписывает уже заданные переменные)."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file()  # до создания хранилищ: DATA_DIR может быть задан в .env
DATA_DIR = Path(os.getenv("DATA_DIR") or Path(__file__).parent)
DATA_DIR.mkdir(parents=True, exist_ok=True)
last_places = LastPlaces(DATA_DIR / "last_places.json")
saved = Favorites(DATA_DIR / "saved_places.json")
subs = Subscriptions(DATA_DIR / "subscriptions.json")
alerts = Alerts(DATA_DIR / "alerts.json")
normals = Normals(DATA_DIR / "normals.json")
prefs = Prefs(DATA_DIR / "prefs.json")
forecast_log = ForecastLog(DATA_DIR / "forecast_log.json")
trips = Trips(DATA_DIR / "trips.json")
app_tokens = AppTokens(DATA_DIR / "app_tokens.json")  # устройства Android-приложения (api.py, /app)
app_qr = QrQueue(DATA_DIR / "app_qr.json")  # сообщения с QR из /app add, которые надо удалить
app_feed = AppFeed(DATA_DIR / "app_feed.json")  # лента сообщений бота для приложения (push.feed, /api/v1/feed)
usage = Usage(DATA_DIR)  # статистика для /stats; все данные — в DATA_DIR/bot.db (db.py)
i18n.lang_hook = lambda: prefs.current()["lang"]  # язык ответов — из настроек текущего пользователя
PlaceAction = Callable[[Message, Place], Awaitable[None]]
choices: dict[int, tuple[int, list[Place], PlaceAction]] = {}  # выбор среди одноимённых городов
choice_ids = itertools.count(1)

BTN_GEO = N_("📍 Моя геолокация")  # подписи переводятся при показе: _(BTN_GEO); нажатия узнаются на любом языке
BTN_NOW = N_("🌤 Погода сейчас")
BTN_WEEK = N_("📅 Прогноз на неделю")
BTN_HELP = N_("❓ Помощь")
BTN_PLACES = N_("⭐ Мои места")
BTN_DATE = N_("📆 Выбрать дату")
BTN_SUBS = N_("🔔 Рассылка")
BTN_PING = N_("📡 Связь")
BTN_ALERTS = N_("⚠️ Предупреждения")
BTN_SETTINGS = N_("⚙️ Настройки")
BTN_TRIPS = N_("🧳 Мои поездки")
BTN_MORE = N_("➕ Ещё")  # отчёты для последнего места (воздух, радар, дача…) и команды владельца
NO_PLACE = N_("Напишите название города или нажмите «📍 Моя геолокация»")
ASK_PLACE = N_("Отправьте название города, координаты (например <code>51.18, 32.83</code>) "
               "или геолокацию — добавлю в «Мои места»")


def menu(button: str):
    """Фильтр aiogram: нажата кнопка меню button на любом из языков."""
    return F.text.in_(variants(button))


def keyboard() -> ReplyKeyboardMarkup:
    """Кнопки меню на языке текущего пользователя."""
    b = KeyboardButton
    return ReplyKeyboardMarkup(
        keyboard=[
            [b(text=_(BTN_GEO), request_location=True), b(text=_(BTN_NOW))],
            [b(text=_(BTN_WEEK)), b(text=_(BTN_DATE))],
            [b(text=_(BTN_PLACES)), b(text=_(BTN_TRIPS))],
            [b(text=_(BTN_SUBS)), b(text=_(BTN_ALERTS))],
            [b(text=_(BTN_MORE)), b(text=_(BTN_SETTINGS))],
            [b(text=_(BTN_PING)), b(text=_(BTN_HELP))],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


HELP = N_(
    "Я показываю погоду 🌦\n\n"
    "• Просто напишите название города, например <i>Москва</i>, пришлю погоду, "
    "графики на сутки (температура, осадки, ветер, влажность), восход и заход солнца и луны, фазу луны\n"
    "• /week <i>город</i> то же на 7 дней\n"
    "• Или отправьте геолокацию кнопкой ниже\n"
    "• Спросите коротко — текстом или голосом: <i>будет ли дождь в 18:00?</i>, <i>сколько градусов завтра "
    "утром в Киеве?</i>, <i>ветер сейчас?</i>, <i>будет ли снег 31 декабря?</i> — отвечу одной фразой\n"
    "• День или дата после города: <i>Киев завтра</i>, <i>погода в Одессе на 20.12</i>, <i>Львов на неделю</i>\n\n"
    "Кнопки внизу:\n"
    "• {geo} — погода там, где вы сейчас\n"
    "• {now} и {week} — для последнего города или места\n"
    "• Под прогнозом: 🔄 Обновить (перерисует тот же прогноз), переключение сегодня/неделя и ⏱ По часам — "
    "12 часов текстом\n"
    "• В сводке есть совет, что надеть 👕\n"
    "/weather и /week без города тоже показывают последнее место\n"
    "• Координаты текстом, например <code>51.18, 32.83</code>, — погода в этой точке\n"
    "• Если городов с таким названием несколько, предложу выбрать кнопками. Можно сразу уточнить "
    "через запятую: <i>Бахмач, Черниговская</i> или <i>Париж, США</i>\n\n"
    "{places} — ваш список мест (до {fav_limit}):\n"
    "• /add <i>город</i> или /add <i>широта долгота [название]</i> — добавить\n"
    "• /places — список, нажмите место, чтобы узнать погоду\n"
    "• /del <i>номер или название</i> — удалить\n"
    "• ✏️ Переименовать в /places — своё название, например «Дача»\n"
    "• ⭐ В мои места — кнопка под прогнозом\n\n"
    "{date} — погода на любую дату (прогноз до 16 дней вперёд, архив с 1940 года):\n"
    "• /date <i>21.11</i> или <i>21.11.2026</i>, <i>завтра</i>, <i>вчера</i> [город или координаты]\n"
    "• 📆 Другая дата — кнопка под прогнозом\n\n"
    "{subs} — бот сам присылает погоду (до {sub_limit} рассылок):\n"
    "• /subscribe [город] — выбрать периодичность: каждый 1/3/6/12 ч, раз в сутки или в своё время\n"
    "• /subscribe <i>Бахмач 3ч</i> или <i>Бахмач 08:00, 20:00</i> — сразу\n"
    "• добавьте <i>кратко</i> — три строки без графиков (переключается и в /subs)\n"
    "• дни недели: <i>Бахмач по будням 07:30</i>, <i>сб вс 10:00</i>\n"
    "• условие: <i>Бахмач 07:00 если дождь</i> (снег, мороз, ниже -5, выше 25) — "
    "без осадков рассылка в этот день не придёт\n"
    "• /subs — ваши рассылки, /unsubscribe <i>номер</i> или <i>all</i> — отключить\n"
    "• 🔔 Подписаться — кнопка под прогнозом\n\n"
    "{alerts} или /alerts — бот сам напишет, если ожидается заморозок, гроза, порывы ветра от 15 м/с, "
    "жара, сильный мороз, гололёд, сильный снег, туман, резкий перепад температуры, скачок давления, "
    "магнитная буря, осадки через 1–2 часа или если прогноз на сегодня сильно изменился (ночью с 23 до 7 молчит). "
    "До {alert_limit} мест, каждое предупреждение включается отдельно\n\n"
    "Ещё:\n"
    "• /air [город] или 🌫 Воздух под прогнозом — качество воздуха (индекс EAQI, PM2.5, PM10) и пыльца\n"
    "• /weekend [город] или 🏖 Выходные — прогноз на ближайшие субботу и воскресенье с советом\n"
    "• /table [город] или 📋 Таблица — 3 дня текстом: утро, день, вечер и ночь\n"
    "• /compare или 📊 Сравнить в «Моих местах» — все места в одном сообщении и на одном графике\n"
    "• /radar [город] или 🛰 Радар — снимок радара осадков (RainViewer) и когда начнётся или закончится "
    "дождь в ближайшие 3 часа\n"
    "• /models [город] или 🧪 Модели — ECMWF, ICON и GFS (и OpenWeatherMap, если задан ключ) на одном "
    "графике: где модели расходятся, "
    "прогноз менее надёжен\n"
    "• /review [город] или 📈 Итоги недели — погода за прошедшие 7 дней и насколько точным был прогноз "
    "на завтра. По воскресеньям в 20:00 бот присылает итоги сам (отключается в настройках)\n"
    "• /dacha [город] или 🏡 Дача — заморозки на неделю, осадки за прошлую и следующую неделю, "
    "влажность и температура почвы и нужен ли полив\n"
    "• В сводке на сегодня и на дату есть строка 📈 «как обычно в этот день» — норма за 1991–2020, "
    "а в сводке на сегодня — сравнение со вчера и с этим днём год назад\n"
    "• /trip или 🧳 Поездка под прогнозом — город или маршрут и даты: <i>Львов 20.12–25.12</i>, "
    "<i>Киев 20–22.12; Львов 22.12–25.12</i>. Прогноз на каждый день, что взять с собой, а накануне "
    "в 18:00 бот пришлёт прогноз сам\n\n"
    "Кроме городов можно искать горы, станции, озёра и достопримечательности: «Говерла», «озеро Свитязь»\n\n"
    "🌐 /language — язык: русский, українська, English\n\n"
    "{settings} или /settings — язык, модель прогноза (Авто, ECMWF, ICON, GFS), "
    "источник качества воздуха "
    "(Open-Meteo, станции WAQI или выключено), что показывать в краткой сводке рассылок и итоги недели\n\n"
    "{ping} или /ping — проверить связь: сервер бота, Telegram, Open-Meteo, рассылки\n\n"
    "{more} — все отчёты для последнего места кнопками: воздух, выходные, таблица, радар, модели, итоги недели, дача"
)


TG_LIMIT = 4000  # Telegram принимает до 4096 символов; с запасом на HTML-теги


def split_text(text: str, limit: int = TG_LIMIT) -> list[str]:
    """Длинный текст — на части не длиннее limit, по границам абзацев (потом строк): справка давно больше 4096."""
    if len(text) <= limit:
        return [text]
    for sep in ("\n\n", "\n"):
        chunks, cur = [], ""
        for piece in text.split(sep):
            if cur and len(cur) + len(sep) + len(piece) > limit:
                chunks.append(cur)
                cur = piece
            else:
                cur = f"{cur}{sep}{piece}" if cur else piece
        chunks.append(cur)
        if all(len(c) <= limit for c in chunks):
            return chunks
    return [text[i:i + limit] for i in range(0, len(text), limit)]


async def answer_long(m: Message, text: str, **kw) -> None:
    """m.answer для длинного текста: несколько сообщений, клавиатура (reply_markup) — у последнего."""
    chunks = split_text(text)
    for i, chunk in enumerate(chunks):
        await m.answer(chunk, **(kw if i == len(chunks) - 1 else {}))


def help_text() -> str:
    return _(HELP, geo=_(BTN_GEO), now=_(BTN_NOW), week=_(BTN_WEEK), places=_(BTN_PLACES), fav_limit=FAV_LIMIT,
             date=_(BTN_DATE), subs=_(BTN_SUBS), sub_limit=SUB_LIMIT, alerts=_(BTN_ALERTS), alert_limit=ALERT_LIMIT,
             settings=_(BTN_SETTINGS), ping=_(BTN_PING), more=_(BTN_MORE))


COMMANDS = [
    ("start", N_("Начать и показать кнопки")),
    ("weather", N_("Погода сейчас: /weather Город")),
    ("week", N_("Прогноз на неделю: /week Город")),
    ("date", N_("Погода на дату: /date 21.11 Город")),
    ("places", N_("Мои места")),
    ("add", N_("Добавить место: /add Город или /add 51.18 32.83")),
    ("del", N_("Удалить место: /del номер или название")),
    ("subscribe", N_("Рассылка погоды: /subscribe Город 3ч")),
    ("subs", N_("Мои рассылки")),
    ("unsubscribe", N_("Отключить рассылку: /unsubscribe номер|all")),
    ("alerts", N_("Предупреждения: заморозок, гроза, ветер")),
    ("air", N_("Качество воздуха и пыльца: /air Город")),
    ("weekend", N_("Погода на выходные: /weekend Город")),
    ("table", N_("3 дня таблицей: /table Город")),
    ("compare", N_("Сравнить мои места")),
    ("radar", N_("Радар осадков: /radar Город")),
    ("models", N_("ECMWF, ICON и GFS на одном графике")),
    ("review", N_("Итоги недели и точность прогноза")),
    ("dacha", N_("Дача: заморозки, осадки, почва, полив")),
    ("trip", N_("Поездка: прогноз на каждый день")),
    ("settings", N_("Язык, источник погоды и качества воздуха")),
    ("language", N_("Язык: русский, українська, English")),
    ("ping", N_("Проверить связь с сервером")),
    ("help", N_("Справка")),
]


def bot_commands() -> list[BotCommand]:
    """Команды для меню «/» Telegram на языке текущего пользователя."""
    return [BotCommand(command=c, description=_(d)) for c, d in COMMANDS]


# ---------- Ожидание ввода (FSM) ----------

class Input(StatesGroup):
    """Чего бот ждёт от пользователя следующим сообщением."""
    place = State()     # место для «Моих мест»: город, координаты или геолокация
    date = State()      # дата для места из данных состояния
    sub_time = State()  # время рассылки для места из данных состояния
    rename = State()    # новое название места из «Моих мест» (координаты в данных состояния)
    trip = State()      # город (или маршрут) и даты поездки; место из данных состояния, если уже известно


MENU_KEYS = (BTN_GEO, BTN_NOW, BTN_WEEK, BTN_HELP, BTN_PLACES, BTN_DATE, BTN_SUBS, BTN_PING, BTN_ALERTS, BTN_SETTINGS,
             BTN_TRIPS, BTN_MORE)
MENU_BUTTONS = tuple(v for b in MENU_KEYS for v in sorted(variants(b)))  # на всех языках
# Текст, который считается ответом на вопрос бота: не команда и не кнопка меню
INPUT_TEXT = F.text & ~F.text.startswith("/") & ~F.text.in_(MENU_BUTTONS)
KEEP_INPUT = {"keep_input": True}  # флаг обработчиков ввода: состояние они ведут сами


async def skip_old_query(make_request, bot, method):
    """Кнопку нажали, пока бот перезапускался: Telegram уже не принимает ответ на нажатие («query is too old»),
    и обработчик падал на cb.answer(), ничего не сделав. Само действие ещё нужно — ошибку пропускаем."""
    try:
        return await make_request(bot, method)
    except TelegramBadRequest as e:
        if isinstance(method, AnswerCallbackQuery) and "query is too old" in str(e):
            logging.info("нажатие кнопки устарело — выполняю без всплывающего ответа")
            return True
        raise


class CurrentUserMiddleware(BaseMiddleware):
    """Запоминает, чьё сообщение или кнопка обрабатывается (prefs.current_user): по нему клиент
    Open-Meteo берёт модель прогноза, кнопки — источник качества воздуха, а все тексты — язык."""

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user and not user.is_bot:
            prefs.guess_lang(user.id, user.language_code)  # первый раз — язык интерфейса Telegram
        token = current_user.set(user.id if user else None)
        try:
            return await handler(event, data)
        finally:
            current_user.reset(token)


class ResetInputMiddleware(BaseMiddleware):
    """Любой другой обработчик сообщения (команда, кнопка меню, геолокация, город текстом)
    отменяет ожидание ввода — как раньше waiting.pop() в начале каждого обработчика."""

    async def __call__(self, handler, event, data):
        state = data.get("state")
        if state is not None and not get_flag(data, "keep_input"):
            if await state.get_state() is not None:
                await drop_prompt(data.get("bot"), event.chat.id, state)
            await state.clear()
        return await handler(event, data)


async def send_prompt(m: Message, state, text: str) -> None:
    """Вопрос с кнопкой «✖️ Отмена»; прежний вопрос теряет свою кнопку, чтобы в чате не висели старые «Отмена»."""
    await drop_prompt(m.bot, m.chat.id, state)
    sent = await m.answer(text, reply_markup=cancel_markup())  # text уже переведён
    await state.update_data(prompt=sent.message_id)


async def drop_prompt(bot: Bot | None, chat_id: int, state) -> None:
    """Убрать кнопку «Отмена» у последнего вопроса (ввод получен, отменён или задан заново)."""
    prompt = (await state.get_data()).get("prompt")
    if not prompt or bot is None:
        return
    await state.update_data(prompt=None)
    try:
        await bot.edit_message_reply_markup(chat_id=chat_id, message_id=prompt, reply_markup=None)
    except Exception:  # сообщение удалено или уже без кнопок
        pass


def short_name(name: str) -> str:
    """«Бахмач, Черниговская область, Украина» → «Бахмач» (для кнопок и легенд)."""
    return name.split(",")[0].strip() or name


def place_data(place: Place) -> dict:
    return {"place": asdict(place)}


def place_from(data: dict) -> Place | None:
    p = data.get("place")
    return Place(p["name"], p["lat"], p["lon"]) if p else None


def fmt_place(p: Place) -> str:
    return f"{escape(p.name)} ({p.lat:.2f}, {p.lon:.2f})"


def own_name(user_id: int, place: Place) -> Place:
    """Найденное геокодером (или по координатам) место, которое пользователь переименовал в «Моих местах»,
    показываем под его названием: «Бахмач» → «Дача»."""
    i = saved.find(user_id, place.lat, place.lon)
    if i is None or not saved.is_custom(user_id, place.lat, place.lon):
        return place
    return replace(place, name=saved.list(user_id)[i].name)


def place_name(user_id: int, lat: float, lon: float) -> str:
    """Название места для кнопки с координатами: «Мои места», недавние места, рассылки, предупреждения."""
    i = saved.find(user_id, lat, lon)
    if i is not None:
        return saved.list(user_id)[i].name
    name = last_places.known_name(user_id, lat, lon)
    if name:
        return name
    for store in (subs, alerts):
        for r in store._data.get(str(user_id), []):
            try:
                if r.get("name") and (round(float(r["lat"]), 3), round(float(r["lon"]), 3)) == (round(lat, 3),
                                                                                                round(lon, 3)):
                    return r["name"]
            except (KeyError, TypeError, ValueError):
                continue
    return last_places.name_for(user_id, lat, lon)



def forecast_markup(days: int, place: Place) -> InlineKeyboardMarkup:
    other = (7, _("📅 Неделя")) if days == 1 else (1, _("🌤 Сегодня"))
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=_("🔄 Обновить"), callback_data="r" + build_cb(days, place.lat, place.lon)[1:]),
         InlineKeyboardButton(text=other[1], callback_data=build_cb(other[0], place.lat, place.lon))],
        [InlineKeyboardButton(text=_("⭐ В мои места"), callback_data=f"fa:{place.lat:.3f}:{place.lon:.3f}"),
         InlineKeyboardButton(text=_("📆 Другая дата"), callback_data=build_cal_cb("f", place.lat, place.lon))],
        [InlineKeyboardButton(text=_("⏱ По часам"), callback_data=f"hr:{place.lat:.3f}:{place.lon:.3f}"),
         InlineKeyboardButton(text=_("🔔 Подписаться"), callback_data=f"sb:{place.lat:.3f}:{place.lon:.3f}")],
        [InlineKeyboardButton(text=_("🌫 Воздух"), callback_data=f"aq:{place.lat:.3f}:{place.lon:.3f}"),
         InlineKeyboardButton(text=_("🏖 Выходные"), callback_data=f"we:{place.lat:.3f}:{place.lon:.3f}")]
        if prefs.current()["air"] != "off" else  # качество воздуха выключено в /settings
        [InlineKeyboardButton(text=_("🏖 Выходные"), callback_data=f"we:{place.lat:.3f}:{place.lon:.3f}")],
        [InlineKeyboardButton(text=_("📋 Таблица"), callback_data=f"tb:{place.lat:.3f}:{place.lon:.3f}"),
         InlineKeyboardButton(text=_("⚠️ Предупреждения"),
                              callback_data=f"al:new:{place.lat:.3f}:{place.lon:.3f}")],
        [InlineKeyboardButton(text=_("🛰 Радар"), callback_data=f"rd:{place.lat:.3f}:{place.lon:.3f}"),
         InlineKeyboardButton(text=_("🧪 Модели"), callback_data=f"md:{place.lat:.3f}:{place.lon:.3f}")],
        [InlineKeyboardButton(text=_("📈 Итоги недели"), callback_data=f"rv:{place.lat:.3f}:{place.lon:.3f}"),
         InlineKeyboardButton(text=_("🏡 Дача"), callback_data=f"da:{place.lat:.3f}:{place.lon:.3f}")],
        [InlineKeyboardButton(text=_("🧳 Поездка"), callback_data=f"tr:n:{place.lat:.3f}:{place.lon:.3f}")],
    ])



def cancel_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=_("✖️ Отмена"), callback_data="x")]])


def open_places_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=_("⭐ Мои места"),
                                                                       callback_data="pl:list")]])



def render_charts(name: str, data: dict, days: int) -> list[bytes]:
    """Температура/осадки + ветер/влажность (почасово на сутки или по дням)."""
    main_chart = daily_chart(name, data) if days > 1 else hourly_chart(name, data)
    return [main_chart, wind_humidity_chart(name, data, days)]



# (chat_id, id сообщения с кнопками) → id фотографий альбома над ним: для «🔄 Обновить» на месте
album_ids: dict[tuple[int, int], list[int]] = {}
ALBUM_MEMORY = 300


def fits_caption(text: str) -> bool:
    """Влезет ли текст в подпись к фото (1024). Telegram считает эмодзи за два знака, а теги — нет."""
    return len(text) <= 1024 and len(unescape(re.sub(r"<[^>]+>", "", text)).encode("utf-16-le")) // 2 <= 1024


def _album_media(text: str, pngs: list[bytes]) -> list[InputMediaPhoto]:
    fits = fits_caption(text)
    return [InputMediaPhoto(media=BufferedInputFile(png, filename=f"weather{i}.png"),
                            caption=text if i == 0 and fits else None)
            for i, png in enumerate(pngs)]


async def send_album(m: Message, text: str, pngs: list[bytes] | None, markup, short: str):
    """Альбом с подписью-текстом; кнопки — отдельным коротким сообщением (альбом их не несёт)."""
    if not pngs:
        await m.answer(text, reply_markup=markup)
        return
    photos = await m.answer_media_group(_album_media(text, pngs))
    buttons = await m.answer(short if fits_caption(text) else text, reply_markup=markup)
    try:
        album_ids[(buttons.chat.id, buttons.message_id)] = [p.message_id for p in photos]
        while len(album_ids) > ALBUM_MEMORY:
            album_ids.pop(next(iter(album_ids)))
    except AttributeError:  # подменённые сообщения в тестах
        pass


_norm_tasks: dict[str, asyncio.Task] = {}


async def norm_line(place: Place, day: date | None, daily: dict, wait: float = 6) -> str | None:
    """Строка «как обычно в этот день». Первый расчёт для места долгий (архив за 30 лет):
    ждём не дольше wait секунд, дальше расчёт докачивается в фоне и пригодится в следующий раз."""
    if day is None:
        return None
    norm = normals.cached(place.lat, place.lon)
    if norm is None:
        from normals import place_key

        key = place_key(place.lat, place.lon)
        task = _norm_tasks.get(key)
        if task is None or task.done():
            task = _norm_tasks[key] = asyncio.create_task(normals.load(client, place.lat, place.lon))
        try:
            norm = await asyncio.wait_for(asyncio.shield(task), wait)
        except asyncio.TimeoutError:
            return None
        except Exception:
            logging.exception("normals error")
            return None
    tmax, tmin = (daily.get("temperature_2m_max") or [None])[0], (daily.get("temperature_2m_min") or [None])[0]
    return norm_text(norm, day, tmax, tmin)


async def add_geomag(data: dict, wait: float = 5) -> dict:
    """Магнитная обстановка (NOAA Kp) в data["geomag"]; NOAA не ответил — без неё."""
    import geomag

    try:
        rows = await asyncio.wait_for(geomag.safe_fetch(client.session), wait)
    except asyncio.TimeoutError:
        rows = None
    data["geomag"] = geomag.for_data(rows, data)
    return data


_year_ago: dict[tuple, dict] = {}  # (широта, долгота, дата) → архив год назад; прошлое не меняется
YEAR_AGO_MEMORY = 500


async def add_year_ago(data: dict, place: Place, wait: float = 4) -> dict:
    """Погода в этот день год назад (архив Open-Meteo) в data["year_ago"]; архив не ответил — без неё."""
    days = (data.get("daily") or {}).get("time") or []
    if not days:
        return data
    key = (round(place.lat, 2), round(place.lon, 2), days[0])
    if key not in _year_ago:
        try:
            got = await asyncio.wait_for(client.fetch_year_ago(place, date.fromisoformat(days[0])), wait)
        except Exception as e:  # таймаут, сбой архива, подменённый клиент в тестах
            logging.warning("год назад: архив не ответил (%s)", type(e).__name__)
            return data
        _year_ago[key] = got
        while len(_year_ago) > YEAR_AGO_MEMORY:
            _year_ago.pop(next(iter(_year_ago)))
    data["year_ago"] = _year_ago[key]
    return data


async def build_weather(place: Place, days: int, header: str = "", data: dict | None = None):
    """Данные для ответа: (data, текст, картинки или None, короткая подпись для сообщения с кнопками)."""
    if data is None:
        data = await client.fetch(place, days)
    if days == 1 and "geomag" not in data:
        await asyncio.gather(add_geomag(data), add_year_ago(data, place))
    text = header + format_forecast(escape(place.name), data, days)
    model = prefs.current()["model"]
    if data.get("source") == "mean":
        text += f"\n<i>{ensemble.note(data)}</i>"
    elif data.get("source") == "mean_failed":
        text += "\n" + _("<i>Модели для среднего сейчас не ответили — показан прогноз «Авто»</i>")
    elif data.get("source") == "owm":
        text += "\n" + _("<i>Источник: OpenWeatherMap (дальше 5 дней — Open-Meteo)</i>")
    elif data.get("source") == "owm_failed":
        text += "\n" + _("<i>OpenWeatherMap сейчас не ответил — показан прогноз Open-Meteo</i>")
    elif model == "owm":
        text += "\n" + _("<i>Прогноз Open-Meteo: OpenWeatherMap не даёт прогноза на отдельные даты</i>")
    elif model == "mean":
        text += "\n" + _("<i>Прогноз на дату — «Авто» Open-Meteo</i>")
    elif model != "best_match":
        text += "\n" + _("<i>Модель прогноза: {m}</i>", m=model_label(model))
    if days == 1:
        line = await norm_line(place, date.fromisoformat(data["daily"]["time"][0]) if data.get("daily") else None,
                               data.get("daily") or {})
        if line:
            text += "\n" + line
    try:
        text += "\n\n" + astro_text(place.lat, place.lon, data)
    except Exception:
        logging.exception("astro error")
    try:
        pngs = await asyncio.to_thread(render_charts, place.name, data, days)
    except Exception:
        logging.exception("chart error")
        pngs = None
    short = (_("📍 {name} — прогноз на сегодня", name=escape(place.name)) if days == 1
             else _("📍 {name} — прогноз на 7 дней", name=escape(place.name)))
    return data, text, pngs, short


async def send_weather(m, place: Place, days: int, user_id: int | None = None, header: str = "",
                       data: dict | None = None):
    """Текст прогноза (+ солнце и луна), альбом из двух графиков и inline-кнопки."""
    _data, text, pngs, short = await build_weather(place, days, header, data)
    if user_id is not None:
        last_places.set(user_id, place)
    await send_album(m, text, pngs, forecast_markup(days, place), short)


async def refresh_weather(msg: Message, place: Place, days: int, user_id: int) -> bool:
    """Перерисовать прогноз в тех же сообщениях. False — не получилось (старое сообщение и т. п.)."""
    ids = album_ids.get((msg.chat.id, msg.message_id))
    data, text, pngs, short = await build_weather(place, days)
    last_places.set(user_id, place)
    stamp = (data.get("current") or {}).get("time", "")[11:16]
    stamp = "\n" + _("<i>обновлено в {t} по местному времени</i>", t=stamp) if stamp else ""
    markup = forecast_markup(days, place)
    if not pngs and not ids:  # прогноз без картинок: всё в одном сообщении
        await msg.edit_text(text + stamp, reply_markup=markup)
        return True
    if not pngs or not ids or len(ids) != len(pngs):
        return False
    for mid, media in zip(ids, _album_media(text, pngs)):
        await msg.bot.edit_message_media(media=media, chat_id=msg.chat.id, message_id=mid)
    await msg.edit_text((short if fits_caption(text) else text) + stamp, reply_markup=markup)
    return True



async def reply_for_place(m: Message, place: Place, days: int, user_id: int):
    try:
        await send_weather(m, place, days, user_id)
    except Exception:
        logging.exception("weather error")
        await m.answer(_("Не удалось получить погоду, попробуйте чуть позже 🙏"))


async def reply_for_last(m: Message, days: int):
    place = last_places.get(m.from_user.id)
    if not place:
        await m.answer(_(NO_PLACE), reply_markup=keyboard())
        return
    await reply_for_place(m, place, days, m.from_user.id)


def choice_markup(choice_id: int, places: list[Place]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"📍 {p.name}"[:64], callback_data=f"pk:{choice_id}:{i}")]
            for i, p in enumerate(places)]
    rows.append([InlineKeyboardButton(text=_("✖️ Отмена"), callback_data="x")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def with_place(m: Message, user_id: int, query: str, action: PlaceAction) -> bool:
    """Координаты или название города → action(target, place).

    Если одноимённых мест несколько, показывает кнопки и выполняет action после выбора.
    Возвращает False, если место не нашлось (пользователю уже сказано).
    """
    query = query.strip()
    coords = parse_coords(query)
    if coords:
        lat, lon, name = coords
        place = Place(name, lat, lon) if name else own_name(user_id, Place(coords_name(lat, lon), lat, lon))
        await action(m, place)
        return True
    try:
        places, obvious = await client.find_cities(query)
    except Exception:
        logging.exception("geocoding error")
        await m.answer(_("Не удалось найти место, попробуйте чуть позже 🙏"))
        return False
    if not places:
        await m.answer(_("Не нашёл «{q}» ни среди городов, ни на карте OpenStreetMap 🤷 Проверьте написание.",
                         q=escape(query)))
        return False
    if obvious:
        await action(m, own_name(user_id, places[0]))
        return True
    choice_id = next(choice_ids)
    choices[user_id] = (choice_id, places, action)
    await m.answer(_("🔎 Нашёл несколько мест «{q}». Какое нужно?", q=escape(query)),
                   reply_markup=choice_markup(choice_id, places))
    return True



# ---------- Рассылка по расписанию ----------

class ChatTarget:
    """Минимальная замена Message для отправки без входящего сообщения (рассылка)."""

    def __init__(self, bot: Bot, chat_id: int):
        self.bot, self.chat_id = bot, chat_id

    async def answer(self, text: str, reply_markup=None):
        return await self.bot.send_message(self.chat_id, text, reply_markup=reply_markup)

    async def answer_media_group(self, media):
        return await self.bot.send_media_group(self.chat_id, media)



# ---------- Воздух, выходные, сравнение мест ----------

async def for_city(m: Message, query: str, action: PlaceAction):
    """Город из команды или, если его нет, последнее место пользователя."""
    query = (query or "").strip()
    if query:
        await with_place(m, m.from_user.id, query, action)
        return
    place = last_places.get(m.from_user.id)
    if not place:
        await m.answer(_(NO_PLACE), reply_markup=keyboard())
        return
    await action(m, place)


def back_markup(place: Place) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=_("🌤 Сейчас"), callback_data=build_cb(1, place.lat, place.lon)),
        InlineKeyboardButton(text=_("📅 Неделя"), callback_data=build_cb(7, place.lat, place.lon))]])




