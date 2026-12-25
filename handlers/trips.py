"""Роутер trips: поездки — /trip, ввод маршрута и дат, прогноз на каждый день, кнопки tr:
и фоновая задача trip_reminder() (напоминание накануне)."""
import asyncio
import logging
from datetime import date, datetime
from html import escape

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import core
import push
import trips as tripmod
from core import BTN_TRIPS, INPUT_TEXT, KEEP_INPUT, NO_PLACE, Input, drop_prompt, keyboard, place_data, place_from, \
    menu, place_name, send_prompt
from dates import LOCAL_TZ, today as local_today
from i18n import N_, _
from prefs import current_user
from weather import Place

router = Router(name="trips")

ASK_TRIP = N_("Напишите город и даты поездки, например <code>Львов 20.12–25.12</code>, <code>Львов 20–25.12</code>, "
            "<code>Одесса завтра</code> или <code>Киев 20.12 на 3 дня</code>.\n"
            "Маршрут — через «;»: <code>Киев 20.12–22.12; Львов 22.12–25.12</code>")
ASK_DATES = N_("Напишите даты поездки в «{name}», например <code>20.12–25.12</code>, <code>20–25.12</code> или "
               "<code>завтра</code>")


def now_local() -> datetime:
    return datetime.now(LOCAL_TZ)


def trip_markup(trip: dict) -> InlineKeyboardMarkup:
    b = InlineKeyboardButton
    return InlineKeyboardMarkup(inline_keyboard=[
        [b(text=_("🔄 Обновить"), callback_data=f"tr:s:{trip['id']}"),
         b(text=_("🗑 Удалить"), callback_data=f"tr:d:{trip['id']}")],
        [b(text=_("🧳 Мои поездки"), callback_data="tr:list")],
    ])


def list_markup(items: list[dict]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text=f"🧳 {tripmod.title(t)}"[:64], callback_data=f"tr:s:{t['id']}")]
            for t in items]
    if len(items) < tripmod.TRIP_LIMIT:
        rows.append([InlineKeyboardButton(text=_("➕ Новая поездка"), callback_data="tr:new")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def trip_text(trip: dict, today: date, strict: bool = False) -> str:
    """Прогноз всех городов маршрута (параллельно) → текст по дням. strict — не ответил ни один: исключение."""
    windows = [w for w in tripmod.fetch_window(trip, today) if w]

    async def one(i: int):
        try:
            return i, await core.client.fetch_days(tripmod.leg_place(trip["legs"][i]))
        except Exception:
            logging.exception("trip forecast error")
            return i, None

    forecasts = dict(await asyncio.gather(*(one(i) for i, _s, _e in windows)))
    if strict and forecasts and not any(forecasts.values()):
        raise RuntimeError("нет прогноза")
    return tripmod.format_trip(trip, forecasts, today)


async def show_trip(m: Message, trip: dict, header: str = "", edit: bool = False):
    text = header + await trip_text(trip, local_today())
    if edit:
        try:
            await m.edit_text(text, reply_markup=trip_markup(trip))
            return
        except Exception:  # «message is not modified» или старое сообщение — пришлём новое
            pass
    await m.answer(text, reply_markup=trip_markup(trip))


async def show_list(m: Message, user_id: int, state: FSMContext):
    items = core.trips.list(user_id)
    if not items:
        await ask_trip(m, state, None)
        return
    await m.answer(_("🧳 <b>Ваши поездки</b> — нажмите, чтобы увидеть прогноз. Накануне начала в {h}:00 "
                     "пришлю прогноз сам.", h=tripmod.REMIND_HOUR), reply_markup=list_markup(items))


async def ask_trip(m: Message, state: FSMContext, place: Place | None):
    await state.set_state(Input.trip)
    await state.set_data(place_data(place) if place else {})
    await send_prompt(m, state, _(ASK_DATES, name=escape(place.name)) if place else _(ASK_TRIP))


async def create_trip(m: Message, user_id: int, text: str, default: Place | None,
                      state: FSMContext | None = None) -> bool:
    """Разобрать маршрут, найти города (по очереди, с выбором среди одноимённых) и сохранить поездку.
    False — не понял даты (пользователю сказано)."""
    legs, err = tripmod.parse_trip(text, local_today())
    if err:
        await m.answer(tripmod.error_text(err))
        return False
    if not legs[0][0] and default is None:
        default = core.last_places.get(user_id)
        if default is None:
            await m.answer(_(NO_PLACE), reply_markup=keyboard())
            return False

    async def finish(target: Message, found: list[tuple[Place, date, date]]):
        if state is not None:
            await drop_prompt(target.bot, target.chat.id, state)
            await state.clear()
        trip = core.trips.add(user_id, found, now_local())
        if trip is None:
            await target.answer(_("Можно сохранить не больше {n} поездок — удалите ненужную в /trip",
                                  n=tripmod.TRIP_LIMIT))
            return
        note = _("✅ Поездка сохранена.") + " "
        note += (_("Накануне в {h}:00 пришлю прогноз ещё раз.", h=tripmod.REMIND_HOUR) if not trip["reminded"]
                 else "")
        await show_trip(target, trip, note.strip() + "\n\n")

    async def resolve(target: Message, found: list):
        if len(found) == len(legs):
            await finish(target, found)
            return
        name, start, end = legs[len(found)]
        if not name:
            await resolve(target, found + [(default, start, end)])
            return
        await core.with_place(target, user_id, name,
                              lambda t, place: resolve(t, found + [(place, start, end)]))

    await resolve(m, [])
    return True


@router.message(menu(BTN_TRIPS))
async def btn_trips(m: Message, state: FSMContext):
    await show_list(m, m.from_user.id, state)


@router.message(Command("trip", "trips"))
async def trip_cmd(m: Message, command: CommandObject, state: FSMContext):
    if (command.args or "").strip():
        await create_trip(m, m.from_user.id, command.args, None)
        return
    await show_list(m, m.from_user.id, state)


@router.message(Input.trip, INPUT_TEXT, flags=KEEP_INPUT)
async def trip_input(m: Message, state: FSMContext):
    """Ответ на «Напишите город и даты поездки»; не понял — ждём дальше. Город не нашёлся — тоже."""
    await create_trip(m, m.from_user.id, m.text, place_from(await state.get_data()), state)


@router.callback_query(F.data.startswith("tr:"))
async def on_trip_button(cb: CallbackQuery, state: FSMContext):
    parts = (cb.data or "").split(":")
    uid = cb.from_user.id
    if not isinstance(cb.message, Message):
        await cb.answer(_("Сообщение устарело, запросите прогноз заново"), show_alert=True)
        return
    kind = parts[1] if len(parts) > 1 else ""
    if kind == "list":
        await cb.answer()
        await show_list(cb.message, uid, state)
        return
    if kind == "new":
        await cb.answer()
        await ask_trip(cb.message, state, None)
        return
    try:
        if kind == "n":  # «🧳 Поездка» под прогнозом: город известен, спросим только даты
            lat, lon = float(parts[2]), float(parts[3])
            await cb.answer()
            await ask_trip(cb.message, state, Place(place_name(uid, lat, lon), lat, lon))
            return
        trip_id = int(parts[2])
    except (IndexError, ValueError):
        await cb.answer(_("Кнопка устарела"), show_alert=True)
        return
    if kind == "d":
        removed = core.trips.remove(uid, trip_id)
        await cb.answer(_("Поездка удалена") if removed else _("Такой поездки уже нет"))
        if removed:  # само сообщение с прогнозом помечаем: без кнопок оно выглядело как живая поездка
            try:
                await cb.message.edit_text(_("🗑 Поездка удалена: {title}", title=escape(tripmod.title(removed))),
                                           reply_markup=None)
            except Exception:
                pass
            if core.trips.list(uid):
                await show_list(cb.message, uid, state)
        return
    trip = core.trips.get(uid, trip_id)
    if trip is None:
        await cb.answer(_("Такой поездки уже нет"), show_alert=True)
        return
    await cb.answer()
    await show_trip(cb.message, trip, edit=kind == "s" and cb.message.text is not None
                    and cb.message.text.startswith("🧳"))


# ---------- Напоминание накануне ----------

REMIND_TRIES = 3  # столько попыток отправить напоминание (раз в пару минут), потом — больше не пытаться
_failures: dict[tuple[int, int], int] = {}

async def remind_due(bot: Bot, now: datetime) -> int:
    """Прислать прогноз поездкам, которые начинаются завтра. Возвращает, сколько отправлено."""
    sent = 0
    for uid, trip in core.trips.due(now):
        token = current_user.set(uid)  # язык и модель прогноза — по настройкам получателя
        try:
            text = _("🔔 <b>Завтра поездка!</b> Прогноз на каждый день:") + "\n\n" + \
                await trip_text(trip, now.date(), strict=_failures.get((uid, trip["id"]), 0) < REMIND_TRIES - 1)
            await push.send(bot, uid, text, "trip", key=f"trip:{trip['id']}", reply_markup=trip_markup(trip))
            core.trips.mark_reminded(uid, trip["id"])  # только после отправки: сбой — повторим через пару минут
            _failures.pop((uid, trip["id"]), None)
            sent += 1
        except TelegramForbiddenError:
            logging.info("пользователь %s заблокировал бота — удаляю поездки", uid)
            core.trips.remove_all(uid)
        except Exception as e:
            key = (uid, trip["id"])
            _failures[key] = _failures.get(key, 0) + 1
            if _failures[key] < REMIND_TRIES:  # сбой связи с Telegram — повторим через пару минут
                logging.warning("напоминание о поездке для %s не отправлено (%s), повторю", uid, type(e).__name__)
            else:  # не повторять до 23:00 каждые 2 минуты
                logging.exception("напоминание о поездке для %s не отправлено после %d попыток", uid, REMIND_TRIES)
                core.trips.mark_reminded(uid, trip["id"])
                _failures.pop(key, None)
        finally:
            current_user.reset(token)
    return sent


async def trip_reminder(bot: Bot, every: float = 120):
    """Фоновая задача: напоминания накануне поездки и уборка закончившихся поездок."""
    while True:
        try:
            now = now_local()
            core.trips.cleanup(now.date())
            n = await remind_due(bot, now)
            if n:
                logging.info("trips: напомнил о %d поездках", n)
        except Exception:
            logging.exception("trip reminder error")
        await asyncio.sleep(every)
