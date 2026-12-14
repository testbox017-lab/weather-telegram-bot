"""Сценарии с ожиданием ввода через настоящий диспетчер aiogram (роутеры, FSM, middleware).

Telegram подменён сессией, которая записывает запросы бота, Open-Meteo — FakeClient.
"""
import os
import tempfile
from datetime import date, datetime, timedelta, timezone

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
from aiogram import Bot  # noqa: E402
from aiogram.client.session.base import BaseSession  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402
from aiogram.methods import EditMessageReplyMarkup, EditMessageText, GetMe, SendMediaGroup  # noqa: E402
from aiogram.types import CallbackQuery, Chat, Location, Message, Update, User  # noqa: E402

import bot as entry  # noqa: E402
import core  # noqa: E402
from core import BTN_NOW, Input  # noqa: E402
from dates import build_cal_cb, today as local_today  # noqa: E402
from handlers import dates as dates_router, subs as subs_router, weather as weather_router  # noqa: E402
from weather import Place  # noqa: E402

UID = 4242
USER = User(id=UID, is_bot=False, first_name="Dmitry")
CHAT = Chat(id=UID, type="private")
DP = entry.build_dispatcher()  # роутеры подключаются к диспетчеру один раз
BAKHMACH = Place("Бахмач, Черниговская область, Украина", 51.18, 32.83)


class FakeSession(BaseSession):
    """Вместо HTTP к Telegram: запоминает методы и отвечает правдоподобными объектами."""

    def __init__(self):
        super().__init__()
        self.calls, self._id = [], 1000

    def _msg(self, text=None):
        self._id += 1
        return Message(message_id=self._id, date=datetime.now(timezone.utc), chat=CHAT, text=text)

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        if isinstance(method, GetMe):
            return User(id=1, is_bot=True, first_name="bot", username="test_bot")
        if isinstance(method, SendMediaGroup):
            return [self._msg() for _ in method.media]
        if hasattr(method, "chat_id"):
            return self._msg(getattr(method, "text", None))
        return True

    async def stream_content(self, *args, **kwargs):
        yield b""

    async def close(self):
        pass

    def texts(self):
        return [m.text for m in self.calls if getattr(m, "text", None)]


class FakeClient:
    async def find_cities(self, query):
        return ([BAKHMACH], True) if query.startswith("Бахмач") else ([], False)

    async def timezone(self, place):
        return "Europe/Kyiv"

    async def localized_name(self, place):
        return "Бахмач, Чернігівська область, Україна" if place.name == BAKHMACH.name else None


@pytest.fixture
def tg(monkeypatch, tmp_path):
    for name, cls in (("saved", core.Favorites), ("last_places", core.LastPlaces), ("subs", core.Subscriptions),
                      ("prefs", core.Prefs)):
        store = cls(tmp_path / f"{name}.json")
        monkeypatch.setattr(core, name, store)
        for mod in (dates_router, subs_router, weather_router, entry.places, entry.settings):
            if hasattr(mod, name):
                monkeypatch.setattr(mod, name, store)
    monkeypatch.setattr(core, "client", FakeClient(), raising=False)
    session = FakeSession()
    tg_bot = Bot("42:TEST", session=session)
    dp = DP
    dp.fsm.storage = MemoryStorage()  # каждый тест — с чистым состоянием
    n = iter(range(1, 10_000))

    async def send(text=None, location=None, user=None):
        msg = Message(message_id=next(n), date=datetime.now(timezone.utc), chat=CHAT, from_user=user or USER, text=text,
                      location=Location(latitude=location[0], longitude=location[1]) if location else None)
        await dp.feed_update(tg_bot, Update(update_id=next(n), message=msg))

    async def press(data):
        msg = Message(message_id=next(n), date=datetime.now(timezone.utc), chat=CHAT, text="кнопки")
        cb = CallbackQuery(id=str(next(n)), from_user=USER, chat_instance="ci", data=data, message=msg)
        await dp.feed_update(tg_bot, Update(update_id=next(n), callback_query=cb))

    async def state():
        return await dp.fsm.get_context(tg_bot, chat_id=UID, user_id=UID).get_state()

    class T:
        pass

    t = T()
    t.send, t.press, t.state, t.session = send, press, state, session
    return t


@pytest.fixture
def recorded(monkeypatch):
    """Подменяет отправку погоды: проверяем маршрутизацию, а не графики."""
    got = []

    async def city(m, query, days):
        got.append(("city", query, days))

    async def last(m, days):
        got.append(("last", days))

    async def day(m, place, d, user_id):
        got.append(("day", place, d))

    monkeypatch.setattr(weather_router, "reply_for_city", city)
    monkeypatch.setattr(weather_router, "reply_for_last", last)
    monkeypatch.setattr(dates_router, "send_day", day)
    return got


@pytest.mark.asyncio
async def test_add_place_retry_then_saved(tg, recorded):
    await tg.send("/add")
    assert await tg.state() == Input.place.state
    await tg.send("Абырвалг")  # не нашлось — бот ждёт дальше
    assert "Не нашёл" in tg.session.texts()[-1]
    assert await tg.state() == Input.place.state
    await tg.send("Бахмач")
    assert [p.name for p in core.saved.list(UID)] == [BAKHMACH.name]
    assert await tg.state() is None
    assert not recorded  # текст ушёл в «Мои места», а не в погоду


@pytest.mark.asyncio
async def test_add_place_by_location(tg):
    await tg.press("pl:add")
    await tg.send(location=(50.45, 30.52))
    assert [(p.lat, p.lon) for p in core.saved.list(UID)] == [(50.45, 30.52)]
    assert await tg.state() is None


@pytest.mark.asyncio
async def test_menu_button_cancels_input(tg, recorded):
    await tg.send("/add")
    await tg.send(BTN_NOW)
    assert recorded == [("last", 1)] and await tg.state() is None
    await tg.send("Бахмач")  # теперь это просто город
    assert recorded[-1] == ("city", "Бахмач", 1) and not core.saved.list(UID)


@pytest.mark.asyncio
async def test_known_command_cancels_unknown_keeps(tg, recorded):
    await tg.send("/add")
    await tg.send("/nosuchcommand")  # неизвестную команду бот не обрабатывает — ожидание остаётся
    assert await tg.state() == Input.place.state
    await tg.send("/places")
    assert await tg.state() is None


@pytest.mark.asyncio
async def test_location_while_waiting_for_date_shows_weather(tg, monkeypatch):
    got = []

    async def fake_reply(m, place, days, user_id):
        got.append(place.name)

    monkeypatch.setattr(weather_router, "reply_for_place", fake_reply)
    await tg.press(build_cal_cb("i", 51.18, 32.83))
    await tg.send(location=(51.18, 32.83))
    assert got == ["Ваше местоположение"] and await tg.state() is None


@pytest.mark.asyncio
async def test_date_input(tg, recorded):
    await tg.press(build_cal_cb("i", 51.18, 32.83))
    assert await tg.state() == Input.date.state and "Напишите дату" in tg.session.texts()[-1]
    await tg.send("тридцатое февраля")
    assert "Не понял дату" in tg.session.texts()[-1] and await tg.state() == Input.date.state
    await tg.send("21.11")
    kind, place, day = recorded[-1]
    assert kind == "day" and (place.lat, place.lon) == (51.18, 32.83)
    assert (day.day, day.month) == (21, 11) and day >= local_today().replace(day=1, month=1)
    assert await tg.state() is None


@pytest.mark.asyncio
async def test_cancel_button(tg, recorded):
    await tg.press(build_cal_cb("i", 51.18, 32.83))
    await tg.press("x")
    assert await tg.state() is None
    await tg.send("Бахмач")  # уже не ответ на «Напишите дату»: обычный текст — город
    assert recorded == [("city", "Бахмач", 1)]


@pytest.mark.asyncio
async def test_custom_subscription_time(tg):
    await tg.press("si:0:51.180:32.830")
    assert await tg.state() == Input.sub_time.state
    await tg.send("полвосьмого")
    assert "Не понял время" in tg.session.texts()[-1] and await tg.state() == Input.sub_time.state
    await tg.send("07:30")
    items = core.subs.list(UID)
    assert len(items) == 1 and items[0]["sched"]["times"] == ["07:30"]
    assert "Рассылка включена" in tg.session.texts()[-1] and await tg.state() is None


@pytest.mark.asyncio
async def test_retry_removes_old_cancel_button(tg, recorded):
    await tg.press(build_cal_cb("i", 51.18, 32.83))
    first = tg.session._id  # «Напишите дату» с кнопкой «Отмена»
    await tg.send("абв")
    await tg.send("21.11")
    dropped = [c.message_id for c in tg.session.calls if isinstance(c, EditMessageReplyMarkup)]
    assert len(dropped) == 2 and dropped[0] == first < dropped[1]  # первый вопрос, потом повторный


@pytest.mark.asyncio
async def test_menu_button_drops_prompt(tg, recorded):
    await tg.send("/add")
    await tg.send(BTN_NOW)
    assert any(isinstance(c, EditMessageReplyMarkup) for c in tg.session.calls)


@pytest.mark.asyncio
async def test_delete_place_asks_confirmation(tg):
    core.saved.add(UID, BAKHMACH)
    await tg.press("pl:ask:0")
    ask = [c for c in tg.session.calls if isinstance(c, EditMessageText)][-1]
    assert "Удалить «Бахмач" in ask.text and core.saved.list(UID)
    await tg.press("pl:rm:0")
    assert not core.saved.list(UID)


@pytest.mark.asyncio
async def test_delete_confirm_removes_shown_place_even_if_list_changed(tg):
    """«Да, удалить» удаляет то место, о котором спрашивали, даже если номера сдвинулись."""
    core.saved.add(UID, Place("Дача", 50.0, 30.0))
    core.saved.add(UID, BAKHMACH)
    await tg.press("pl:ask:1")
    ask = [c for c in tg.session.calls if isinstance(c, EditMessageText)][-1]
    yes = ask.reply_markup.inline_keyboard[0][0].callback_data
    assert yes == "pl:rm:51.180:32.830"
    core.saved.remove(UID, 0)  # тем временем «Дачу» удалили — Бахмач стал первым
    await tg.press(yes)
    assert not core.saved.list(UID)


@pytest.mark.asyncio
async def test_new_subscription_asks_place(tg):
    core.saved.add(UID, BAKHMACH)
    core.saved.add(UID, Place("Нежин, Черниговская область, Украина", 51.05, 31.89))
    await tg.press("su:new")
    assert "Для какого места" in tg.session.texts()[-1]
    buttons = [b.text for row in tg.session.calls[-1].reply_markup.inline_keyboard for b in row]
    assert any("Бахмач" in t for t in buttons) and any("Нежин" in t for t in buttons)


@pytest.mark.asyncio
async def test_subs_buttons_use_short_names(tg):
    core.subs.add(UID, BAKHMACH, {"hours": 12}, "Europe/Kyiv", datetime.now(timezone.utc))
    await tg.send("/subs")
    buttons = [b.text for row in tg.session.calls[-1].reply_markup.inline_keyboard for b in row]
    assert "❌ 1. Бахмач — каждые 12 ч" in buttons


@pytest.mark.asyncio
async def test_settings_choose_model_and_air(tg):
    await tg.send("/settings")
    assert "✅ <b>Авто</b>" in tg.session.texts()[-1]
    await tg.press("cfg:model:ecmwf_ifs025")
    await tg.press("cfg:air:off")
    p = core.prefs.get(UID)
    assert (p["model"], p["air"]) == ("ecmwf_ifs025", "off")
    edited = [c for c in tg.session.calls if isinstance(c, EditMessageText)][-1]
    assert "✅ <b>ECMWF</b>" in edited.text and "✅ <b>Выключено</b>" in edited.text
    await tg.press("cfg:model:nonsense")
    assert core.prefs.get(UID)["model"] == "ecmwf_ifs025"


@pytest.mark.asyncio
async def test_air_off_hides_button_and_command(tg):
    from prefs import current_user

    core.prefs.set(UID, "air", "off")
    await tg.press("aq:51.180:32.830")
    assert "Качество воздуха выключено" in tg.session.texts()[-1]
    token = current_user.set(UID)
    try:
        buttons = [b.text for row in core.forecast_markup(1, BAKHMACH).inline_keyboard for b in row]
    finally:
        current_user.reset(token)
    assert "🌫 Воздух" not in buttons and "🏖 Выходные" in buttons
    assert "🌫 Воздух" in [b.text for row in core.forecast_markup(1, BAKHMACH).inline_keyboard for b in row]


@pytest.mark.asyncio
async def test_handlers_see_current_user_model(tg, monkeypatch):
    """Middleware ставит current_user — клиент Open-Meteo берёт модель пользователя."""
    seen = []

    async def fake_reply(m, place, days, user_id):
        seen.append(core.prefs.current()["model"])

    monkeypatch.setattr(weather_router, "reply_for_place", fake_reply)
    core.prefs.set(UID, "model", "gfs_seamless")
    await tg.send(location=(51.18, 32.83))
    assert seen == ["gfs_seamless"]


@pytest.mark.asyncio
async def test_table_button(tg, monkeypatch):
    from tests.test_table import data as table_data

    asked = []

    async def fetch(place, days):
        asked.append(days)
        return table_data()

    monkeypatch.setattr(core.client, "fetch", fetch, raising=False)
    await tg.press("tb:51.180:32.830")
    assert asked == [4] and "<pre>" in tg.session.texts()[-1]


@pytest.mark.asyncio
async def test_settings_short_fields(tg):
    await tg.press("cfg:short:pressure")
    assert "pressure" in core.prefs.get(UID)["short"]
    edited = [c for c in tg.session.calls if isinstance(c, EditMessageText)][-1]
    assert "✅ Давление" in [b.text for row in edited.reply_markup.inline_keyboard for b in row]


@pytest.mark.asyncio
async def test_models_review_radar_buttons(tg, monkeypatch, tmp_path):
    from aiogram.methods import SendPhoto

    import radar
    from handlers import extras
    from review import ForecastLog
    from tests.test_radar_models_review import models_data, nowcast, past_resp

    monkeypatch.setattr(core, "forecast_log", ForecastLog(tmp_path / "log.json"))

    async def fetch_models(place, models, days):
        return models_data()

    async def fetch_past(place, days):
        return past_resp()

    async def fetch_nowcast(place):
        return nowcast([0, 0.5])

    async def image(session, lat, lon):
        return b"\x89PNG fake", datetime(2026, 11, 15, 8, 0, tzinfo=timezone.utc)

    for name, fn in (("fetch_models", fetch_models), ("fetch_past", fetch_past), ("fetch_nowcast", fetch_nowcast)):
        monkeypatch.setattr(core.client, name, fn, raising=False)
    monkeypatch.setattr(core.client, "session", None, raising=False)
    monkeypatch.setattr(extras, "radar_image", image)
    await tg.press("md:51.180:32.830")
    assert "что говорят разные модели" in tg.session.texts()[-1]
    await tg.press("rv:51.180:32.830")
    assert "итоги недели" in tg.session.texts()[-1]
    await tg.press("rd:51.180:32.830")
    photo = [c for c in tg.session.calls if isinstance(c, SendPhoto)][-1]
    assert "снимок 08:00" in photo.caption and "начнётся около 10:15" in photo.caption
    assert radar.RING_KM == 50


@pytest.mark.asyncio
async def test_settings_review_toggle(tg):
    await tg.press("cfg:review:off")
    assert core.prefs.get(UID)["review"] == "off"
    assert "ИТОГИ НЕДЕЛИ" in tg.session.texts()[-1]


@pytest.mark.asyncio
async def test_language_switch(tg, recorded):
    from aiogram.methods import SendMessage, SetMyCommands

    await tg.send("/language")
    assert tg.session.texts()[-1].startswith("🌐")
    await tg.press("cfg:lang:en")
    assert core.prefs.get(UID)["lang"] == "en"
    sent = [c for c in tg.session.calls if isinstance(c, SendMessage)][-1]
    assert sent.text.startswith("✅ Language: English")
    assert sent.reply_markup.keyboard[0][1].text == "🌤 Weather now"  # меню — уже по-английски
    cmds = [c for c in tg.session.calls if isinstance(c, SetMyCommands)][-1]
    assert cmds.scope.chat_id == UID and "Weather now" in cmds.commands[1].description
    await tg.send("🌤 Weather now")  # кнопки узнаются на новом языке…
    await tg.send("🌤 Погода сейчас")  # …и на старом (клавиатура в чате могла не обновиться)
    assert recorded == [("last", 1), ("last", 1)]
    await tg.send("/help")
    assert tg.session.texts()[-2].startswith("I show the weather")  # справка — в двух сообщениях
    await tg.press("cfg:lang:uk")
    assert "Мова: Українська" in tg.session.texts()[-1] or "МОВА" in tg.session.texts()[-1]
    await tg.send("/settings")
    assert "Налаштування" in tg.session.texts()[-1]
    await tg.press("cfg:lang:ru")
    await tg.send("/help")
    assert tg.session.texts()[-2].startswith("Я показываю погоду")


@pytest.mark.asyncio
async def test_language_input_words(tg, recorded):
    """Ответы на вопросы бота понимаются и по-украински, и по-английски."""
    await tg.press("cfg:lang:en")
    await tg.press(build_cal_cb("i", 51.18, 32.83))
    await tg.send("tomorrow")
    assert recorded[-1][0] == "day" and recorded[-1][2] == local_today() + timedelta(days=1)


@pytest.mark.asyncio
async def test_start_offers_language_and_guesses_from_telegram(tg, recorded):
    """Новый пользователь с украинским Telegram сразу получает украинский; /start показывает выбор языка."""
    from aiogram.methods import SendMessage, SetMyCommands

    await tg.send("/start", user=User(id=UID, is_bot=False, first_name="Дмитро", language_code="uk-UA"))
    assert core.prefs.get(UID)["lang"] == "uk"
    sent = [c for c in tg.session.calls if isinstance(c, SendMessage)]
    assert sent[-3].text.startswith("Привіт, Дмитро!")  # привет и справка — в двух сообщениях, потом язык
    assert sent[-1].text.startswith("🌐")
    codes = [b[0].callback_data for b in sent[-1].reply_markup.inline_keyboard]
    assert codes == ["cfg:lang:ru", "cfg:lang:uk", "cfg:lang:en"]
    assert sent[-1].reply_markup.inline_keyboard[1][0].text.startswith("✅")
    cmds = [c for c in tg.session.calls if isinstance(c, SetMyCommands)][-1]
    assert cmds.scope.chat_id == UID and "Погода зараз" in cmds.commands[1].description
    await tg.press("cfg:lang:ru")  # выбор вручную важнее языка Telegram
    assert core.prefs.get(UID)["lang"] == "ru"


@pytest.mark.asyncio
async def test_language_switch_renames_places(tg, recorded):
    core.saved.add(UID, BAKHMACH)
    core.saved.add(UID, Place("Дача", 50.0, 30.0))
    await tg.press("cfg:lang:uk")
    assert [p.name for p in core.saved.list(UID)] == ["Бахмач, Чернігівська область, Україна", "Дача"]
    assert tg.session.texts()[-2] == "📍 Назви місць тепер теж цією мовою: 1"


@pytest.fixture
def stores(tg, monkeypatch, tmp_path):
    alerts = core.Alerts(tmp_path / "alerts.json")
    monkeypatch.setattr(core, "alerts", alerts)
    return alerts


@pytest.mark.asyncio
async def test_rename_place_everywhere(tg, stores, recorded):
    core.saved.add(UID, BAKHMACH)
    core.subs.add(UID, BAKHMACH, {"times": ["07:00"]}, "Europe/Kyiv", datetime.now(timezone.utc))
    stores.add(UID, BAKHMACH)
    core.last_places.set(UID, BAKHMACH)
    await tg.send("/places")
    assert "pl:ren" in [b.callback_data for row in tg.session.calls[-1].reply_markup.inline_keyboard for b in row]
    await tg.press("pl:ren")
    pick = [c for c in tg.session.calls if isinstance(c, EditMessageText)][-1]
    assert pick.reply_markup.inline_keyboard[0][0].callback_data == "pl:rn:51.180:32.830"
    await tg.press("pl:rn:51.180:32.830")
    assert await tg.state() == Input.rename.state
    assert "новое название для «Бахмач" in tg.session.texts()[-1]
    await tg.send("x" * 41)  # слишком длинно — ждём дальше
    assert await tg.state() == Input.rename.state
    await tg.send("  Дом   <b>родной</b> ")
    assert await tg.state() is None and not recorded  # текст не ушёл в погоду
    new = "Дом <b>родной</b>"
    assert [p.name for p in core.saved.list(UID)] == [new]
    assert core.subs.list(UID)[0]["name"] == new
    assert stores.list(UID)[0]["name"] == new
    assert core.last_places.get(UID).name == new
    assert core.place_name(UID, 51.18, 32.83) == new
    assert any("Переименовано" in t and "Дом &lt;b&gt;родной&lt;/b&gt;" in t for t in tg.session.texts())


@pytest.mark.asyncio
async def test_rename_rejects_taken_name_and_survives_language_switch(tg, stores):
    core.saved.add(UID, BAKHMACH)
    core.saved.add(UID, Place("Дача", 50.0, 30.0))
    await tg.press("pl:rn:51.180:32.830")
    await tg.send("дача")
    assert "уже занято" in tg.session.texts()[-1] and await tg.state() == Input.rename.state
    await tg.send(BAKHMACH.name)  # оставить имя как есть, но своим — геокодер его больше не переводит
    assert await tg.state() is None
    await tg.press("cfg:lang:uk")  # смена языка своё название не трогает
    assert [p.name for p in core.saved.list(UID)] == [BAKHMACH.name, "Дача"]


@pytest.mark.asyncio
async def test_rename_place_deleted_meanwhile(tg, stores):
    core.saved.add(UID, BAKHMACH)
    await tg.press("pl:rn:51.180:32.830")
    core.saved.remove(UID, 0)
    await tg.send("Дача")
    assert await tg.state() is None and "уже нет" in tg.session.texts()[-1] and not core.saved.list(UID)
    await tg.press("pl:rn:51.180:32.830")
    assert await tg.state() is None


@pytest.mark.asyncio
async def test_renamed_place_shown_under_own_name(tg, stores, monkeypatch):
    """Город текстом, координаты или кнопка выбора — если место переименовано, везде «Дача»."""
    core.saved.add(UID, BAKHMACH)
    core.saved.rename(UID, BAKHMACH.lat, BAKHMACH.lon, "Дача")
    got = []

    async def fake_reply(m, place, days, user_id):
        got.append(place.name)

    monkeypatch.setattr(weather_router, "reply_for_place", fake_reply)
    await tg.send("Бахмач")
    await tg.send("51.18, 32.83")
    await tg.send("51.18, 32.83 Поле")  # своё имя в запросе важнее
    await tg.send("50.0, 30.0")  # чужая точка — как раньше
    assert got == ["Дача", "Дача", "Поле", "Точка 50.00, 30.00"]


@pytest.mark.asyncio
async def test_dacha_button_and_failure(tg, monkeypatch):
    from tests.test_compare_dacha import garden

    async def fetch_dacha(place):
        return garden(moist=0.1)

    monkeypatch.setattr(core.client, "fetch_dacha", fetch_dacha, raising=False)
    await tg.press("da:51.180:32.830")
    sent = [c for c in tg.session.calls if getattr(c, "text", None)][-1]
    assert sent.text.startswith("🏡 <b>Дача") and "Нужен полив" in sent.text
    cbs = [b.callback_data for row in sent.reply_markup.inline_keyboard for b in row]
    assert cbs[:2] == ["da:51.180:32.830", "al:new:51.180:32.830"]

    async def broken(place):
        raise RuntimeError("down")

    monkeypatch.setattr(core.client, "fetch_dacha", broken, raising=False)
    await tg.press("da:51.180:32.830")
    assert "данные для дачи" in tg.session.texts()[-1]


@pytest.fixture
def forecast(monkeypatch):
    """FakeClient.fetch: прогноз с дождём сегодня в 18:00 (по данным test_ask)."""
    from tests.test_ask import data

    asked = []

    async def fetch(place, days=1):
        asked.append((place.name, days))
        return data(rain_at={18})

    monkeypatch.setattr(core.client, "fetch", fetch, raising=False)
    return asked


@pytest.mark.asyncio
async def test_question_uses_last_place(tg, forecast, recorded):
    core.last_places.set(UID, BAKHMACH)
    await tg.send("будет ли дождь в 18:00?")
    assert not recorded  # не ушло в поиск города
    assert tg.session.texts()[-1].startswith("📍 Бахмач, сегодня в 18:00: ☔ да, будет дождь")


@pytest.mark.asyncio
async def test_question_with_place_in_locative(tg, forecast, recorded):
    await tg.send("Будет ли дождь в Бахмаче в 18:00?")  # «Бахмаче» → геокодер «Бахмач»
    assert forecast and forecast[0][0] == BAKHMACH.name
    assert "☔" in tg.session.texts()[-1]
    assert core.last_places.get(UID).name == BAKHMACH.name


@pytest.mark.asyncio
async def test_question_unknown_place_and_no_last_place(tg, forecast, recorded):
    await tg.send("будет ли дождь в Абырвалге?")
    assert "Не нашёл место «Абырвалге»" in tg.session.texts()[-1]
    await tg.send("будет ли дождь завтра?")
    assert "Напишите название города" in tg.session.texts()[-1] and not forecast


@pytest.mark.asyncio
async def test_city_still_goes_to_lookup(tg, forecast, recorded):
    await tg.send("Бахмач")
    assert recorded == [("city", "Бахмач", 1)] and not forecast


async def send_voice(tg_fixture, monkeypatch, recognized, duration=3):
    """Голосовое: скачивание и Whisper подменены, проверяем, что текст идёт дальше как вопрос или город."""
    import io

    from aiogram.types import Voice

    import stt

    async def download(self, file, *args, **kwargs):
        return io.BytesIO(b"OggS")

    async def transcribe(audio, lang):
        assert audio == b"OggS"
        return recognized

    monkeypatch.setattr(Bot, "download", download)
    monkeypatch.setattr(stt, "enabled", lambda: True)
    monkeypatch.setattr(stt, "transcribe", transcribe)
    msg = Message(message_id=77, date=datetime.now(timezone.utc), chat=CHAT, from_user=USER,
                  voice=Voice(file_id="v", file_unique_id="v", duration=duration))
    await DP.feed_update(Bot("42:TEST", session=tg_fixture.session), Update(update_id=77, message=msg))


@pytest.mark.asyncio
async def test_voice_question(tg, forecast, recorded, monkeypatch):
    core.last_places.set(UID, BAKHMACH)
    await send_voice(tg, monkeypatch, " Будет ли дождь в 18:00?")
    texts = tg.session.texts()
    assert texts[-2] == "🎙 <i>Будет ли дождь в 18:00?</i>" and "☔ да, будет дождь" in texts[-1]


@pytest.mark.asyncio
async def test_voice_city_and_too_long(tg, forecast, recorded, monkeypatch):
    await send_voice(tg, monkeypatch, "Бахмач.")
    assert recorded == [("city", "Бахмач", 1)]
    await send_voice(tg, monkeypatch, "Бахмач.", duration=90)
    assert "Слишком длинное" in tg.session.texts()[-1]


@pytest.mark.asyncio
async def test_voice_disabled(tg, monkeypatch):
    import stt

    monkeypatch.setattr(stt, "enabled", lambda: False)
    msg = Message(message_id=78, date=datetime.now(timezone.utc), chat=CHAT, from_user=USER,
                  voice={"file_id": "v", "file_unique_id": "v", "duration": 2})
    await DP.feed_update(Bot("42:TEST", session=tg.session), Update(update_id=78, message=msg))
    assert "Голосовые пока не распознаю" in tg.session.texts()[-1]


@pytest.mark.asyncio
async def test_question_prefers_matching_geocoder_result(tg, forecast, recorded, monkeypatch):
    kyiv, village = Place("Київ, Україна", 50.45, 30.52), Place("Києво-Олександрівське, Україна", 48.0, 35.0)
    asked = []

    async def find_cities(query):
        asked.append(query)
        return ([kyiv], True) if query == "Київ" else ([village], True) if query.startswith("Києв") else ([], False)

    monkeypatch.setattr(core.client, "find_cities", find_cities, raising=False)
    await tg.send("скільки градусів у Києві завтра?")
    assert asked[0] == "Київ" and forecast[-1][0] == kyiv.name


@pytest.mark.asyncio
async def test_stats_counts_and_owner_only(tg, recorded, monkeypatch, tmp_path):
    import stats

    monkeypatch.setattr(core, "usage", stats.Usage(tmp_path))
    monkeypatch.setenv("ADMIN_CHAT_ID", str(UID))
    await tg.send("Бахмач")
    await tg.send("/weather")
    await tg.press("hr:51.180:32.830")
    await tg.send("/stats")
    text = tg.session.texts()[-1]
    assert "Статистика бота" in text and "сегодня 4" in text and "город или координаты текстом — 1" in text
    assert "/weather — 1" in text and "кнопка: ⏱ по часам — 1" in text and f"{UID} (вы)" in text
    monkeypatch.setenv("ADMIN_CHAT_ID", "1")
    await tg.send("/stats")
    assert tg.session.texts()[-1] == "Эта команда только для владельца бота"


@pytest.mark.parametrize("lang", ["ru", "uk", "en"])
@pytest.mark.asyncio
async def test_start_and_help_fit_telegram_limit(tg, lang):
    """Справка длиннее 4096 символов — Telegram отвечал «message is too long» на /start и /help."""
    from aiogram.methods import SendMessage

    core.prefs.set(UID, "lang", lang)
    await tg.send("/help")
    await tg.send("/start")
    sent = [c for c in tg.session.calls if isinstance(c, SendMessage)]
    assert len(sent) >= 4 and all(len(c.text) <= 4096 for c in sent)
    assert all(c.reply_markup is not None for c in sent if "/ping" in c.text)  # клавиатура — у последней части


def test_split_text():
    assert core.split_text("abc") == ["abc"]
    parts = core.split_text("a" * 30 + "\n\n" + "b" * 30 + "\n\n" + "c" * 30, limit=70)
    assert parts == ["a" * 30 + "\n\n" + "b" * 30, "c" * 30]
    assert core.split_text("x" * 25, limit=10) == ["x" * 10, "x" * 10, "x" * 5]
    assert all(len(p) <= 10 for p in core.split_text("aaaa\nbbbbbbbb\ncc", limit=10))


# ---------- «➕ Ещё» ----------

def _more_buttons(session):
    from aiogram.methods import SendMessage

    sent = [c for c in session.calls if isinstance(c, SendMessage) and "Ещё" in (c.text or "")][-1]
    rows = sent.reply_markup.inline_keyboard if sent.reply_markup else []
    return sent.text, {b.text: b.callback_data for row in rows for b in row}


def test_more_button_in_menu():
    from i18n import use

    texts = [b.text for row in core.keyboard().keyboard for b in row]
    assert "➕ Ещё" in texts and "⚙️ Настройки" in texts and "📡 Связь" in texts and "❓ Помощь" in texts
    with use("en"):
        assert "➕ More" in [b.text for row in core.keyboard().keyboard for b in row]


@pytest.mark.asyncio
async def test_more_shows_reports_for_last_place(tg, monkeypatch):
    monkeypatch.setenv("ADMIN_CHAT_ID", "1")  # не владелец
    core.last_places.set(UID, BAKHMACH)
    await tg.send("➕ Ещё")
    text, buttons = _more_buttons(tg.session)
    assert "Бахмач" in text
    ll = "51.180:32.830"
    assert buttons == {"🌫 Воздух": f"aq:{ll}", "🏖 Выходные": f"we:{ll}", "📋 Таблица": f"tb:{ll}",
                       "🛰 Радар": f"rd:{ll}", "🧪 Модели": f"md:{ll}", "📈 Итоги недели": f"rv:{ll}",
                       "🏡 Дача": f"da:{ll}"}
    core.prefs.set(UID, "air", "off")  # воздух выключен в /settings — кнопки нет
    core.saved.add(UID, BAKHMACH)
    await tg.send("➕ Ещё")
    _text, buttons = _more_buttons(tg.session)
    assert "🌫 Воздух" not in buttons and buttons["📊 Сравнить"] == "pl:cmp"
    assert "💾 Бэкап" not in buttons and "📊 Статистика" not in buttons


@pytest.mark.asyncio
async def test_more_without_place_and_on_other_language(tg, monkeypatch):
    monkeypatch.setenv("ADMIN_CHAT_ID", "1")
    await tg.send("➕ More")  # нажатие узнаётся на любом языке
    text = tg.session.texts()[-1]
    assert "сначала выберите место" in text


@pytest.mark.asyncio
async def test_more_owner_buttons_backup_and_stats(tg, monkeypatch, tmp_path):
    import databackup
    import stats

    monkeypatch.setenv("ADMIN_CHAT_ID", str(UID))
    monkeypatch.setattr(core, "usage", stats.Usage(tmp_path))
    await tg.send("➕ Ещё")
    _text, buttons = _more_buttons(tg.session)
    assert buttons["💾 Бэкап"] == "mo:backup" and buttons["📊 Статистика"] == "mo:stats"
    await tg.press("mo:stats")
    assert "Статистика бота" in tg.session.texts()[-1]
    sent = []

    async def fake_backup(bot, chat_id, data_dir, now):
        sent.append(chat_id)
        return True

    monkeypatch.setattr(databackup, "send_backup", fake_backup)
    await tg.press("mo:backup")
    assert sent == [UID]
    monkeypatch.setenv("ADMIN_CHAT_ID", "1")  # старая кнопка у не-владельца — отказ, как у команды
    await tg.press("mo:stats")
    assert tg.session.texts()[-1] == "Эта команда только для владельца бота"
