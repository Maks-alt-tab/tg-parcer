"""Настройки LeadFinder из переменных окружения.

Все значения читаются один раз при старте. Смотри .env.example.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_OVERPASS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)


def _bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on", "да"}


def _int(name: str, default: int) -> int:
    value = os.getenv(name)
    try:
        return int(value) if value not in (None, "") else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    bot_token: str
    webapp_url: str
    host: str = "0.0.0.0"
    port: int = 8080
    mode: str = "webhook"               # webhook | polling
    webhook_path: str = "/tg/webhook"
    webhook_secret: str = ""
    admin_ids: tuple[int, ...] = ()
    allow_dev_auth: bool = False        # разрешить запросы к API без initData (только для локальной отладки!)
    data_dir: str = "data"
    overpass_urls: tuple[str, ...] = DEFAULT_OVERPASS
    nominatim_url: str = "https://nominatim.openstreetmap.org/search"
    user_agent: str = "LeadFinderBot/1.0"
    search_timeout: float = 95.0
    rate_limit_searches: int = 12
    rate_limit_window: int = 600
    cache_ttl: int = 180

    @property
    def base_url(self) -> str:
        return self.webapp_url.rstrip("/")

    @property
    def webhook_url(self) -> str:
        return self.base_url + self.webhook_path

    @property
    def db_path(self) -> Path:
        return Path(self.data_dir) / "leadfinder.db"


def load_settings() -> Settings:
    token = (os.getenv("BOT_TOKEN") or "").strip()
    if not token:
        raise SystemExit(
            "Не задан BOT_TOKEN. Скопируйте .env.example в .env и впишите токен от @BotFather."
        )
    webapp = (os.getenv("WEBAPP_URL") or "").strip().rstrip("/")
    if not webapp:
        raise SystemExit(
            "Не задан WEBAPP_URL — публичный HTTPS-адрес, по которому доступен бот "
            "(например https://leadfinder.example.com)."
        )
    if not webapp.startswith("https://"):
        raise SystemExit(
            "WEBAPP_URL должен начинаться с https:// — Telegram открывает мини-приложения только по HTTPS."
        )
    admins = tuple(
        int(x) for x in (os.getenv("ADMIN_IDS") or "").replace(" ", "").split(",") if x.isdigit()
    )
    urls = tuple(
        u.strip() for u in (os.getenv("OVERPASS_URLS") or "").split(",") if u.strip()
    ) or DEFAULT_OVERPASS
    mode = (os.getenv("MODE") or "webhook").strip().lower()
    if mode not in {"webhook", "polling"}:
        mode = "webhook"
    return Settings(
        bot_token=token,
        webapp_url=webapp,
        host=(os.getenv("HOST") or "0.0.0.0").strip(),
        port=_int("PORT", 8080),
        mode=mode,
        webhook_path=(os.getenv("WEBHOOK_PATH") or "/tg/webhook").strip(),
        webhook_secret=(os.getenv("WEBHOOK_SECRET") or "").strip(),
        admin_ids=admins,
        allow_dev_auth=_bool("ALLOW_DEV_AUTH", False),
        data_dir=(os.getenv("DATA_DIR") or "data").strip(),
        overpass_urls=urls,
        nominatim_url=(
            os.getenv("NOMINATIM_URL") or "https://nominatim.openstreetmap.org/search"
        ).strip(),
        user_agent=(os.getenv("USER_AGENT") or "LeadFinderBot/1.0").strip(),
        search_timeout=float(_int("SEARCH_TIMEOUT", 95)),
        rate_limit_searches=_int("RATE_LIMIT_SEARCHES", 12),
        rate_limit_window=_int("RATE_LIMIT_WINDOW", 600),
        cache_ttl=_int("CACHE_TTL", 180),
    )
