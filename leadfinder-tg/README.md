# LeadFinder — Telegram Mini App + бот

Поиск организаций, которым нужен сайт (салоны, кафе, небольшие магазины), в виде
Telegram-бота с мини-приложением. Внутри — тот же интерфейс LeadFinder, что и в
однофайловой версии, плюс сервер, бот и выгрузка CSV прямо в чат.

```
Пользователь → Telegram → бот / кнопка меню
                             ↓
                     app/index.html  (Mini App, внутри Telegram)
                             ↓ fetch /api/search, /api/export
                 aiohttp-сервер (bot/web.py) ──→ Nominatim + Overpass API
                             ↓
                 бот (aiogram) → отправляет CSV в чат
```

## Что внутри

```
leadfinder-tg/
├── bot/
│   ├── main.py       — запуск бота + веб-сервера (webhook или polling)
│   ├── web.py        — HTTP API: /api/search, /api/export, /api/me, раздача Mini App
│   ├── handlers.py   — команды бота: /start, /app, /help, /stats
│   ├── auth.py       — проверка подписи initData (HMAC-SHA256)
│   ├── geo.py        — геокодер, Overpass, скоринг лидов (порт логики из браузера)
│   ├── storage.py    — SQLite: пользователи и счётчики поисков (для /stats)
│   ├── config.py     — настройки из переменных окружения
│   └── serve.py      — только веб-сервер, для локального просмотра в браузере
├── app/index.html    — само мини-приложение (один файл, telegram-web-app.js подключён)
├── tests/            — 22 теста: подпись initData, логика поиска, API
├── Dockerfile, docker-compose.yml, Caddyfile — деплой одной командой с HTTPS
├── requirements.txt, .env.example
└── README.md
```

## Быстрый старт (продакшен на VPS, ~15 минут)

Нужен сервер с публичным IP и доменом, у которого A-запись указывает на этот сервер.
Подойдёт самый дешёвый VPS (1 vCPU / 1 ГБ) с Ubuntu и установленным Docker.

### 1. Бот у @BotFather

1. `/newbot` → имя и username → сохраните **токен**.
2. (необязательно) `/setdescription`, `/setuserpic` — оформление.
3. Кнопку меню настраивать не нужно: бот выставит её сам при старте
   (`MenuButtonWebApp` → ваш `WEBAPP_URL`).

### 2. Домен и HTTPS

Telegram открывает мини-приложения **только по HTTPS**. В комплекте уже есть Caddy —
он сам получит сертификат Let's Encrypt.

В `Caddyfile` замените `leadfinder.example.com` на свой домен.

### 3. Настройки

```bash
cp .env.example .env
nano .env
```

Минимум, что нужно заполнить:

| Переменная | Что это |
|---|---|
| `BOT_TOKEN` | токен от @BotFather |
| `WEBAPP_URL` | `https://ваш-домен` (без слеша в конце) |
| `WEBHOOK_SECRET` | любая случайная строка (`openssl rand -hex 24`) |
| `ADMIN_IDS` | ваш Telegram ID (для `/stats`, узнать у @userinfobot) |

### 4. Запуск

```bash
docker compose up -d --build
docker compose logs -f leadfinder
```

Проверка: откройте `https://ваш-домен/health` — должно быть `{"ok": true, ...}`.

Вебхук ставится автоматически при старте (`WEBAPP_URL + /tg/webhook`), режим по
умолчанию — `MODE=webhook`.

### 5. Проверка в Telegram

1. Напишите боту `/start` → появится кнопка **«🗺 Открыть LeadFinder»**.
2. Кнопка слева от поля ввода (Menu) тоже откроет приложение.
3. Введите город, выберите сферы, нажмите «Найти лиды».
4. Кнопка «Отправить CSV в чат» пришлёт файл в этот же чат.
5. `/stats` (для администратора) — пользователи, поиски, сколько лидов найдено.

## Запуск без Docker (VPS или локально)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # заполните BOT_TOKEN и WEBAPP_URL
python -m bot.main
```

Для HTTPS перед процессом нужен reverse-proxy (Caddy/nginx) — можно взять тот же
`Caddyfile`. Либо запустить в режиме `MODE=polling`: бот сам опрашивает Telegram,
но `WEBAPP_URL` всё равно должен быть публичным HTTPS (туннель, см. ниже).

## Локальная отладка

**Только интерфейс в браузере (без Telegram и без бота):**

```bash
python -m bot.serve     # http://localhost:8080
```

**Полный цикл с Telegram на своей машине:**

```bash
# 1. Поднимите туннель и получите HTTPS-адрес
cloudflared tunnel --url http://localhost:8080      # или: ngrok http 8080

# 2. В .env или в командной строке:
MODE=polling ALLOW_DEV_AUTH=false WEBAPP_URL=https://<адрес-туннеля> python -m bot.main
```

В режиме `polling` вебхук не нужен, Mini App откроется по адресу туннеля.
`ALLOW_DEV_AUTH=true` разрешает запросы к API без `initData` — **только для локальной
отладки**, в продакшене всегда `false`.

## Как это работает

### Авторизация

Каждый запрос к `/api/*` несёт заголовок `X-Telegram-Init-Data: <initData>` (его
выставляет сам Telegram, подписанный токеном бота). Сервер проверяет подпись
HMAC-SHA256 и срок (`auth_date` не старше суток) в `bot/auth.py`:

```
secret_key = HMAC_SHA256(key="WebAppData", msg=bot_token)
подпись    = HMAC_SHA256(key=secret_key, msg=sorted_init_data_without_hash)
```

Без валидной подписи — `401`. Пользователь берётся из поля `user`.

### API

| Метод | Путь | Что делает |
|---|---|---|
| GET | `/` , `/app` | отдаёт `app/index.html` |
| GET | `/health` | проверка живости |
| GET | `/api/me` | профиль + число поисков пользователя |
| POST | `/api/search` | `{city, spheres[], autoRadius, radiusKm, onlyNoSite}` → `{leads[], counts, log[]}` |
| POST | `/api/export` | `{city, leads[]}` → бот отправляет CSV в чат, ответ `{ok, sent}` |

Особенности сервера:

- **Кэш**: одинаковые запросы 3 минуты обслуживаются из памяти (`CACHE_TTL`).
- **Лимит**: 12 поисков за 10 минут на пользователя (`RATE_LIMIT_SEARCHES`, `RATE_LIMIT_WINDOW`) → `429`.
- **Overpass**: три зеркала по очереди, не больше 2 параллельных запросов ко всем пользователям.
- **Только сервер ходит в сеть**: у пользователя не нужны CORS-обходы, ключи и т.п.
- Коды ошибок: `400` — неверный запрос, `401` — нет/плохой initData, `429` — лимит,
  `502` — геокодер/Overpass не ответили, `503` — бот недоступен.

### Mini App

`app/index.html` — тот же интерфейс, плюс интеграция с Telegram:

- `telegram-web-app.js`, `tg.ready()`, `tg.expand()`, отключены вертикальные свайпы;
- тема: светлая/тёмная выбирается по `tg.colorScheme`, шапка и фон красятся `setHeaderColor`/`setBackgroundColor`, событие `themeChanged` учитывается; ручной переключатель темы важнее;
- кнопка «Назад» Telegram показывается, когда выбран фильтр, и сбрасывает фильтр;
- `HapticFeedback` на поиск/успех/ошибку/выбор фильтра;
- внешние ссылки (карта, сайт) открываются через `tg.openLink` — в браузере Telegram, а не внутри окна;
- `safe-area` (вырезы экрана) и `100dvh` учтены;
- без интернета/вне Telegram (файл открыт локально, `file://`) поиск сам переключается на прямой запрос к Nominatim/Overpass — как в исходной однофайловой версии.

## Переменные окружения

| Переменная | По умолчанию | Описание |
|---|---|---|
| `BOT_TOKEN` | — | токен бота (обязательно) |
| `WEBAPP_URL` | — | публичный HTTPS-адрес (обязательно) |
| `HOST`, `PORT` | `0.0.0.0`, `8080` | где слушает сервер |
| `MODE` | `webhook` | `webhook` или `polling` |
| `WEBHOOK_PATH` | `/tg/webhook` | путь вебхука |
| `WEBHOOK_SECRET` | — | секрет для заголовка `X-Telegram-Bot-Api-Secret-Token` |
| `ADMIN_IDS` | — | Telegram ID администраторов через запятую |
| `ALLOW_DEV_AUTH` | `false` | разрешить API без initData (только отладка!) |
| `DATA_DIR` | `data` | папка для SQLite |
| `SEARCH_TIMEOUT` | `95` | таймаут запроса к Overpass, сек |
| `RATE_LIMIT_SEARCHES` / `RATE_LIMIT_WINDOW` | `12` / `600` | лимит поисков на окно (сек) |
| `CACHE_TTL` | `180` | время жизни кэша, сек |
| `OVERPASS_URLS` | 3 зеркала | список через запятую |
| `USER_AGENT` | `LeadFinderBot/1.0` | User-Agent для Nominatim/Overpass (по правилам OSM укажите контакт) |

## Тесты

```bash
pip install pytest
python -m pytest tests -q        # 22 теста: auth, geo, API
```

Тесты не ходят в сеть и не требуют Telegram: геокодер и Overpass подменяются,
`initData` подписывается тестовым токеном.

## Частые проблемы

| Симптом | Причина и решение |
|---|---|
| Кнопка «Открыть» есть, но приложение не грузится | `WEBAPP_URL` должен быть `https://…`, без слеша в конце, и открываться снаружи (`/health`). Проверьте фаервол и что Caddy получил сертификат. |
| `401 Откройте приложение через Telegram-бота…` | Запрос пришёл без подписи (открыли URL в обычном браузере) либо `BOT_TOKEN` в `.env` не от того бота. |
| `Слишком много поисков подряд` | Сработал лимит — подождите или поднимите `RATE_LIMIT_SEARCHES`. |
| `Все серверы Overpass недоступны` | Перегружены зеркала OSM. Повторите позже, добавьте свои зеркала в `OVERPASS_URLS`. |
| CSV не приходит в чат | Пользователь ни разу не писал боту — нажмите `/start` и повторите. |
| Вебхук не ставится | Проверьте, что `WEBAPP_URL` открывается снаружи по HTTPS и порт 443 доступен. Логи: `docker compose logs -f`. |
| После смены кода приложение показывает старое | Telegram кэширует WebView: закройте приложение, в боте отправьте `/start` заново. Заголовок `Cache-Control: no-cache` уже отдаётся. |

## Безопасность

- Подпись `initData` проверяется на каждом запросе к API, срок жизни — сутки.
- `WEBHOOK_SECRET` защищает вебхук от поддельных обновлений.
- Ничего не пишем, кроме id/имени пользователя и счётчиков поиска (SQLite в `data/`).
- CSV формируется на сервере с защитой от формул Excel (`=`, `@`, `+` в начале строки).
- Перед публикацией: `ALLOW_DEV_AUTH=false`, `WEBHOOK_SECRET` — случайная строка, `.env` не в git.
