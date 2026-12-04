"""Живая проверка коротких вопросов (ask.py) и голосовых (stt.py) — с настоящим Open-Meteo.

    python tools/check_ask.py                    # вопросы на ru/uk/en про Бахмач и другие города
    python tools/check_ask.py --voice q.wav ru   # распознать файл Whisper'ом и ответить на вопрос

Бота не запускает и в Telegram ничего не шлёт.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import aiohttp  # noqa: E402

import ask  # noqa: E402
import stt  # noqa: E402
from i18n import use  # noqa: E402
from weather import Place, WeatherClient  # noqa: E402

HOME = Place("Бахмач", 51.18, 32.83)
QUESTIONS = {
    "ru": ["будет ли дождь в 18:00?", "сколько градусов завтра утром?", "ветер сейчас?", "будет ли снег завтра?",
           "Будет ли дождь в Киеве завтра в 6 вечера?", "какая погода в Москве послезавтра в 9?",
           "нужен ли зонт с 15 до 18", "холодно ли будет в субботу утром?"],
    "uk": ["чи буде дощ о 18:00?", "скільки градусів у Києві в п'ятницю?", "вітер зараз?", "чи буде сніг уночі?"],
    "en": ["will it rain tomorrow at 6pm?", "how windy is it in London now?", "temperature tomorrow morning?",
           "will it snow tonight?"],
}


async def answer(client: WeatherClient, text: str) -> str:
    q = ask.parse(text)
    if not q:
        return "(не вопрос → поиск города)"
    place = HOME
    if q.place:
        for variant in ask.place_variants(q.place):
            places, _obvious = await client.find_cities(variant)
            if places:
                place = places[0]
                break
        else:
            return f"(место «{q.place}» не нашлось)"
    data = await client.fetch(place, 2)
    from datetime import datetime

    need = ask.max_day(q, datetime.fromisoformat(data["current"]["time"]))
    if need > 2:
        data = await client.fetch(place, need)
    return ask.answer(q, place.name.split(",")[0], data) or "(нет таких часов в прогнозе)"


async def main() -> int:
    errors = 0
    async with aiohttp.ClientSession() as session:
        client = WeatherClient(session)
        if len(sys.argv) >= 3 and sys.argv[1] == "--voice":
            lang = sys.argv[3] if len(sys.argv) > 3 else "ru"
            print("faster-whisper:", "есть" if stt.enabled() else "НЕТ")
            text = stt.clean(await stt.transcribe(Path(sys.argv[2]).read_bytes(), lang))
            print(f"распознано: {text!r}")
            with use(lang):
                print(await answer(client, text))
            return 0
        for lang, questions in QUESTIONS.items():
            with use(lang):
                for text in questions:
                    try:
                        print(f"[{lang}] {text}\n      {await answer(client, text)}")
                    except Exception as e:
                        errors += 1
                        print(f"[{lang}] {text}\n      ОШИБКА {e!r}")
    print(f"ошибок: {errors}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
