"""Меню команд Telegram: обычным людям только /start, мастеру ещё и служебные."""
from __future__ import annotations

from aiogram import Bot
from aiogram.types import BotCommand, BotCommandScopeChat

PUBLIC_COMMANDS = [BotCommand(command="start", description="Главное меню")]
ADMIN_COMMANDS = PUBLIC_COMMANDS + [
    BotCommand(command="admin", description="Панель мастера"),
    BotCommand(command="block", description="Закрыть время"),
    BotCommand(command="blocks", description="Закрытое время"),
    BotCommand(command="invite", description="Ссылка для нового мастера"),
]


async def set_admin_commands(bot: Bot, chat_id: int) -> None:
    await bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(chat_id=chat_id))
