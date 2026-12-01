"""Фоновая рассылка напоминаний клиентам за N часов до записи."""
from __future__ import annotations

import asyncio
import html
import logging
import time
from datetime import datetime

from aiogram import Bot

from .config import Business
from .db import Database
from .utils import fmt_datetime

log = logging.getLogger(__name__)


async def reminder_loop(bot: Bot, db: Database, biz: Business, interval: int = 60) -> None:
    while True:
        try:
            now = int(time.time())
            for r in await db.due_reminders(now, now + biz.reminder_hours * 3600):
                start = datetime.fromtimestamp(r["start_ts"], biz.tz)
                try:
                    await bot.send_message(
                        r["user_id"],
                        f"⏰ <b>Напоминаем о записи</b>\n\n"
                        f"💅 {html.escape(r['service_name'])}\n"
                        f"🕒 {fmt_datetime(start)}\n"
                        + (f"📍 {html.escape(biz.address)}" if biz.address else ""),
                    )
                except Exception as e:  # клиент заблокировал бота и т.п.
                    log.warning("Напоминание #%s не доставлено: %s", r["id"], e)
                await db.mark_reminded(r["id"])
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Ошибка в цикле напоминаний")
        await asyncio.sleep(interval)
