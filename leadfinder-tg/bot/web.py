"""HTTP-сервер LeadFinder: раздаёт Mini App и API для него.

Маршруты:
  GET  /                 — страница мини-приложения (app/index.html)
  GET  /health           — проверка живости
  GET  /api/me           — кто я (проверка авторизации по initData)
  POST /api/search       — поиск лидов (геокодер + Overpass + скоринг)
  POST /api/export       — собрать CSV и отправить файл в чат с ботом

Все /api/* требуют заголовок X-Telegram-Init-Data (или Authorization: tma <initData>).
"""
from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from pathlib import Path

from aiohttp import web

from .auth import AuthError, validate_init_data
from .config import Settings
from .storage import Storage
from .geo import (
    SPHERES,
    GeoError,
    build_query,
    clamp,
    fetch_overpass,
    fmt_km,
    geocode,
    process_elements,
)

# Ключи приложения aiohttp
SETTINGS_KEY = web.AppKey("settings", Settings)
BOT_KEY = web.AppKey("bot", object)
STORAGE_KEY = web.AppKey("storage", Storage)
LIMITS_KEY = web.AppKey("limits", dict)
CACHE_KEY = web.AppKey("cache", dict)
SEM_KEY = web.AppKey("overpass_sem", asyncio.Semaphore)
SESSION_KEY = web.AppKey("session", object)

APP_DIR = Path(__file__).resolve().parent.parent / "app"
INDEX_FILE = APP_DIR / "index.html"

CSV_HEAD = [
    "Приоритет", "Балл", "Название", "Сфера", "Город", "Телефон", "Сайт",
    "Адрес", "Широта", "Долгота", "Ссылка OSM",
]
PRIORITY_LABEL = {"A": "Высокий", "B": "Средний", "C": "Низкий"}


# ---------------------------------------------------------------------------
# JSON-ответы
# ---------------------------------------------------------------------------
def json_error(status: int, message: str, headers: dict | None = None) -> web.Response:
    """Готовый JSON-ответ с ошибкой (для return ...)."""
    return web.json_response({"ok": False, "error": message}, status=status, headers=headers)


class ApiError(web.HTTPException):
    """JSON-ошибка, которую можно бросить из любого места хендлера.

    aiohttp перехватывает только HTTPException, поэтому обычный Response бросать нельзя.
    """

    status_code = 400

    def __init__(self, status: int, message: str, headers: dict | None = None):
        self.status_code = status
        super().__init__(
            text=json.dumps({"ok": False, "error": message}, ensure_ascii=False),
            content_type="application/json",
            headers=headers,
        )
        self.message = message


# ---------------------------------------------------------------------------
# Авторизация и лимиты
# ---------------------------------------------------------------------------
def get_user(request: web.Request) -> dict:
    """Достаёт пользователя из подписанного initData. Бросает web.HTTPException."""
    settings: Settings = request.app[SETTINGS_KEY]
    raw = request.headers.get("X-Telegram-Init-Data", "").strip()
    if not raw:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.lower().startswith("tma "):
            raw = auth_header[4:].strip()

    if raw:
        try:
            data = validate_init_data(raw, settings.bot_token)
        except AuthError as exc:
            raise ApiError(401, str(exc))
        user = data["user"]
        if not user.get("id"):
            raise ApiError(401, "В initData нет пользователя")
        return user

    if settings.allow_dev_auth:
        return {"id": 0, "first_name": "Разработчик", "dev": True}

    raise ApiError(401, "Откройте приложение через Telegram-бота: /start → «Открыть LeadFinder»")


def check_rate_limit(request: web.Request, user_id: int) -> None:
    settings: Settings = request.app[SETTINGS_KEY]
    if user_id == 0:  # dev-режим без лимитов
        return
    limits: dict[int, deque] = request.app[LIMITS_KEY]
    now = time.time()
    bucket = limits.setdefault(user_id, deque())
    while bucket and now - bucket[0] > settings.rate_limit_window:
        bucket.popleft()
    if len(bucket) >= settings.rate_limit_searches:
        retry = int(settings.rate_limit_window - (now - bucket[0])) + 1
        raise ApiError(
            429,
            f"Слишком много поисков подряд. Попробуйте снова через {retry} с.",
            headers={"Retry-After": str(retry)},
        )
    bucket.append(now)
    if len(limits) > 5000:  # чтобы словарь не рос бесконечно
        for key in list(limits)[:2000]:
            if not limits[key]:
                limits.pop(key, None)


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------
def _cell(value) -> str:
    text = "" if value is None else str(value)
    if text[:1] in ("=", "@") or (text[:1] in ("+", "-") and not text[1:2].isdigit()):
        text = "'" + text  # защита от формул Excel, телефоны «+7…» не трогаем
    if any(ch in text for ch in ';"\n\r'):
        text = '"' + text.replace('"', '""') + '"'
    return text


def clean_leads(raw_leads) -> list[dict]:
    """Принимает от клиента только то, что нужно для CSV, и обрезает длину."""
    if not isinstance(raw_leads, list):
        return []
    out: list[dict] = []
    for item in raw_leads[:800]:
        if not isinstance(item, dict):
            continue
        row = {}
        for key in (
            "priority", "score", "name", "sphereLabel", "city", "phone",
            "website", "address", "lat", "lon", "osmUrl",
        ):
            value = item.get(key, "")
            row[key] = value if isinstance(value, (int, float)) else str(value or "")[:300]
        if row["name"]:
            out.append(row)
    return out


def build_csv(leads: list[dict]) -> bytes:
    lines = [";".join(CSV_HEAD)]
    for lead in leads:
        lat, lon = lead.get("lat", ""), lead.get("lon", "")
        if isinstance(lat, (int, float)):
            lat = f"{lat:.6f}"
        if isinstance(lon, (int, float)):
            lon = f"{lon:.6f}"
        row = [
            PRIORITY_LABEL.get(lead.get("priority"), lead.get("priority")),
            lead.get("score"),
            lead.get("name"),
            lead.get("sphereLabel"),
            lead.get("city"),
            lead.get("phone"),
            lead.get("website"),
            lead.get("address"),
            lat,
            lon,
            lead.get("osmUrl"),
        ]
        lines.append(";".join(_cell(v) for v in row))
    return ("\ufeff" + "\r\n".join(lines)).encode("utf-8")


def csv_filename(city: str) -> str:
    safe = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in (city or "leads"))
    safe = safe.strip("_")[:40] or "leads"
    return f"leadfinder_{safe}_{time.strftime('%Y-%m-%d')}.csv"


# ---------------------------------------------------------------------------
# Хендлеры
# ---------------------------------------------------------------------------
async def index(_request: web.Request) -> web.FileResponse:
    if not INDEX_FILE.exists():
        raise web.HTTPServiceUnavailable(text="app/index.html не найден")
    return web.FileResponse(INDEX_FILE, headers={"Cache-Control": "no-cache"})


async def health(_request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "service": "leadfinder", "ts": int(time.time())})


async def api_me(request: web.Request) -> web.Response:
    user = get_user(request)
    storage = request.app[STORAGE_KEY]
    await asyncio.to_thread(storage.touch_user, user)
    stats = await asyncio.to_thread(storage.user_stats, int(user.get("id") or 0))
    return web.json_response(
        {"ok": True, "user": {"id": user.get("id"), "first_name": user.get("first_name", "")}, **stats}
    )


async def api_search(request: web.Request) -> web.Response:
    user = get_user(request)
    settings: Settings = request.app[SETTINGS_KEY]
    user_id = int(user.get("id") or 0)
    check_rate_limit(request, user_id)

    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError):
        return json_error(400, "Некорректный JSON")
    if not isinstance(body, dict):
        return json_error(400, "Ожидался JSON-объект")

    city = str(body.get("city") or "").strip()[:120]
    if not city:
        return json_error(400, "Введите город")

    spheres = [s for s in (body.get("spheres") or []) if s in SPHERES]
    if not spheres:
        return json_error(400, "Выберите хотя бы одну сферу")

    auto_radius = bool(body.get("autoRadius", True))
    try:
        radius_km = int(clamp(float(body.get("radiusKm", 6)), 1, 25))
    except (TypeError, ValueError):
        radius_km = 6
    only_no_site = bool(body.get("onlyNoSite", True))

    cache: dict = request.app[CACHE_KEY]
    cache_key = (city.lower(), tuple(sorted(spheres)), auto_radius, radius_km, only_no_site)
    now = time.time()

    cached = cache.get(cache_key)
    if cached and now - cached["ts"] < settings.cache_ttl:
        data = dict(cached["data"])
        data["cached"] = True
        return web.json_response(data)

    logs: list[dict] = []
    session: aiohttp.ClientSession = request.app[SESSION_KEY]
    semaphore: asyncio.Semaphore = request.app[SEM_KEY]

    try:
        place = await geocode(session, settings, city)
        logs.append({"msg": "Город найден: " + ", ".join(str(place["displayName"]).split(",")[:3]), "type": "ok"})

        radius_m = place["autoRadius"] if auto_radius else radius_km * 1000.0
        logs.append(
            {
                "msg": f"Радиус: {'авто' if auto_radius else 'вручную'} — {fmt_km(radius_m)}",
                "type": "info",
            }
        )

        query = build_query(spheres, place["lat"], place["lon"], radius_m)
        async with semaphore:
            elements, warnings = await fetch_overpass(session, settings, query)
        for text in warnings:
            logs.append({"msg": text, "type": "warn"})
        logs.append({"msg": f"Получено объектов: {len(elements)}", "type": "ok"})

        leads = process_elements(elements, spheres, city, place, radius_m, only_no_site)
        high = sum(1 for lead in leads if lead["priority"] == "A")

        data = {
            "ok": True,
            "place": {"displayName": place["displayName"]},
            "radiusM": round(radius_m),
            "found": len(elements),
            "leads": leads,
            "counts": {"all": len(leads), "high": high, "phone": sum(1 for x in leads if x["phone"])},
            "log": logs,
        }
        cache[cache_key] = {"ts": now, "data": data}
        if len(cache) > 200:
            for key in list(cache)[:100]:
                cache.pop(key, None)

        storage = request.app[STORAGE_KEY]
        await asyncio.to_thread(storage.touch_user, user)
        await asyncio.to_thread(
            storage.record_search, user_id, city, spheres, round(radius_m), len(leads), high
        )
        return web.json_response(data)

    except GeoError as exc:
        logs.append({"msg": str(exc), "type": "err"})
        return web.json_response({"ok": False, "error": str(exc), "log": logs}, status=502)


async def api_export(request: web.Request) -> web.Response:
    user = get_user(request)
    bot = request.app[BOT_KEY]
    try:
        body = await request.json()
    except (json.JSONDecodeError, ValueError):
        return json_error(400, "Некорректный JSON")

    body = body if isinstance(body, dict) else {}
    leads = clean_leads(body.get("leads"))
    if not leads:
        return json_error(400, "Нет данных для выгрузки")
    if bot is None:
        return json_error(503, "Бот недоступен")

    filename = csv_filename(str(body.get("city") or ""))
    content = build_csv(leads)
    caption = f"📄 LeadFinder — {len(leads)} организаций"

    from aiogram.types import BufferedInputFile
    from aiogram.exceptions import TelegramAPIError

    try:
        await bot.send_document(
            chat_id=int(user.get("id") or 0),
            document=BufferedInputFile(content, filename=filename),
            caption=caption,
        )
    except TelegramAPIError as exc:
        return json_error(
            400,
            "Не получилось отправить файл: напишите боту /start и попробуйте снова",
        )

    return web.json_response({"ok": True, "sent": len(leads), "filename": filename})


# ---------------------------------------------------------------------------
# Сборка приложения
# ---------------------------------------------------------------------------
def create_app(settings: Settings, bot=None, storage=None) -> web.Application:
    app = web.Application(client_max_size=2 * 1024 * 1024)
    app[SETTINGS_KEY] = settings
    app[BOT_KEY] = bot
    app[STORAGE_KEY] = storage
    app[LIMITS_KEY] = {}
    app[CACHE_KEY] = {}
    app[SEM_KEY] = asyncio.Semaphore(2)

    async def on_startup(app_: web.Application) -> None:
        import aiohttp

        app_[SESSION_KEY] = aiohttp.ClientSession(
            headers={"User-Agent": settings.user_agent, "Accept": "application/json"}
        )

    async def on_cleanup(app_: web.Application) -> None:
        session = app_.get(SESSION_KEY)
        if session is not None and not session.closed:
            await session.close()

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    app.router.add_get("/", index)
    app.router.add_get("/app", index)
    app.router.add_get("/app/", index)
    app.router.add_get("/health", health)
    app.router.add_get("/api/health", health)
    app.router.add_get("/api/me", api_me)
    app.router.add_post("/api/search", api_search)
    app.router.add_post("/api/export", api_export)

    return app
