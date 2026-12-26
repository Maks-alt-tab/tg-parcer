"""Запуск только веб-сервера (без Telegram-бота) — для просмотра интерфейса в браузере.

    python -m bot.serve          # http://localhost:8080

Авторизация отключена (ALLOW_DEV_AUTH), бот не запускается, кнопка «Скачать CSV»
работает как обычное скачивание файла. Для продакшена используйте `python -m bot.main`.
"""
from __future__ import annotations

import os
from aiohttp import web

from .config import Settings
from .storage import Storage
from .web import create_app


def main() -> None:
    settings = Settings(
        bot_token=os.getenv("BOT_TOKEN") or "0:dev",
        webapp_url=os.getenv("WEBAPP_URL") or "http://localhost:8080",
        host=os.getenv("HOST", "127.0.0.1"),
        port=int(os.getenv("PORT", "8080")),
        mode="polling",
        allow_dev_auth=True,
        data_dir=os.getenv("DATA_DIR", "data"),
        cache_ttl=0,
    )
    storage = Storage(settings.db_path)
    app = create_app(settings, bot=None, storage=storage)
    print(f"LeadFinder: http://{settings.host}:{settings.port}  (только просмотр, без бота)")
    web.run_app(app, host=settings.host, port=settings.port, print=None)


if __name__ == "__main__":
    main()
