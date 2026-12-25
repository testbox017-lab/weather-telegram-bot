"""Короткие вопросы о погоде: «будет ли дождь в 18:00?», «чи буде сніг завтра?», «how windy tomorrow morning?».

parse() разбирает текст по правилам (без нейросетей) на русском, украинском и английском:
тема (дождь, снег, температура, ветер, погода вообще), день, час, промежуток или часть суток и,
если указано, место. Не вопрос о погоде — None, и текст уходит дальше как название города.
answer() по данным Open-Meteo (WeatherClient.fetch) строит ответ одной фразой на языке пользователя.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from i18n import _, wd_lower
from weather import SNOW_CODES, describe, wind_dir

RAIN, SNOW, TEMP, WIND, GENERAL = "rain", "snow", "temp", "wind", "general"

# Основы слов: слово темы начинается с одной из них. Короткие английские — только целым словом.
TOPIC_STEMS = {
    RAIN: ("дожд", "дощ", "ливн", "ливен", "злив", "осадк", "опад", "зонт", "парасол", "морос", "мряк",
           "rain", "shower", "umbrella", "precip", "drizzl"),
    SNOW: ("снег", "снеж", "сніг", "снiг", "снігопад", "метел", "хуртовин", "заметіл", "snow", "blizzard"),
    TEMP: ("температур", "градус", "холодн", "холодно", "тепл", "жарк", "жара", "спекот", "мороз",
           "temperatur", "degree", "cold", "warm", "freez", "chilly"),
    WIND: ("ветер", "ветр", "вітер", "вітр", "вітрян", "порыв", "порив", "wind", "gust"),
    GENERAL: ("погод", "weather", "прогноз", "forecast"),
}
TOPIC_WORDS = {TEMP: {"hot", "холод", "жар"}}

TODAY = {"сегодня", "сьогодні", "today", "tonight"}
TOMORROW = {"завтра", "tomorrow"}
AFTER_TOMORROW = {"послезавтра", "післязавтра"}
YESTERDAY = {"вчера", "вчора", "учора", "yesterday"}
BEFORE_YESTERDAY = {"позавчера", "позавчора"}
NOW = {"сейчас", "зараз", "now", "currently", "щас"}
WEEKDAY_STEMS = [("понедельн", "понеділ", "monday"), ("вторн", "вівтор", "tuesday"), ("сред", "серед", "wednesday"),
                 ("четверг", "четвер", "thursday"), ("пятниц", "п'ятниц", "пятниц", "friday"),
                 ("суббот", "субот", "saturday"), ("воскресен", "неділ", "sunday")]

MORNING, DAY, EVENING, NIGHT, TONIGHT = "morning", "day", "evening", "night", "tonight"
PERIOD_HOURS = {MORNING: (6, 12), DAY: (12, 18), EVENING: (18, 23), NIGHT: (23, 30), TONIGHT: (18, 30)}  # 30 = 06:00 следующих суток
PERIOD_STEMS = {
    MORNING: ("утром", "утро", "зранку", "вранці", "уранці", "ранку", "ранок", "morning"),
    DAY: ("днем", "днём", "вдень", "удень", "обед", "обеда", "обід", "обіду", "afternoon", "daytime"),
    EVENING: ("вечером", "вечер", "ввечері", "увечері", "вечір", "evening"),
    NIGHT: ("ночью", "ночь", "вночі", "уночі", "ніч", "night", "overnight"),
}

# Слова вопроса: по ним видно, что это вопрос, и они точно не название места
OPENERS = {"ли", "чи", "будет", "буде", "будут", "будуть", "сколько", "скільки", "какая", "какой", "какие", "какое",
           "яка", "який", "які", "яке", "нужен", "нужна", "нужно", "надо", "треба", "потрібна", "потрібен",
           "потрібно", "брать", "взять", "брати", "взяти", "will", "is", "are", "does", "do", "what", "what's",
           "whats", "how", "should", "need", "any", "there", "going"}
STOP = OPENERS | {"а", "и", "і", "й", "или", "або", "or", "and", "the", "a", "an", "it", "be", "i", "me", "мне", "мені",
                  "мне?", "на", "с", "з", "до", "по", "к", "о", "об", "около", "близько", "at", "by", "to", "from",
                  "until", "till", "around", "about", "of", "on", "для", "for", "в", "во", "у", "in", "сильный",
                  "сильний", "сильно", "сильный", "heavy", "strong", "сколько", "часов", "часа", "час", "годин",
                  "година", "годині", "hours", "hour", "o'clock", "течение", "протягом", "during", "целом", "вообще",
                  "взагалі", "выходные", "вихідні", "weekend", "это", "это?", "ж", "же", "там", "тут", "here",
                  "there", "сегодняшний", "завтрашний", "like", "get",
                  "прогнозу", "ожидается", "очікується", "expected", "будь", "please", "пожалуйста", "будь-ласка",
                  "please?", "привет", "hi", "дует",
                  "дме", "blow", "blowing", "a.m", "p.m", "am", "pm", "утра", "дня", "вечера", "вечора", "ночи",
                  "ночі", "ближайшие", "ближайшее", "ближайший", "найближчі", "найближчий", "найближчим", "время", "часом", "часы", "next",
                  "был", "была", "было", "були", "був", "була", "было", "was", "were", "did", "после", "після",
                  "идти", "іти", "йти", "go", "out", "выходить", "виходити", "day", "after", "дождичек"}
PLACE_PREP = {"в", "во", "у", "in", "for", "near", "для"}

SUFFIX = r"(am|pm|a\.m\.|p\.m\.|утра|ранку|дня|вечера|вечора|ночи|ночі)"
TIME = r"(\d{1,2})(?:[:.](\d{2}))?"
RANGE_RE = re.compile(rf"(?:^|\s)(?:с|з|from|between)\s+{TIME}\s*{SUFFIX}?\s*(?:до|по|to|till|until|and|-|–)\s*{TIME}"
                      rf"\s*{SUFFIX}?(?=\W|$)")
UNTIL_RE = re.compile(rf"(?:^|\s)(?:до|until|till|by)\s+{TIME}\s*{SUFFIX}?(?=\W|$)")
SINCE_RE = re.compile(rf"(?:^|\s)(?:после|після|after)\s+{TIME}\s*{SUFFIX}?(?=\W|$)")
HOUR_RE = re.compile(rf"(?:(?:^|\s)(?P<prep>в|во|о|об|к|на|около|близько|at|around|about)\s+)?(?<![\d.,:])"
                     rf"(?P<h>\d{{1,2}})(?:(?P<sep>[:.])(?P<m>\d{{2}}))?(?!\s*[.,]\d)\s*"
                     rf"(?P<word>час(?:а|ов)?|годин[аиі]?|h|o'clock)?\s*(?P<suf>{SUFFIX[1:-1]})?(?=\W|$)")


# ---------- Даты: «20.12», «20.12.2026», «31 декабря», «31 грудня», «December 31» ----------

MONTH_STEMS = [("январ", "січн", "jan"), ("феврал", "лют", "feb"), ("март", "берез", "mar"), ("апрел", "квіт", "apr"),
               ("мая", "май", "травн", "may"), ("июн", "червн", "jun"), ("июл", "липн", "jul"),
               ("август", "серпн", "aug"), ("сентябр", "вересн", "sep"), ("октябр", "жовтн", "oct"),
               ("ноябр", "листопад", "nov"), ("декабр", "грудн", "dec")]
NUM_DATE_RE = re.compile(r"(?<![\d.,:/])(\d{1,2})[./](\d{1,2})(?:[./](\d{4}|\d{2}))?(?![\d:]|[.,/]\d)")
DAY_MONTH_RE = re.compile(r"(?<![\d.,:])(\d{1,2})(?:-?(?:го|е|st|nd|rd|th))?\s+([a-zа-яёіїєґ]+)")
MONTH_DAY_RE = re.compile(r"(?<![\w])([a-zа-яёіїєґ]+)\s+(\d{1,2})(?:st|nd|rd|th)?(?![\d:.,]\d|\d)")
# после этих слов «20.12» — скорее время 20:12, чем дата
TIME_PREPS = {"в", "во", "о", "об", "к", "около", "близько", "at", "around", "about", "до", "с", "з", "from",
              "until", "till", "by", "после", "після", "after"}


def _month_of(word: str) -> int | None:
    if len(word) < 3:
        return None
    for i, stems in enumerate(MONTH_STEMS, 1):
        if word in ("май", "мая", "may") and i != 5:
            continue
        if word.startswith(stems):
            return i
    return None


def find_date(low: str) -> tuple[tuple[int, int], tuple[int, int, int | None]] | None:
    """Дата в тексте (уже norm()): (позиция, (день, месяц, год или None)) или None."""
    for m in DAY_MONTH_RE.finditer(low):
        month = _month_of(m.group(2))
        if month and 1 <= int(m.group(1)) <= 31:
            return m.span(), (int(m.group(1)), month, None)
    for m in MONTH_DAY_RE.finditer(low):
        month = _month_of(m.group(1))
        if month and 1 <= int(m.group(2)) <= 31 and m.group(1) not in TIME_PREPS:
            return m.span(), (int(m.group(2)), month, None)
    for m in NUM_DATE_RE.finditer(low):
        d, mo, y = m.groups()
        if not (1 <= int(d) <= 31 and 1 <= int(mo) <= 12):
            continue
        before = low[:m.start()].split()
        if y is None and before and before[-1] in TIME_PREPS:  # «в 20.12» — время
            continue
        year = None if y is None else int(y) + (2000 if len(y) == 2 else 0)
        return m.span(), (int(d), int(mo), year)
    return None


def to_date(dmy: tuple[int, int, int | None], today: date) -> date | None:
    """(день, месяц, год) → дата; без года дата, прошедшая больше месяца назад, — следующий год."""
    d, mo, y = dmy
    try:
        day = date(y or today.year, mo, d)
        if y is None and day < today - timedelta(days=31):
            day = date(today.year + 1, mo, d)
    except ValueError:
        return None
    return day


# ---------- Сроки от текущего момента: «через 2 часа», «в ближайшие 3 дня», «на выходных» ----------

NUMBERS = {"один": 1, "одну": 1, "одна": 1, "an": 1, "a": 1, "one": 1, "два": 2, "две": 2, "дві": 2, "two": 2,
           "три": 3, "three": 3, "четыре": 4, "чотири": 4, "four": 4, "пять": 5, "п'ять": 5, "five": 5,
           "шесть": 6, "шість": 6, "six": 6}
_N = r"(\d{1,2}|" + "|".join(sorted(NUMBERS, key=len, reverse=True)) + ")"
_HOURS = r"(?:час(?:а|ов)?|годин[аиу]?|hours?|hrs?|ч|h)"
_DAYS = r"(?:дн(?:я|ей|і|ів)|день|дней|days?)"
_MINUTES = r"(?:минут[уы]?|мин|хвилин[аиу]?|хв|min(?:ute)?s?)"
_WEEKS = r"(?:недел[юи]|тиждень|тижні|weeks?)"
_END = r"(?=[^\w]|$)"
_NEXT = r"(?:ближайш\w+|следующ\w+|найближч\w+|наступн\w+|next|течение|протягом|within)"
HALF_HOUR_RE = re.compile(rf"(?:^|\s)(?:через\s+(?:полчаса|пол\s?часа|пів\s?години)|in\s+half\s+an\s+hour){_END}")
# «за 2 години» — «через 2 часа» по-украински; русское «за 3 дня» — другое
AFTER_RE = re.compile(rf"(?:^|\s)(?:через\s+(?:{_N}\s*)?|in\s+{_N}\s*|за\s+(?={_N}?\s*(?:год|хв|дні|днів|тиж))(?:{_N}\s*)?)"
                      rf"(?:(?P<h>{_HOURS})|(?P<m>{_MINUTES})|(?P<d>{_DAYS})|(?P<w>{_WEEKS})){_END}")
WITHIN_RE = re.compile(rf"(?:^|\s)(?:(?:в|во|у|на|за|for|in|the|during)\s+)*{_NEXT}\s+(?:{_N}\s*)?"
                       rf"(?:(?P<h>{_HOURS})|(?P<d>{_DAYS})){_END}")
FOR_DAYS_RE = re.compile(rf"(?:^|\s)(?:на|for)\s+{_N}\s*{_DAYS}{_END}")
WEEKEND_RE = re.compile(rf"(?:^|\s)(?:(?:на|в|у|по|for|on|at|over|the|this|эти|ці|цих|этих)\s+)*"
                        rf"(?:выходны(?:е|х)|вихідн(?:і|их)|weekend){_END}")


def _number(m: re.Match) -> int:
    word = next((g for g in m.groups()[:m.re.groups - len(m.re.groupindex)] if g), None)
    return 1 if word is None else NUMBERS.get(word) or int(word)


def find_relative(low: str) -> tuple[tuple[int, int], str, int] | None:
    """Срок от текущего момента (текст уже norm()): (позиция, вид, число) или None. Виды: after — через
    столько минут, within — ближайшие столько часов, day — через столько дней, week — прогноз по дням, weekend."""
    m = HALF_HOUR_RE.search(low)
    if m:
        return m.span(), "after", 30
    m = AFTER_RE.search(low)
    if m:
        n = _number(m)
        if m.group("h") or m.group("m"):
            return m.span(), "after", n * 60 if m.group("h") else n
        return m.span(), "day", n * 7 if m.group("w") else n
    m = WITHIN_RE.search(low)
    if m:
        n = _number(m)
        return (m.span(), "within", n) if m.group("h") else (m.span(), "week", n)
    m = FOR_DAYS_RE.search(low)
    if m:
        return m.span(), "week", _number(m)
    m = WEEKEND_RE.search(low)
    return (m.span(), "weekend", 0) if m else None


@dataclass
class Question:
    topic: str
    day: int | None = None            # 0 — сегодня, 1 — завтра…; None — не сказано
    weekday: int | None = None        # 0 — понедельник; превращается в day в answer()
    now: bool = False
    hours: tuple[int, int] | None = None  # [с, до) в часах от начала дня (до 30 — ночь до утра)
    single: bool = False              # спрашивают про один час
    period: str | None = None
    until: bool = False               # «до 18:00» — от текущего часа
    date: tuple[int, int, int | None] | None = None  # «20.12», «31 декабря» → (день, месяц, год или None)
    after: int | None = None          # «через 2 часа» — через столько минут
    within: int | None = None         # «в ближайшие 3 часа»
    week: bool = False                # «в ближайшие 3 дня», «на 5 дней» — прогноз по дням
    weekend: bool = False             # «на выходных»
    place: str = ""
    words: list[str] = field(default_factory=list)


def norm(text: str) -> str:
    return text.lower().replace("ё", "е").replace("’", "'").replace("ʼ", "'").replace("`", "'")


def _hour(h: str, suf: str | None) -> int | None:
    n = int(h)
    if suf in ("pm", "p.m.", "дня", "вечера", "вечора") and n < 12:
        n += 12
    elif suf in ("am", "a.m.") and n == 12:
        n = 0
    elif suf in ("ночи", "ночі"):
        n = 0 if n == 12 else n + 12 if 9 <= n <= 11 else n
    return n if 0 <= n <= 23 else None


def _topic_of(word: str) -> str | None:
    for topic, stems in TOPIC_STEMS.items():
        if word.startswith(stems) or word in TOPIC_WORDS.get(topic, ()):
            return topic
    return None


def _period_of(word: str) -> str | None:
    for period, stems in PERIOD_STEMS.items():
        if word in stems or (len(word) > 4 and word.startswith(tuple(s for s in stems if len(s) > 4))):
            return period
    return None


def _weekday_of(word: str) -> int | None:
    for i, stems in enumerate(WEEKDAY_STEMS):
        if word.startswith(stems) and not word.startswith("среди"):
            return i
    return None


PLACE_ENDINGS = ("ск", "цк", "ое", "ово", "ево", "ино", "ичи", "поль", "град", "бург", "вка", "ївка", "ець")


def _place_like(original: str, following: str) -> bool:
    """«Снежное», «Морозовск», «Тепловка» с большой буквы — название места, а не тема вопроса.
    Но «Холодное утро?» — тема: за словом идёт часть суток."""
    word = norm(original)
    return original[:1].isupper() and word.endswith(PLACE_ENDINGS) and not _period_of(following)


def parse(text: str) -> Question | None:
    """Вопрос о погоде или None. Ничего не спрашивает у сети и не зависит от текущего времени."""
    if not text or len(text) > 160 or text.lstrip().startswith("/"):
        return None
    low = norm(text.strip())
    q = Question(topic="")
    spans: list[tuple[int, int]] = []  # куски с датой и временем — их слова не место и не тема

    relative = find_relative(low)
    if relative:  # раньше часов и дат: «через 2 часа» — не 02:00, «через 3 дня» — не 15:00
        (a, b), kind, n = relative
        spans.append((a, b))
        low = low[:a] + " " * (b - a) + low[b:]
        if kind == "after":
            q.after = n
        elif kind == "within":
            q.within = n
        elif kind == "day":
            q.day = n
        else:
            q.week, q.weekend = kind == "week", kind == "weekend"

    found = find_date(low)
    if found:
        (a, b), q.date = found
        spans.append((a, b))
        low = low[:a] + " " * (b - a) + low[b:]  # «20.12» не должно стать временем 20:12

    m = RANGE_RE.search(low)
    if m:
        a, b = _hour(m.group(1), m.group(3)), _hour(m.group(4), m.group(6) or m.group(3))
        if a is not None and b is not None:
            q.hours = (a, b if b > a else b + 24)
            spans.append(m.span())
    if q.hours is None:
        m = UNTIL_RE.search(low)
        if m:
            b = _hour(m.group(1), m.group(3))
            if b is not None:
                q.hours, q.until = (0, b if b else 24), True
                spans.append(m.span())
    if q.hours is None:
        m = SINCE_RE.search(low)
        a = _hour(m.group(1), m.group(3)) if m else None
        if a is not None:  # «после 18:00» — до конца суток
            q.hours = (a, 24)
            spans.append(m.span())
    if q.hours is None:
        for m in HOUR_RE.finditer(low):
            if not (m.group("prep") or m.group("sep") or m.group("word") or m.group("suf")):
                continue  # голое число — не время (например, «+5»)
            if m.group("m") and int(m.group("m")) > 59:
                continue
            h = _hour(m.group("h"), m.group("suf"))
            if h is not None:
                q.hours, q.single = (h, h + 1), True
                spans.append(m.span())
                break

    rest = list(low)
    for a, b in spans:
        rest[a:b] = " " * (b - a)
    rest_text = "".join(rest)
    tokens = [(t.group(), t.start()) for t in re.finditer(r"[\w']+", rest_text)]
    orig_words = {t.start(): text.strip()[t.start():t.end()] for t in re.finditer(r"[\w'’ʼ`]+", text.strip())}

    topics: list[str] = []
    place: list[str] = []
    after_prep = in_place = False
    for i, (word, pos) in enumerate(tokens):
        original = orig_words.get(pos, word)
        prev = tokens[i - 1][0] if i else ""
        if word in PLACE_PREP:
            after_prep, in_place = True, False
            continue
        kind = None
        if word == "tomorrow" and prev == "after":
            q.day, kind = 2, "day"
        elif word in TODAY:
            q.day = 0 if q.day is None else q.day
            if word == "tonight":  # вечер и ночь
                q.period = q.period or TONIGHT
            kind = "day"
        elif word in TOMORROW:
            q.day, kind = 1, "day"
        elif word in YESTERDAY:
            q.day, kind = -1, "day"
        elif word in BEFORE_YESTERDAY:
            q.day, kind = -2, "day"
        elif word in AFTER_TOMORROW:
            q.day, kind = 2, "day"
        elif word in NOW:
            q.now, kind = True, "now"
        elif _weekday_of(word) is not None:
            q.weekday, kind = _weekday_of(word), "weekday"
        elif _period_of(word):
            q.period, kind = _period_of(word), "period"
            if word in ("обеда", "обіду") and prev == "до":  # «до обеда» — утром, «после обеда» — днём
                q.period = MORNING
        elif word.isdigit() or word in STOP:
            kind = "stop"
        elif _topic_of(word) and not (after_prep and original[:1].isupper()) \
                and not _place_like(original, tokens[i + 1][0] if i + 1 < len(tokens) else ""):  # «в Снежном» — место
            topics.append(_topic_of(word))
            kind = "topic"
        if kind:
            after_prep = in_place = False
            continue
        if after_prep or in_place or original[:1].isupper():
            place.append(original)
            in_place = True
        after_prep = False

    if not topics:
        return None
    q.topic = topics[0]
    q.place = " ".join(place[:3])
    asked = text.rstrip().endswith("?") or any(w in OPENERS for w, _pos in tokens)
    if len(tokens) > 14:
        return None
    if q.topic == GENERAL:
        if not (asked and (timed(q) or q.place)) and q.hours is None and q.after is None and q.within is None:
            return None  # «погода Киев», «погода завтра» — как раньше, полная сводка
    elif not (asked or timed(q)):
        return None
    return q


def timed(q: Question) -> bool:
    """Спросили про конкретное время (час, часть суток, день, «сейчас»)."""
    return (q.hours is not None or q.period is not None or q.day is not None or q.weekday is not None or q.now
            or q.date is not None or q.after is not None or q.within is not None or q.week or q.weekend)


# ---------- Ответ ----------

RAIN_CODES = set(range(51, 68)) | {80, 81, 82, 95, 96, 99}
WET_CODES = RAIN_CODES | SNOW_CODES


def _t(v: float) -> str:
    n = round(v)
    return f"+{n}°" if n > 0 else f"{n}°".replace("-", "−")


def _num(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".") if v < 10 else f"{v:.0f}"


def _get(h: dict, key: str, i: int):
    vals = h.get(key) or []
    return vals[i] if i < len(vals) else None


def _hour_info(h: dict, i: int) -> dict:
    code = _get(h, "weather_code", i)
    p = _get(h, "precipitation_probability", i) or 0
    mm = _get(h, "precipitation", i) or 0
    snow = _get(h, "snowfall", i) or 0
    t = _get(h, "temperature_2m", i)
    wet = (code in WET_CODES and (mm >= 0.1 or p >= 40)) or mm >= 0.2 or p >= 60
    maybe = not wet and (p >= 30 or mm > 0 or code in WET_CODES)
    is_snow = code in SNOW_CODES or (snow > 0 and (t is None or t <= 1))
    return {"code": code, "p": p, "mm": mm, "snow": snow, "t": t, "wet": wet, "maybe": maybe, "is_snow": is_snow,
            "wind": _get(h, "wind_speed_10m", i), "gust": _get(h, "wind_gusts_10m", i),
            "dir": _get(h, "wind_direction_10m", i), "time": (h.get("time") or [""])[i][11:16]}


def _day_word(offset: int, day: date) -> str:
    if offset == 0:
        return _("сегодня")
    if offset == 1:
        return _("завтра")
    if offset == 2:
        return _("послезавтра")
    return f"{wd_lower(day.weekday())} {day:%d.%m}"


def resolve(q: Question, now: datetime) -> tuple[list[datetime], str]:
    """Часы, о которых спрашивают (местное время места), и подпись «завтра в 18:00»."""
    hour0 = now.replace(minute=0, second=0, microsecond=0)
    today = hour0.replace(hour=0)
    if q.after is not None:
        at = hour0 + timedelta(hours=(now.minute + q.after) // 60)
        return [at], _("{day} в {h}", day=_day_word((at.date() - now.date()).days, at.date()), h=f"{at:%H:%M}")
    if q.within is not None:
        n = max(1, q.within)
        return [hour0 + timedelta(hours=k) for k in range(n)], _("в ближайшие {n} ч", n=n)
    day = q.day
    if q.date is not None:
        when = to_date(q.date, now.date())
        day = (when - now.date()).days if when else day
    if day is None and q.weekday is not None:
        day = (q.weekday - now.weekday()) % 7
    if q.now and q.hours is None and q.period is None and not day:
        return [hour0], _("сейчас")
    if q.hours is None and q.period is None:
        if day is not None:  # «завтра», «в пятницу», «сегодня» — весь день (сегодня — с текущего часа)
            start, end = 6, 24
        else:
            return [hour0 + timedelta(hours=k) for k in range(12)], _("в ближайшие 12 часов")
    elif q.hours is not None:
        start, end = q.hours
    else:
        start, end = PERIOD_HOURS[q.period]
        if q.period in (NIGHT, TONIGHT) and not day and q.date is None and q.weekday is None and now.hour < 6:
            start, end = now.hour, 6  # после полуночи «ночью» — эта ночь, а не следующая
    if day is None:  # день не назван: прошедший час или часть суток — это уже завтра
        day = 0 if today + timedelta(hours=end) > now or (q.single and start == now.hour) else 1
        if q.until and day:  # «до 2 ночи» вечером, «до 9» после девяти — с этого часа до завтрашних 2 или 9
            day, start, end = 0, now.hour, end + 24
    base = today + timedelta(days=day)
    hours = [base + timedelta(hours=k) for k in range(start, max(end, start + 1))]
    if day == 0 and not q.single:
        hours = [t for t in hours if t >= hour0] or hours[-1:]
    dw = _day_word(day, base.date())
    if q.single:
        return hours, _("{day} в {h}", day=dw, h=f"{hours[0]:%H:%M}")
    if q.period and q.hours is None:
        label = {MORNING: _("{day} утром", day=dw), DAY: _("{day} днём", day=dw),
                 EVENING: _("{day} вечером", day=dw), NIGHT: _("{day} ночью", day=dw),
                 TONIGHT: _("{day} вечером и ночью", day=dw)}[q.period]
        return hours, label
    if q.hours is None:
        return hours, dw
    return hours, _("{day} с {a} до {b}", day=dw, a=f"{hours[0]:%H:%M}",
                    b=f"{(hours[-1] + timedelta(hours=1)):%H:%M}")


def max_day(q: Question, now: datetime) -> int:
    """Сколько дней прогноза нужно запросить."""
    hours, _label = resolve(q, now)
    return (hours[-1].date() - now.date()).days + 1


def _rain_answer(infos: list[dict], snow_topic: bool) -> str:
    want = [i for i in infos if i["wet"] and i["is_snow"] == snow_topic]
    other = [i for i in infos if i["wet"] and i["is_snow"] != snow_topic]
    maybe = [i for i in infos if i["maybe"]]
    pmax = max(i["p"] for i in infos)
    single = len(infos) == 1
    if want:
        pmax = max(i["p"] for i in want)
        details = [_("вероятность {p} %", p=pmax) if single else _("до {p} %", p=pmax)]
        if snow_topic:
            amount = sum(i["snow"] for i in want)
            if amount >= 0.1:
                details.append(_("~{cm} см", cm=_num(amount)))
        else:
            amount = sum(i["mm"] for i in want)
            if amount >= 0.1:
                details.append(_("~{mm} мм", mm=_num(amount)))
        details_text = ", ".join(details)
        if single or len(want) == len(infos):
            return (_("❄️ да, будет снег ({details})", details=details_text) if snow_topic
                    else _("☔ да, будет дождь ({details})", details=details_text))
        a = want[0]["time"]
        b = f"{datetime.strptime(want[-1]['time'], '%H:%M') + timedelta(hours=1):%H:%M}"
        return (_("❄️ да, снег вероятен с {a} до {b} ({details})", a=a, b=b, details=details_text) if snow_topic
                else _("☔ да, дождь вероятен с {a} до {b} ({details})", a=a, b=b, details=details_text))
    if other:
        p = max(i["p"] for i in other)
        return (_("🌧 снега не будет, но ожидается дождь (до {p} %)", p=p) if snow_topic
                else _("🌨 дождя не будет, но ожидается снег (до {p} %)", p=p))
    if snow_topic:
        maybe = [i for i in maybe if i["is_snow"] or (i["t"] is not None and i["t"] <= 1)]
    if maybe:
        p = max(i["p"] for i in maybe)
        return (_("🌨 возможен снег (вероятность до {p} %)", p=p) if snow_topic
                else _("🌂 возможен дождь (вероятность до {p} %) — зонт лучше взять", p=p))
    return (_("нет, снега не ожидается (вероятность {p} %)", p=pmax) if snow_topic
            else _("🌤 нет, дождя не ожидается (вероятность {p} %)", p=pmax))


def _temp_answer(infos: list[dict], cur: dict | None) -> str:
    if cur is not None:
        t, feels = cur.get("temperature_2m"), cur.get("apparent_temperature")
        if t is not None and feels is not None and round(feels) != round(t):
            return _("🌡 {t}, ощущается как {f}", t=_t(t), f=_t(feels))
        if t is not None:
            return _("🌡 {t}", t=_t(t))
    temps = [i["t"] for i in infos if i["t"] is not None]
    if len(temps) == 1:
        return _("🌡 около {t}", t=_t(temps[0]))
    lo, hi = min(temps), max(temps)
    if round(lo) == round(hi):
        return _("🌡 около {t}", t=_t(lo))
    return _("🌡 от {lo} до {hi}", lo=_t(lo), hi=_t(hi))


def _wind_answer(infos: list[dict], cur: dict | None) -> str:
    if cur is not None and cur.get("wind_speed_10m") is not None:
        v, g, d = cur["wind_speed_10m"], cur.get("wind_gusts_10m") or 0, cur.get("wind_direction_10m")
        text = _("💨 ветер {v} м/с, порывы до {g} м/с", v=round(v), g=round(g))
    else:
        top = max(infos, key=lambda i: i["wind"] or 0)
        v = top["wind"] or 0
        g = max(i["gust"] or 0 for i in infos)
        d = top["dir"]
        text = (_("💨 ветер {v} м/с, порывы до {g} м/с", v=round(v), g=round(g)) if len(infos) == 1
                else _("💨 ветер до {v} м/с, порывы до {g} м/с", v=round(v), g=round(g)))
    direction = wind_dir(d)
    return f"{text}, {direction}" if direction else text


def _worst_code(codes: list[int]) -> int | None:
    codes = [c for c in codes if c is not None]
    return max(codes, key=lambda c: (c in WET_CODES, c)) if codes else None


def _general_answer(infos: list[dict], cur: dict | None) -> str:
    if cur is not None and cur.get("temperature_2m") is not None:
        code, t = cur.get("weather_code"), _t(cur["temperature_2m"])
        wind, p = cur.get("wind_speed_10m") or 0, infos[0]["p"]
    else:
        code = _worst_code([i["code"] for i in infos])
        temps = [i["t"] for i in infos if i["t"] is not None]
        lo, hi = min(temps), max(temps)
        t = _t(lo) if round(lo) == round(hi) else _("от {lo} до {hi}", lo=_t(lo), hi=_t(hi))
        wind, p = max(i["wind"] or 0 for i in infos), max(i["p"] for i in infos)
    parts = [describe(code) if code is not None else "", t,
             _("ветер {v} м/с", v=round(wind)), _("осадки {p} %", p=p)]
    return ", ".join(x for x in parts if x)


def answer(q: Question, name: str, data: dict) -> str | None:
    """Ответ одной фразой: «Бахмач, завтра в 18:00: ☔ да, будет дождь (вероятность 70 %, ~1.2 мм).».
    None — в прогнозе нет нужных часов (например, слишком далеко)."""
    cur = data.get("current") or {}
    try:
        now = datetime.fromisoformat(cur["time"])
    except (KeyError, TypeError, ValueError):
        return None
    hours, label = resolve(q, now)
    h = data.get("hourly") or {}
    index = {t: i for i, t in enumerate(h.get("time") or [])}
    idx = [index.get(f"{t:%Y-%m-%dT%H:%M}") for t in hours]
    idx = [i for i in idx if i is not None]
    if not idx:
        return None
    idx = [i for i in idx if any(_get(h, k, i) is not None for k in (
        "temperature_2m", "weather_code", "precipitation", "precipitation_probability"))]
    if not idx:  # часы есть, а значений нет — «дождя не ожидается» было бы выдумкой
        return None
    infos = [_hour_info(h, i) for i in idx]
    if q.topic in (TEMP, GENERAL) and all(i["t"] is None for i in infos):
        return None
    current = cur if label == _("сейчас") else None
    if q.topic in (RAIN, SNOW):
        text = _rain_answer(infos, q.topic == SNOW)
    elif q.topic == TEMP:
        text = _temp_answer(infos, current)
    elif q.topic == WIND:
        text = _wind_answer(infos, current)
    else:
        text = _general_answer(infos, current)
    return f"📍 {name}, {label}: {text}."


# ---------- Место из вопроса ----------

def _fold(s: str) -> str:
    """Для сравнения с падежами: «Києві» ~ «Київ», «Москве» ~ «Москва»."""
    s = norm(s)
    for ch in "їієєэыеи":
        s = s.replace(ch, "и")
    return re.sub(r"[^\w]", "", s)


def same_place_word(asked: str, name: str) -> bool:
    """«Бахмаче» ~ «Бахмач», «Києві» ~ «Київ», «Москве» ~ «Москва», «London» ~ «London»."""
    a, b = _fold(asked), _fold(name)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(b) >= 4 and a.startswith(b) and len(a) - len(b) <= 2:
        return True
    return len(a) >= 5 and len(b) >= 4 and b.startswith(a[:-1]) and abs(len(a) - len(b)) <= 2


def match_own(asked: str, places: list) -> object | None:
    """Своё место (Мои места, недавние) по названию из вопроса, с учётом падежа; первое совпадение."""
    for p in places:
        first = p.name.split(",")[0].strip()
        if same_place_word(asked, first) or norm(asked) == norm(first):
            return p
    return None


LOCATIVE_ENDINGS = ("е", "і", "и", "у", "ю", "ї")


def place_variants(asked: str) -> list[str]:
    """Что спросить у геокодера: «Киеве» → «Киев», «Киеве»; «London» → «London»."""
    words = asked.split()
    last = words[-1]
    out = []
    low = norm(last)
    if len(last) > 4 and low.endswith("ові"):  # украинский местный падеж: «Харкові» → «Харків»
        out.append(" ".join(words[:-1] + [last[:-3] + "ів"]))
    elif len(last) > 4 and low.endswith("єві"):  # «Києві» → «Київ»
        out.append(" ".join(words[:-1] + [last[:-3] + "їв"]))
    if len(last) > 4 and low.endswith(LOCATIVE_ENDINGS):
        out.append(" ".join(words[:-1] + [last[:-1]]))
    out.append(asked)
    return out


# ---------- Запрос сводки: «Киев завтра», «погода Киев», «погода на 20.12 в Одессе» ----------

WEATHER_WORDS = {"погода", "погоду", "погоды", "погоді", "прогноз", "прогноза", "прогнозу", "weather", "forecast"}
WEEK_WORDS = {"неделю", "неделя", "неделе", "тиждень", "тижня", "week"}
FILLERS = {"в", "во", "у", "на", "in", "for", "для", "on", "the", "a", "какая", "яка", "what", "what's", "whats",
           "is", "покажи", "покажіть", "show", "me", "пожалуйста", "будь", "ласка", "please"}
LOCATIVE_PREPS = {"в", "во", "у", "in"}
# только целые слова: «Середина-Буда» — город, а не среда
WEEKDAY_WORDS = {"понедельник", "вторник", "среда", "среду", "четверг", "пятница", "пятницу", "суббота", "субботу",
                 "воскресенье", "понеділок", "вівторок", "середа", "середу", "четвер", "п'ятниця", "п'ятницю",
                 "субота", "суботу", "неділя", "неділю", "monday", "tuesday", "wednesday", "thursday", "friday",
                 "saturday", "sunday"}


@dataclass
class Request:
    place: str                 # как написано; "" — последнее место
    day: date | None = None    # None — сегодня (обычная сводка)
    week: bool = False         # «на неделю»
    locative: bool = False     # место после «в/у»: «в Киеве» — в падеже, искать с учётом окончания
    weekend: bool = False      # «на выходные»


def parse_request(text: str, today: date) -> Request | None:
    """Название места со словами «погода»/«прогноз», днём или датой — или None (тогда это просто город).
    Вопросы (ask.parse) разбираются раньше; сюда попадает то, что вопросом не стало."""
    raw = (text or "").strip()
    if not raw or len(raw) > 80 or raw.startswith("/") or re.match(r"^[-+]?\d{1,3}[.,]\d+\s*[,;\s]\s*[-+]?\d", raw):
        return None  # координаты — как раньше
    from dates import RELATIVE, full_date

    low = norm(raw)
    day: date | None = None
    relative = find_relative(low)
    if relative:
        (a, b), kind, n = relative
        raw = raw[:a] + " " * (b - a) + raw[b:]
        low = low[:a] + " " * (b - a) + low[b:]
        day = today + timedelta(days=n) if kind == "day" else None
    found = find_date(low)
    if found:
        (a, b), dmy = found
        day = full_date(*dmy, today)
        if day is None:
            return None
        raw = raw[:a] + " " * (b - a) + raw[b:]  # norm() не меняет длину — позиции те же
    marks: list[tuple[str, str]] = [("date", "")] if found or relative else []  # (вид, слово): place/filler/date/…
    week = bool(relative) and relative[1] == "week"
    weekend = bool(relative) and relative[1] == "weekend"
    for w in raw.split():
        lw = norm(w).strip("?!.,;:«»\"")
        if not lw:
            continue
        if lw in WEATHER_WORDS:
            marks.append(("weather", lw))
        elif lw in RELATIVE:
            day = today + timedelta(days=RELATIVE[lw])
            marks.append(("date", lw))
        elif lw in WEEK_WORDS:
            week = True
            marks.append(("week", lw))
        elif lw in WEEKDAY_WORDS:
            day = today + timedelta(days=(_weekday_of(lw) - today.weekday()) % 7)
            marks.append(("date", lw))
        elif lw in FILLERS:
            marks.append(("filler", lw))
        else:
            marks.append(("place", w.strip("?!.;:«»\"")))  # запятая — уточнение: «Бахмач, Черниговская завтра»
    if not any(kind != "place" and kind != "filler" for kind, _w in marks):
        return None
    # служебные слова внутри названия («Ростов на Дону») оставляем, по краям и рядом с «погода», «завтра» — нет
    places = [i for i, (kind, _w) in enumerate(marks) if kind == "place"]
    words, locative = [], False
    if places:
        first, last = places[0], places[-1]
        words = [w for kind, w in marks[first:last + 1] if kind in ("place", "filler")]
        locative = first > 0 and marks[first - 1][0] == "filler" and marks[first - 1][1] in LOCATIVE_PREPS
    return Request(" ".join(words).strip(" ,"), day if day != today else None, week, locative, weekend)
