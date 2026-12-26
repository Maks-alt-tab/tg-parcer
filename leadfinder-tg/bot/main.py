"""Точка входа: запускает бота и веб-сервер (Mini App + API) в одном процессе.

Режимы:
  MODE=webhook — сервер слушает PORT, Telegram шлёт обновления на WEBAPP_URL + /tg/webhook
  MODE=polling — бот сам забирает обновления; сервер всё равно нужен для Mini App

Запуск:  python -m bot.main
"""
from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
from aiohttp import web

from .config import Settings, load_settings
from .handlers import router
from .storage import Storage
from .web import create_app

log = logging.getLogger("leadfinder")


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-7s %(name)s: %(message)s",
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)


async def set_commands(bot: Bot) -> None:
    try:
        await bot.set_my_commands(
            [
                BotCommand(command="start", description="Открыть LeadFinder"),
                BotCommand(command="app", description="Кнопка запуска приложения"),
                BotCommand(command="help", description="Справка"),
            ]
        )
    except Exception:
        log.warning("Не удалось установить список команд", exc_info=True)


async def set_menu_button(bot: Bot, settings: Settings) -> None:
    try:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="Открыть LeadFinder",
                web_app=WebAppInfo(url=settings.webapp_url),
            )
        )
    except Exception:  # не критично — кнопка есть и в /start
        log.warning("Не удалось установить кнопку меню — она останется только в сообщении /start", exc_info=True)


async def main() -> None:
    setup_logging()
    settings = load_settings()
    storage = Storage(settings.db_path)

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(settings=settings, storage=storage)
    dp.include_router(router)

    app = create_app(settings, bot=bot, storage=storage)

    if settings.mode == "webhook":
        from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

        SimpleRequestHandler(
            dispatcher=dp,
            bot=bot,
            secret_token=settings.webhook_secret or None,
        ).register(app, path=settings.webhook_path)
        setup_application(app, dp, bot=bot)

    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, settings.host, settings.port)
    await site.start()

    me = await bot.get_me()
    log.info("Бот: @%s", me.username)
    log.info("Приложение: %s", settings.webapp_url)
    log.info("Сервер: http://%s:%s  (режим %s)", settings.host, settings.port, settings.mode)

    await set_commands(bot)
    await set_menu_button(bot, settings)

    try:
        if settings.mode == "webhook":
            await bot.set_webhook(
                url=settings.webhook_url,
                secret_token=settings.webhook_secret or None,
                allowed_updates=dp.resolve_used_update_types(),
                drop_pending_updates=True,
            )
            log.info("Вебхук установлен: %s", settings.webhook_url)
            await asyncio.Event().wait()
        else:
            await bot.delete_webhook(drop_pending_updates=True)
            log.info("Polling запущен")
            await dp.start_polling(bot)
    finally:
        log.info("Останавливаюсь…")
        await runner.cleanup()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Остановлено")
