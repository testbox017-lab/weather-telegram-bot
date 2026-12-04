"""Распознавание голосовых сообщений локально, без платных API: faster-whisper (модель Whisper на CPU).

Пакет faster-whisper ставится только в Docker-образ (requirements-voice.txt): без него бот работает как
раньше, а на голосовое отвечает, что распознавание не включено. Модель (по умолчанию «base», ~150 МБ)
скачивается с Hugging Face при первом запуске в WHISPER_DIR (в Docker — отдельный том, не в data/, чтобы
не попадать в бэкапы) и загружается заранее, в фоне, чтобы первый голосовой вопрос не ждал минуту.

Настройки в .env: WHISPER_MODEL (tiny/base/small/medium, по умолчанию base), VOICE=off — выключить.
Проверка на ПК (i7, 2 потока): small распознаёт 3-секундную фразу ~12 с — для короткого ответа медленно,
поэтому по умолчанию base (в 2–3 раза быстрее; с подсказкой PROMPTS русские вопросы понимает).
"""
from __future__ import annotations

import asyncio
import io
import logging
import os
import threading

DEFAULT_MODEL = "base"
MAX_SECONDS = 30          # длиннее — это уже не короткий вопрос
_model = None
_lock = threading.Lock()  # одна модель и одно распознавание за раз: у сервера 2 ядра
_failed = False

# Подсказка модели: слова из вопросов о погоде — так она реже путает «дождь»/«дощ» и время
PROMPTS = {
    "ru": "Будет ли дождь в 18:00? Какая температура завтра утром? Снег, ветер, погода в Киеве.",
    "uk": "Чи буде дощ о 18:00? Яка температура завтра вранці? Сніг, вітер, погода в Києві.",
    "en": "Will it rain at 6 pm? What's the temperature tomorrow morning? Snow, wind, weather in Kyiv.",
}


def enabled() -> bool:
    if os.getenv("VOICE", "").strip().lower() in ("off", "0", "no", "false"):
        return False
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        return False
    return not _failed


def _load():
    global _model, _failed
    with _lock:
        if _model is None and not _failed:
            from faster_whisper import WhisperModel

            name = os.getenv("WHISPER_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
            root = os.getenv("WHISPER_DIR") or None
            try:
                logging.info("Whisper: загружаю модель %s…", name)
                _model = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 2,
                                      download_root=root)
                logging.info("Whisper: модель %s готова", name)
            except Exception:
                _failed = True
                logging.exception("Whisper: не удалось загрузить модель — голосовые выключены до перезапуска")
        return _model


async def preload() -> None:
    """Фоновая загрузка модели при старте бота (скачивание в первый раз — около минуты)."""
    if enabled():
        await asyncio.to_thread(_load)


def _transcribe(audio: bytes, lang: str) -> str:
    model = _load()
    if model is None:
        raise RuntimeError("модель Whisper не загрузилась")
    with _lock:
        segments, _info = model.transcribe(io.BytesIO(audio), language=lang if lang in PROMPTS else None,
                                           beam_size=1, vad_filter=True, initial_prompt=PROMPTS.get(lang),
                                           condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments).strip()


async def transcribe(audio: bytes, lang: str) -> str:
    """Текст голосового (OGG/Opus из Telegram) на языке lang (ru/uk/en)."""
    return await asyncio.to_thread(_transcribe, audio, lang)


def clean(text: str) -> str:
    """«Киев.» → «Киев»: Whisper ставит точку в конце, а для поиска города она лишняя."""
    return text.strip().rstrip(".!…").strip()
