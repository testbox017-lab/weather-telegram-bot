"""Живая проверка «Дачи» и сравнения со вчера / год назад: python tools/check_dacha.py [широта долгота]

Берёт настоящие данные Open-Meteo (прогноз, архив год назад, почва) для Бахмача или заданной точки,
печатает сводку на сегодня (строки «Вчера было…», «Год назад…») и «Дачу» на трёх языках.
Ничего не отправляет в Telegram и не меняет данные бота. В конце — число ошибок.
"""
import asyncio
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DATA_DIR", str(Path(os.getenv("TEMP", "/tmp")) / "weather-bot-check"))
Path(os.environ["DATA_DIR"]).mkdir(parents=True, exist_ok=True)

import aiohttp  # noqa: E402

import core  # noqa: E402
import dacha  # noqa: E402
from i18n import LANGS, use  # noqa: E402
from weather import Place, WeatherClient, day_vs_yesterday, year_ago_text  # noqa: E402


async def main():
    lat, lon = (float(sys.argv[1]), float(sys.argv[2])) if len(sys.argv) > 2 else (51.18, 32.83)
    place = Place("Бахмач" if len(sys.argv) <= 2 else f"{lat}, {lon}", lat, lon)
    errors = 0
    async with aiohttp.ClientSession() as session:
        core.client = WeatherClient(session)
        try:
            data = await core.client.fetch(place, 1)
            await core.add_year_ago(data, place, wait=15)
            garden = await core.client.fetch_dacha(place)
            soil = {k: v[:3] for k, v in (garden.get("hourly") or {}).items()}
            print("почва (первые часы):", soil)
            print("ET0 по дням:", (garden.get("daily") or {}).get("et0_fao_evapotranspiration"))
            if "year_ago" not in data:
                print("!! архив год назад не ответил")
                errors += 1
            for code in LANGS:
                with use(code):
                    print(f"\n===== {code} =====")
                    for line in (day_vs_yesterday(data), year_ago_text(data)):
                        print(line)
                        errors += line is None
                    print()
                    print(dacha.format_dacha(place.name, garden))
            _p, _a, hour = dacha.split(garden)
            if hour is None or dacha.soil_line(garden.get("hourly") or {}, hour)[1] is None:
                print("!! нет влажности почвы")
                errors += 1
        except Exception:
            traceback.print_exc()
            errors += 1
    print(f"\nОшибок: {errors}")
    return errors


if __name__ == "__main__":
    sys.exit(1 if asyncio.run(main()) else 0)
