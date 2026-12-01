from __future__ import annotations

import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommandScopeAllPrivateChats, BotCommandScopeDefault, ErrorEvent

from .commands import PUBLIC_COMMANDS, set_admin_commands
from .config import load_business, load_settings
from .db import Database
from .handlers import admin, client
from .reminders import reminder_loop

log = logging.getLogger(__name__)


async def run() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = load_settings()
    biz = load_business(settings.business_file)

    db = Database(settings.db_path)
    await db.connect()

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    # db, biz, settings автоматически подставляются в хендлеры по имени аргумента
    dp = Dispatcher(storage=MemoryStorage(), db=db, biz=biz, settings=settings)
    dp.include_router(admin.router)  # админ-роутер первым: свои фильтры
    dp.include_router(client.router)

    @dp.error()
    async def on_error(event: ErrorEvent) -> bool:
        """Любой сбой в обработчике: пишем в лог с трассировкой и не оставляем клиента в тишине."""
        log.exception("Необработанная ошибка в обработчике", exc_info=event.exception)
        update = event.update
        try:
            if update.callback_query:
                await update.callback_query.answer("Что-то пошло не так. Попробуйте ещё раз: /start", show_alert=True)
            elif update.message:
                await update.message.answer("Что-то пошло не так 😔 Попробуйте ещё раз: /start")
        except Exception:
            pass
        return True

    # Всем обычным пользователям в меню только /start. Задаём обе общие области явно,
    # чтобы старые команды (например, заданные через BotFather) не перебили наше меню.
    for public_scope in (BotCommandScopeDefault(), BotCommandScopeAllPrivateChats()):
        await bot.set_my_commands(PUBLIC_COMMANDS, scope=public_scope)

    admins = await db.effective_admins(settings.admin_ids)
    claim_pending = bool(settings.claim_code) and not await db.claim_used()
    if not admins and not claim_pending:
        log.warning("Нет ни одного мастера: заполните ADMIN_IDS или ADMIN_CLAIM_CODE в .env!")
    if claim_pending:
        username = (await bot.me()).username
        log.info("Ссылка для владельца бизнеса (одноразовая): https://t.me/%s?start=admin_%s",
                 username, settings.claim_code)
    for admin_id in admins:
        try:  # мастеру в меню команд показываем и служебные
            await set_admin_commands(bot, admin_id)
        except Exception as e:  # мастер ещё не нажимал /start у бота
            log.warning("Не удалось задать меню для админа %s: %s (он должен нажать /start у бота)", admin_id, e)

    reminders = asyncio.create_task(reminder_loop(bot, db, biz))
    try:
        await dp.start_polling(bot)
    finally:
        reminders.cancel()
        await db.close()
        await bot.session.close()


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
