# CLAUDE.md — погодный Telegram-бот

Пиши пользователю (Дмитрий) по-русски. Бот **для личного использования**: не добавляй фичи «для масштаба»
(мультипользовательность, антифлуд, inline-режим), пока он сам не попросит. SQLite, кэш и /stats он попросил (04.12).

## Что это
Telegram-бот @MyWeatherOpenMeteobot на Python 3 + aiogram 3. Погода от Open-Meteo (бесплатно, без ключа),
дополнительно OpenWeatherMap и WAQI (по желанию, ключи в `.env`). Отвечает на название города, координаты
или геолокацию сводкой «сейчас + сегодня» с графиками matplotlib и inline-кнопками. Полный список
возможностей — в `README.md` (есть `README.en.md`).

Основное: погода сейчас/неделя/на дату (архив с 1940), «Мои места» (с переименованием: своё имя
помечено `custom`, `core.own_name` показывает его и для найденного по городу/координатам места), рассылки по расписанию (с днями
недели и условиями), предупреждения (заморозок, гроза, порывы, жара, гололёд, снегопад, туман,
«прогноз изменился», скачок давления, магнитная буря…), тенденция давления и Kp в сводке, качество воздуха и пыльца,
таблица на 3 дня, выходные, радар осадков (RainViewer + OSM), сравнение моделей ECMWF/ICON/GFS,
итоги недели (точность прогноза), сравнение мест, климатическая норма 1991–2020, сравнение со вчера и
с этим днём год назад (`weather.day_vs_yesterday`, `year_ago_text`, `core.add_year_ago`), «Дача» (`/dacha`,
`dacha.py`: заморозки, осадки, почва, полив), поездки (`/trip`: город или маршрут с датами,
прогноз на каждый день, «что взять», напоминание накануне в 18:00 по Киеву), `/ping`,
короткие вопросы текстом и голосом («будет ли дождь в 18:00?» → ответ одной фразой, `ask.py` + `stt.py`),
кнопка меню «➕ Ещё» (`handlers/settings.more_view`: отчёты для последнего места, владельцу — бэкап и статистика),
`/settings` (модель прогноза, источник воздуха, поля краткой сводки, язык), языки ru/uk/en
(язык новому пользователю — из `language_code` Telegram, `Prefs.guess_lang`; выбор языка — после `/start`,
`/language`, `/settings`; при смене языка `relocalize_places` переводит названия мест из геокодера).

## Структура
- `bot.py` — только запуск: диспетчер, роутеры, фоновые задачи (рассылки, предупреждения, напоминания
  о поездках, heartbeat, API для приложения — если задан `API_PORT`).
- `core.py` — общее: хранилища, `core.client` (WeatherClient), кнопки меню, `with_place`, `build_weather`,
  FSM `Input.place/date/sub_time/rename/trip`, `ResetInputMiddleware`, `CurrentUserMiddleware` (contextvar текущего
  пользователя для prefs), `send_prompt`/`drop_prompt`.
- `handlers/` — роутеры aiogram: `places`, `dates`, `subs`, `settings` (настройки, предупреждения, /ping),
  `extras` (радар, модели, итоги недели, дача, логгер прогнозов), `app` (`/app add|list|revoke|full|read` — устройства
  Android-приложения; только в личке, телефон привязан к чату, где сделали `/app add`), `trips` (поездки,
  `trip_reminder`), `weather` (погода, воздух, выходные, /start, /help, вопросы и голосовые).
  **`weather` подключается последним** — его обработчик ловит любой текст
  (сначала как вопрос `ask.parse`, иначе как город).
- Логика без Telegram: `weather.py` (клиент Open-Meteo, retry), `geo.py` (геокодер + Nominatim fallback,
  1 запрос/с, свой User-Agent), `places.py`, `subs.py`, `alerts.py`, `advice.py` (что надеть), `air.py`,
  `astro.py` (солнце, сумерки), `charts.py`, `table.py`, `weekend.py`, `normals.py`, `radar.py`,
  `spread.py` (разброс моделей), `dacha.py`, `trips.py` (разбор маршрута/дат,
  хранилище, прогноз по дням), `review.py` (ForecastLog), `owm.py`, `ensemble.py` («Среднее»),
  `prefs.py`, `dates.py`, `databackup.py` (бэкап в Telegram), `geomag.py` (Kp NOAA, магнитные бури),
  `fsmstore.py` (FSM в базе), `db.py` (SQLite `bot.db`, переезд из JSON), `stats.py` (/stats), `health.py` + `healthcheck.py` (Docker HEALTHCHECK по `heartbeat.json`),
  `ask.py` (разбор коротких вопросов правилами ru/uk/en и ответ одной фразой), `stt.py` (голосовые: faster-whisper),
  `api.py` (HTTP API для Android-приложения, aiohttp, `/api/v1/…`, токен `Authorization: Bearer`; изменения — POST
  только для устройств `/app full` (иначе 403; `POST /api/v1/logout` — телефон отключается сам, любой уровень), через те же хранилища и `handlers.places.rename_everywhere`, каждое
  дублируется в чат «📱 Из приложения: …»),
  `push.py` (push в приложение через FCM HTTP v1, JWT сервисного аккаунта подписывается `cryptography`; выключено без
  `FCM_CREDENTIALS`. **Всё, что бот шлёт сам, — через `push.send(bot, uid, text, kind, key)`** (Telegram + push на
  телефоны этого чата): виды `alert`/`sub`/`trip`/`report`/`backup`/`action`/`test`, ночью 23–7 по Киеву — без звука;
  полная рассылка с графиками идёт в push краткой сводкой; текст push режется по байтам (`push.PUSH_BYTES`, FCM — до 4096 байт); FCM-токен телефона — `POST /api/v1/push`, хранится в записи
  устройства `fcm`; «UNREGISTERED» от FCM — токен удаляется; `/app test` — пробный push только на телефоны этого чата; каждое такое сообщение ещё и пишется в ленту приложения
  `core.app_feed` (`apptokens.AppFeed`, хранилище `app_feed`, до 300 на чат, только если подключён телефон;
  `GET /api/v1/feed?before=`), push несёт номер в ленте и место (`place=`) — нажатие открывает погоду там),
  `apptokens.py` (токены устройств: в базе только SHA-256, хранилище `app_tokens`; очередь удаления QR `app_qr` —
  переживает перезапуск, дочищается при старте `handlers/app.qr_cleaner`).
- `i18n.py` + `translations.py` — переводы (см. правило ниже).
- `tools/` — живые проверки: `check_sources.py` (все модели), `check_languages.py`, `check_ask.py` (вопросы и голос),
  `i18n_keys.py --missing en`.
- `deploy/` — `deploy.sh`, `backup.sh`, `watchdog.sh`, `install-server.sh`, `install-watchdog.sh`, systemd-юнит.
- `tests/` — ~1900 тестов pytest (с параметризацией), включая `test_flows.py` (настоящий диспетчер с фейковой сессией Telegram).
- `android/` — Android-приложение (Kotlin + Jetpack Compose, minSdk 33 — самый старый телефон в семье на Android 13;
  AGP 9.5, Gradle 9.6, compileSdk 37.2 — Compose 1.13 требует 37.1+). Читает `api.py`, подключается QR-кодом из `/app add`.
  Сборка — `.github/workflows/android.yml`: на PR debug-APK + `lintDebug` (NewApi = ошибка) + юнит-тесты, после мержа
  в main — release-APK (R8, ~2,5 МБ, подпись из секретов `ANDROID_KEYSTORE_BASE64/_PASSWORD`, `ANDROID_KEY_ALIAS/_PASSWORD`)
  и выпуск `app-vX.Y.Z` (patch+1 от последнего тега) с `weather-app-X.Y.Z.apk` и `.sha256`. Ручной тег `app-vX.Y.Z` тоже собирает.
  Push: `google-services.json` пишется в CI из секрета `GOOGLE_SERVICES_JSON` (в git нет; без него PR-сборка идёт
  без push, а выпуск падает), каналы уведомлений по видам (ночью — `setSilent`, отдельного тихого канала нет), группы по виду, вкладка «Сообщения» (лента с фильтром, новые снизу), нажатие на push открывает
  погоду места (если есть) или текст; у предупреждений кнопки «Погода» и «Отложить на час» (`SnoozeReceiver`,
  неточный AlarmManager); в настройках — общий выключатель push (выкл. — боту уходит `token: null`) и выбор видов.
  Виджет `WeatherWidget` (RemoteViews, `updatePeriodMillis` 30 мин + кнопка 🔄, `GET /api/v1/widget` —
  первое из «Моих мест», иначе последнее; без связи — последняя удачная сводка).
  Сеть — OkHttp (`Http.kt`): `enqueue` + отмена, срок на каждый запрос (20 с, графики 60), POST сам не повторяется.
  401 от бота → `Live.rejected` → экран подключения с причиной (`Store.reject`), запросов больше нет. `Loader` (`Common.kt`):
  строка «Обновлено в …», данные старше минуты перечитываются при возврате и по push, при сбое остаются прежние.
  Новая версия — карточка раз в сутки при открытии (`Updater.dailyCheck`). Поворот/тема не пересоздают экран (`configChanges`).
  **Две сборки (product flavors)**: `tailnet` (обычное, выпуски `app-v*`, «Latest») и `funnel` — «Погода · Funnel»
  (пакет `.funnel`, зелёный значок и тексты в `src/funnel/res`, `BuildConfig.FUNNEL`, только https) для телефонов без
  Tailscale: ходит на `API_FUNNEL_URL` через Tailscale Funnel, ставится рядом с обычным. Выпуски `funnel-vX.Y.Z`
  (своя нумерация, `--latest=false`) + постоянный prerelease `funnel-latest` (`weather-funnel.apk`, `funnel-version.txt`
  — по нему приложение проверяет обновления). Плагина google-services нет: `build.gradle.kts` сам берёт из
  `google-services.json` ключи клиента своего пакета в `BuildConfig.FB_*`, Firebase запускается в `App.kt`; нет
  клиента `.funnel` в секрете — Funnel без push (предупреждение в CI). Задачи: `assembleDebug lintTailnetDebug
  lintFunnelDebug testTailnetDebugUnitTest testFunnelDebugUnitTest`. Один QR для обоих: `url` (tailnet) и `f` (Funnel);
  приложение сразу меняет токен из QR на постоянный (`POST /api/v1/link`), бот тут же удаляет сообщение с QR.
  Для того же телефона под QR — ссылка `<code>weatherbot://link?u=…&f=…&t=…</code>` (`handlers/app.link_url`): в
  приложении «📋 Вставить ссылку» (буфер обмена), «🖼 QR из фото» (Photo Picker + zxing core, `QrImage.kt`) и
  intent-filter `weatherbot://link`; всё через `connect(raw)` → `Connection.parse` в `ConnectScreen.kt`.
  Бот: запрос с заголовком `Tailscale-Funnel-Request` (его ставит tailscaled) — публичный: без `API_FUNNEL_URL` 403,
  лимиты по IP из `X-Forwarded-For` (`api.Limiter`, 120/мин, 20 неверных токенов/10 мин → 429, верный токен проходит и
  с такого IP), токен обычного приложения (`via: net` — путь первого запроса) через Funnel — 401, `API_FUNNEL_ACTIONS=0` —
  из интернета только просмотр, повтор `/link` 60 с с того же IP отдаёт тот же токен, токен из QR — только
  `/link` и 10 мин (`apptokens.QR_LINK_TTL`); через tailnet старые приложения работают как раньше.
  Правки только в `android/` бота не передеплоивают. Обновление в приложении: HEAD `github.com/…/releases/latest`
  (не api.github.com — лимит 60/ч). Локально: `cd android && ./gradlew assembleDebug lintDebug testDebugUnitTest`
  (нужен Android SDK; облачному контейнеру — доступ к dl.google.com, Maven Central иногда отвечает 429 — повторить).
- Windows: `start_bot.bat` / `stop_bot.bat` / `backup_pull.bat` (скачать свежий бэкап с сервера).

Данные пользователей — SQLite `bot.db` в `DATA_DIR` (на сервере `/opt/weather-bot/data`, в git не попадает).
Таблица `kv(store, key, value JSON)`: одно хранилище = `store` с именем прежнего файла (`saved_places`,
`last_places`, `subscriptions`, `alerts`, `prefs`, `normals`, `forecast_log`, `trips`, `fsm`, `app_tokens`, `app_qr`, `app_feed`), строка = ключ верхнего
уровня (обычно id пользователя). Классы хранилищ держат словарь в памяти, как раньше, и сохраняют через `db.KV`
(пишутся только изменённые ключи, в транзакции). Таблица `usage(day, user, kind, n)` — статистика `/stats`,
`meta` — отметки о переезде. Старые `*.json` при первом чтении переносятся в базу и переименовываются в
`*.json.migrated`; повторно не читаются. Файлами остались служебные `heartbeat.json` (его читает
`healthcheck.py`) и `backup_sent.json`. Конструкторы хранилищ по-прежнему принимают путь `…/name.json` —
база ищется рядом (`path.parent / "bot.db"`), тестам достаточно `tmp_path / "x.json"`.

Префиксы callback-данных: `pk:` выбор города, `r:` обновить, `hr:` по часам, `al:` предупреждения,
`pl:ask:` подтверждение удаления места, `su:` рассылки (и `^s[hti]:`), `cfg:` настройки (не `st:` —
конфликтовал с рассылками), `rd:` радар, `md:` модели, `rv:` итоги, `da:` дача, `tr:` поездки, `mo:` меню «➕ Ещё» (бэкап/статистика). Новый префикс проверяй на пересечения.

## Как запускать
Локально (ПК Дмитрия, `D:\Program\prg_py\Weather_bot`):
- Python — `D:\Program\thonny\python.exe` (3.14). Обычный `python` в удалённых сессиях — заглушка MS Store.
- `.env` рядом с `bot.py`: `BOT_TOKEN` (обязательно), `WAQI_TOKEN`, `OWM_API_KEY`, `DATA_DIR`, `ADMIN_CHAT_ID`
  — образец в `.env.example`. **Ключи никогда не коммить и не вставлять в чаты/логи.**
- ⚠️ **Не запускай бота на ПК, пока работает сервер** — один токен = один экземпляр, иначе
  `TelegramConflictError`. Бот на Windows сейчас остановлен.

Тесты:
```bash
pip install -r requirements.txt pytest pytest-asyncio
MPLBACKEND=Agg python -m pytest tests -q
```
CI гоняет тесты на 3.12 и 3.14 + сборку Docker. Нужны тесты на каждую новую фичу.
Dependabot (`.github/dependabot.yml`): по понедельникам PR с обновлениями pip и Docker (Python в образе
остаётся 3.14 — переход на 3.15 вручную), раз в месяц — GitHub Actions. Сам не мержит: merge = релиз, только с «да» Дмитрия.
Живая проверка в Telegram: web.telegram.org в Chrome Дмитрия (Claude in Chrome). Ввод «/cmd аргументы» +
Enter отправляет только «/cmd» (автодополнение съедает аргументы) — пользуйся inline-кнопками.
Тестовые места/рассылки после проверки удаляй.

## Деплой (важно)
- Сервер (с ~23.11.2026): VPS `57.129.160.122` (hostname `vps-e1465a4c`), 7.7 ГБ RAM / 72 ГБ диск, TZ UTC.
  Docker compose в `/opt/weather-bot` (это git-checkout `main`), контейнер на Python 3.14,
  `restart: unless-stopped`, `.env` доступен только root. Доступ с ПК Дмитрия: `ssh ubuntu@57.129.160.122`
  ключом `~/.ssh/id_ed25519` (вход root этим ключом закрыт), дальше `sudo` для docker и `/opt`, `/var`.
  Git под ubuntu ругается на «dubious ownership» — это нормально. GitHub-секрет `DEPLOY_HOST` указывает сюда.
- Старый сервер `2.29.199.153` (Hetzner) бота больше не держит — **туда не деплой** (будет `TelegramConflictError`);
  там остались чужие для репо `/opt/hetzner-bot` и `monitor_bot`.
- **Автодеплой: каждый push в `main`, прошедший CI, сразу выкатывается на сервер** (GitHub Actions,
  ограниченный ключ с `command=/usr/local/bin/weather-bot-deploy`). **Push в main = релиз — всегда спрашивай
  Дмитрия перед push/merge.** Обычный путь: ветка → PR → его «да» → merge → CI + deploy зелёные.
  Ручной передеплой: `gh workflow run tests.yml --ref main`.
- Бэкап: `weather-bot-backup`, cron 03:30 UTC → `/var/backups/weather-bot` (14 копий, весь `data/`).
  `bot.db` копируется через backup API SQLite (python3 на хосте), не простым `cp`.
  Плюс копия вне сервера: бот по воскресеньям с 09:00 UTC шлёт владельцу zip с `bot.db` + `json/` текстом
  (`databackup.py`, `db.snapshot`, метка `backup_sent.json`), `/backup` — сейчас. Восстановление: остановить бота,
  положить `bot.db` в `data/`, запустить.
- Сторож `weather-bot-watchdog` (cron */5, вне контейнера): контейнер/рестарты, ERROR в логах, бэкап >26 ч,
  диск >80 %, сбои Open-Meteo, перезагрузка. Пишет в `ADMIN_CHAT_ID` или единственному пользователю.
- На старом сервере есть **чужой для репо** `monitor_bot` (`/opt/monitor_bot`, systemd `monitor-bot.service`)
  — он слал «🌐 Сетевые ошибки» / «⚠ Ошибки в логах». Решено оставить как есть.
- **API для приложения** (с 18.12.2026, с согласия Дмитрия): в `.env` `API_PORT=8085` и
  `API_PUBLIC_URL=http://vps-e1465a4c.taile8bb5f.ts.net:8085`; порт опубликован только на 127.0.0.1 файлом
  `/opt/weather-bot/docker-compose.override.yml` (не в git — `git pull` при деплое его не трогает); в tailnet его отдаёт
  `tailscale serve --bg --tcp=8085 tcp://127.0.0.1:8085`. Tailscale на сервере стоял и раньше: там же `serve` 8081 для
  чужого alerts_bot — не трогать, имя хоста не менять. Закрыть доступ: `sudo tailscale serve --tcp=8085 off`.
- **Funnel для «Погода · Funnel»** (с 19.12.2026, с согласия Дмитрия): `tailscale funnel --bg --https=8443 --set-path=/api/v1
  http://127.0.0.1:8085/api/v1`, в `.env` `API_FUNNEL_URL=https://vps-e1465a4c.taile8bb5f.ts.net:8443` (копия
  `.env.bak-20261219-1510`). **Порт 443 `/api/v1` занят Funnel чужого бота «Тревоги» (8081) — не трогать.**
  Выключить: `sudo tailscale funnel --https=8443 off` (+ убрать `API_FUNNEL_URL`, `docker compose up -d`).
- `unattended-upgrades` с авто-перезагрузкой в 02:00 UTC; бот поднимается сам.
- Любые изменения на сервере (`.env`, cron, ssh) — только с явного согласия Дмитрия.

## Правила кода
- **i18n:** каждая видимая пользователю строка — через `_()` (ключ — русский текст, параметры через kw)
  или `N_()` для констант, и с записью в `translations.py` (`T = {"рус": ("укр", "eng")}`).
  Иначе падает `tests/test_i18n.py`. Проверка: `python tools/i18n_keys.py --missing en`.
  **Никогда не используй `_` как «мусорную» переменную** — затеняет `_()`. Тексты сторожа и логов — на русском.
- Тесты подменяют `core.client` и модули `handlers.*` через monkeypatch — держи зависимости через модуль,
  а не `from x import y`, иначе патч не сработает.
- В `Dockerfile` копируются `*.py` и `handlers/` — новую папку с кодом добавь туда.
- Окончания строк — LF (`charts.py` раньше был CRLF; старые патчи могут требовать `git am --ignore-whitespace`).
- Коммиты от `356609369+testbox017-lab@users.noreply.github.com`. Репозиторий публичный — без секретов.

## Решения и почему
- **Только личное использование** → многопользовательские пункты роадмапа отложены (см. ниже).
- **Open-Meteo** — основной источник: бесплатно, без ключа, есть архив, модели, воздух, нормы.
- **Воздух по умолчанию Open-Meteo (CAMS)**: WAQI подключён, но рядом с Бахмачом/Киевом нет живых станций
  (ближайшая ~500 км).
- **OpenWeatherMap** — опциональная модель поверх Open-Meteo (дальше 5 дней, восход, УФ — из Open-Meteo);
  без ключа пункт скрыт. Облачный контейнер Claude не достаёт до api.openweathermap.org — проверять на ПК.
- **«Среднее»** (`ensemble.py`): ECMWF+ICON+GFS+OWM. Подвох: у Open-Meteo в мультимодельном запросе `current`
  общий (первой модели), поэтому «сейчас» каждой модели берётся из hourly на текущий час.
- **Магнитные бури — NOAA SWPC** (`noaa-planetary-k-index-forecast.json`, список объектов, время UTC). Облачный
  контейнер Claude до services.swpc.noaa.gov не достаёт (прокси 403) — формат проверен через WebFetch.
- **Короткие вопросы — правилами, не LLM** (бесплатно, предсказуемо). Обработчик текста в `handlers/weather.by_text`
  сначала пробует `ask.parse`: вопрос = слово темы (дождь/снег/температура/ветер/погода) + «?»/«ли»/«чи»/время.
  Даты в вопросе («на 20.12», «31 декабря») — `ask.find_date`; после «в/до/с» «20.12» — время 20:12.
  Не вопрос — `ask.parse_request`: «погода Киев», «Киев завтра», «погода в Одессе на 20.12», «Львов на неделю»,
  «погода завтра» → сводка на сегодня / на дату (`handlers.dates.send_day`) / на неделю; иначе — поиск города.
  «Какая погода в Москве?» — тоже сводка (без времени). «Снежное», «Морозовск» с большой буквы (`ask._place_like`)
  — место, а не тема вопроса. Место в падеже: «Мои места»/недавние сравниваются по основе (`ask.same_place_word`),
  в геокодер идёт слово без последней буквы, потом как есть.
- **Голос — faster-whisper на сервере** (выбор Дмитрия 04.12, бесплатно; Vosk отклонён — хуже качество).
  Модель по умолчанию `base` (`WHISPER_MODEL`): `small` на ПК (i7, 2 потока) распознавал 3-с фразу ~12 с — медленно.
  `av<19` обязательно: av 19 убрал `open(metadata_errors=)`, faster-whisper 1.2.1 падает с TypeError.
  Пакет только в Docker (`requirements-voice.txt`), без него бот работает, голос — нет. Модель (~150 МБ) качается
  с Hugging Face при первом старте в том `whisper-models` (не в `data/` — не попадает в бэкапы) и грузится в фоне
  (`stt.preload`). Облачный контейнер Claude до huggingface.co не достаёт — проверять на ПК (`tools/check_ask.py --voice`).
- **Sinoptik не сделан** — нет API. Региональная карта погоды — пропущена.
- **WhatsApp/Viber не делаем** — платно (WhatsApp Business API, Viber-боты с 2024), для личного бота не стоит.
- **SQLite без ORM, «ключ → JSON»** (`db.py`): API хранилищ не менялся (другие ветки пишут код параллельно),
  а база даёт атомарную запись и один файл. Журнал по умолчанию (не WAL): бэкап проще, данных мало.
- **Кэш запросов к погоде — в памяти** (`weather.ResponseCache`, в `WeatherClient._get`): прогноз 5 мин, поиск
  городов и Nominatim — сутки, архив — 6 ч, воздух — 15 мин; климат (`fetch_climate`) не кэшируется (норма
  и так в базе). Отдаёт копию ответа — вызывающие меняют данные на месте. Отключить для запроса: `ttl=0`.
- **/stats** — только владельцу (`databackup.owner`). Считаем вид действия (команда, кнопка меню, текст,
  геолокация, группа inline-кнопок по префиксу — `stats.CALLBACK_GROUPS`), сами тексты не сохраняем.
  День — по Киеву. Новый префикс callback-данных добавляй и в `CALLBACK_GROUPS`.
- Графики matplotlib рисуются в потоках (`asyncio.to_thread`), а pyplot не потокобезопасен — публичные функции
  `charts.py` под общим замком (`charts._locked`); новую функцию графика тоже оборачивай.
- Тихие часы 23–7 по местному времени для рассылок «каждые N ч» и предупреждений.
- «Сегодня»/«завтра» в /date и календаре — по Киеву (`dates.LOCAL_TZ`): сервер живёт в UTC.
- Название места для кнопок с координатами (`core.place_name`): «Мои места» → последние 30 мест
  (`LastPlaces`, поле `recent`) → рассылки → предупреждения; иначе «Выбранное место».
- Получателя бэкапа и сторожа без `ADMIN_CHAT_ID` ищем по файлам данных, но не по `prefs.json`
  (туда попадает любой, кто написал боту). Надёжнее задать `ADMIN_CHAT_ID`.
- Сбои отправки рассылок по сети (`TelegramNetworkError` timeout) — повтор через 5 мин до 2 раз (`subs.RETRY_*`).
- Ночные (~01:10 UTC) кратковременные Bad Gateway/Flood со стороны Telegram и короткие обрывы IPv4 —
  норма, сообщения не теряются; контейнер работает только по IPv4. Алерты monitor_bot об этом не трогаем.

## История (кратко)
MVP → выбор одноимённых городов → «Мои места», дата, рассылки → предупреждения → advice, по часам →
/air, /weekend, /compare, норма → рефакторинг на `core.py` + `handlers/` (PR #1) → Python 3.14 в Docker (#2)
→ исправления после тестирования (#3) → /settings: модели и источник воздуха (#4) → сумерки, точка росы,
/table (#5) → поля краткой сводки, Nominatim (#6) → /radar, /models, /review (#7) → сторож сервера (#8) →
heartbeat (#9) → повтор рассылок (#10) → OpenWeatherMap (#11) → «Среднее» (#12) → языки ru/uk/en (#13) →
английский README (#14) → CLAUDE.md (#15) → зимние предупреждения, «прогноз изменился»,
бэкап в Telegram (#16) → давление, магнитные бури, FSM в файле (#17) → полная украинская локализация и выбор языка (#18) → исправления после проверки всего кода (02.12) → переименование мест (#22) → сравнение со вчера/год назад, «Дача», Dependabot (12.2026) → поездки `/trip` (04.12) → SQLite `bot.db`, кэш запросов
к погоде, `/stats` (04.12) → короткие вопросы текстом и голосом (#30) → «➕ Ещё» (#37) → проверка кода 14.12:
даты в вопросах, «Киев завтра», «до 2 ночи», своё название места не теряется. Аватар бота нарисован (`/mnt/project-files/bot-icon/`), установлен через BotFather.

## Что осталось / идеи
Отложено (смысл появится только при многих пользователях): inline-режим, работа в группах, антифлуд. Дмитрий пользуется ботом и присылает пожелания/баги —
новые задачи берём из его отзывов.

## Известные проблемы
- Хранилища держат данные в памяти и пишут в `bot.db` — второй экземпляр бота затрёт изменения первого, не запускай два.
- Первый расчёт нормы для нового места занимает несколько секунд (архив Open-Meteo).
- Пыльца — только Европа; WAQI почти бесполезен в Украине.
- Nominatim ограничен 1 запросом в секунду.
- Кратковременные сетевые сбои Telegram ночью (см. выше) — не баг.
