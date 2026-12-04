"""Статистика использования (/stats, stats.py)."""
import os
import tempfile
from datetime import date, datetime, timezone

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())

from aiogram.types import CallbackQuery, Chat, Location, Message, User  # noqa: E402

import i18n  # noqa: E402
import stats  # noqa: E402
from stats import Usage, format_stats, kind_of  # noqa: E402

USER = User(id=42, is_bot=False, first_name="D")
CHAT = Chat(id=42, type="private")
DAY = date(2026, 12, 4)


def msg(text=None, location=None):
    return Message(message_id=1, date=datetime.now(timezone.utc), chat=CHAT, from_user=USER, text=text,
                   location=Location(latitude=location[0], longitude=location[1]) if location else None)


def test_kind_of():
    assert kind_of(msg("/weather Бахмач")) == "/weather"
    assert kind_of(msg("/Week@MyWeatherOpenMeteobot")) == "/week"
    assert kind_of(msg("🌤 Погода сейчас")) == "btn:🌤 Погода сейчас"
    assert kind_of(msg("🌤 Weather now")) == "btn:🌤 Погода сейчас"  # кнопка на любом языке
    assert kind_of(msg("Бахмач")) == "text"  # сам город не сохраняется
    assert kind_of(msg(location=(51.1, 32.8))) == "location"
    assert kind_of(msg()) is None
    voice = msg().model_copy(update={"voice": {"file_id": "v", "file_unique_id": "v", "duration": 2}})
    assert kind_of(voice) == "voice"
    cb = CallbackQuery(id="1", from_user=USER, chat_instance="c", data="hr:51.18:32.83")
    assert kind_of(cb) == "cb:hourly"
    assert kind_of(cb.model_copy(update={"data": "zz:1"})) == "cb:other"


def test_summary_and_text(tmp_path):
    u = Usage(tmp_path)
    for _i in range(3):
        u.record(42, "/weather", DAY)
    u.record(42, "btn:🌤 Погода сейчас", DAY)
    u.record(7, "text", date(2026, 12, 1))
    u.record(7, "text", date(2026, 10, 1))  # больше 30 дней назад
    s = u.summary(DAY)
    assert s["users"] == {"today": 1, "week": 2, "month": 2, "all": 2}
    assert s["actions"] == {"today": 4, "week": 5, "month": 5, "all": 6}
    assert s["kinds"][0] == ("/weather", 3) and s["first"] == "2026-10-01"
    assert s["by_user"][0] == ("42", 4, "2026-12-04") and len(s["days"]) == 7 and s["days"][-1] == (DAY, 4)
    text = format_stats(s, 42, {"places": 2, "subs": 1, "alerts": 0, "trips": 1, "prefs": 2},
                        {"requests": 3, "hits": 1, "errors": 0}, 50_000)
    assert "всего 2" in text and "• /weather — 3" in text and "🌤 Погода сейчас — 1" in text
    assert "42 (вы) — 4, последний раз 04.12" in text and "1 из кэша (25%)" in text and "49 КБ" in text
    assert "город или координаты текстом — 1" in text and "Пт 04.12</code> ▇▇▇▇▇▇▇▇ 4" in text
    with i18n.use("en"):
        en = format_stats(s, 42, {"places": 2, "subs": 1, "alerts": 0, "trips": 0, "prefs": 2}, {}, None)
    assert "Bot statistics" in en and "🌤 Weather now — 1" in en and "Weather API" not in en


def test_empty_stats(tmp_path):
    s = Usage(tmp_path).summary(DAY)
    text = format_stats(s, 1, {"places": 0, "subs": 0, "alerts": 0, "trips": 0, "prefs": 0}, {}, 10)
    assert "всего 0" in text and "По дням" not in text and "1 КБ" in text


def test_kind_names_are_translated():
    for key in stats.NAMES:
        with i18n.use("en"):
            assert stats.kind_name(key) != stats.NAMES[key]
