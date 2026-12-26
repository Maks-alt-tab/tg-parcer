"""Хендлеры бота: /start, /app, /help, /stats и ответ на прочие сообщения."""
from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo

from .config import Settings
from .storage import Storage

router = Router(name="leadfinder")

HELP_TEXT = (
    "<b>LeadFinder</b> — находит салоны, кафе и небольшие магазины, которым нужен сайт.\n\n"
    "Команды:\n"
    "/start — открыть приложение\n"
    "/app — кнопка запуска приложения\n"
    "/help — эта справка\n\n"
    "Внутри приложения:\n"
    "• введите город и выберите сферы;\n"
    "• настройте радиус (авто — по размеру города);\n"
    "• получите список организаций с телефоном и приоритетом;\n"
    "• кнопка «Отправить CSV в чат» пришлёт таблицу сюда, в этот чат.\n\n"
    "Данные: © участники OpenStreetMap (ODbL) · Overpass API."
)


def app_keyboard(settings: Settings) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🗺 Открыть LeadFinder",
                    web_app=WebAppInfo(url=settings.webapp_url),
                )
            ]
        ]
    )


@router.message(CommandStart())
async def cmd_start(message: Message, settings: Settings, storage: Storage) -> None:
    if message.from_user:
        await storage.touch_user(
            {
                "id": message.from_user.id,
                "username": message.from_user.username,
                "first_name": message.from_user.first_name,
            }
        )
    name = message.from_user.first_name if message.from_user else ""
    greeting = f"Привет, {name}! 👋" if name else "Привет! 👋"
    await message.answer(
        f"{greeting}\n\n"
        "Я <b>LeadFinder</b> — нахожу салоны, кафе и небольшие магазины, которым нужен сайт.\n\n"
        "1. Нажмите кнопку ниже — откроется мини-приложение.\n"
        "2. Введите город, выберите сферы и нажмите «Найти лиды».\n"
        "3. Готовую таблицу пришлю файлом CSV прямо в этот чат.\n\n"
        "Данные: © участники OpenStreetMap (ODbL) · Overpass API.",
        reply_markup=app_keyboard(settings),
    )


@router.message(Command("app"))
async def cmd_app(message: Message, settings: Settings) -> None:
    await message.answer(
        "Нажмите кнопку, чтобы открыть приложение 👇",
        reply_markup=app_keyboard(settings),
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP_TEXT)


@router.message(Command("stats"))
async def cmd_stats(message: Message, settings: Settings, storage: Storage) -> None:
    if not message.from_user or message.from_user.id not in settings.admin_ids:
        await message.answer("Команда доступна только администратору.")
        return
    data = await storage_global_stats(storage)
    await message.answer(
        "<b>Статистика LeadFinder</b>\n\n"
        f"Пользователей: {data['users']} (за сутки: +{data['users_day']})\n"
        f"Поисков: {data['searches']} (за сутки: {data['searches_day']})\n"
        f"Найдено организаций: {data['leads']}",
        reply_markup=None,
    )


async def storage_global_stats(storage: Storage) -> dict:
    import asyncio

    return await asyncio.to_thread(storage.global_stats)


@router.message()
async def fallback(message: Message, settings: Settings) -> None:
    await message.answer(
        "Я понимаю команды /start и /help. Чтобы искать лиды, нажмите кнопку ниже.",
        reply_markup=app_keyboard(settings),
    )
