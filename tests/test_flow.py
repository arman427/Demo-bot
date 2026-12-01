"""Прогон диалога записи на подставном боте (без сети и без Telegram)."""
import asyncio
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage

from bot.config import load_business
from bot.db import Database
from bot.handlers import client as c

BIZ = load_business(Path(__file__).resolve().parent.parent / "business.json")


class Obj:
    pass


class FakeBot:
    """Хранит «живые» сообщения чата: отправленные и ещё не удалённые."""

    def __init__(self):
        self.n = 100
        self.alive: dict[int, str] = {}

    async def send_message(self, chat_id, text, reply_markup=None):
        self.n += 1
        self.alive[self.n] = text
        msg = Obj()
        msg.message_id = self.n
        return msg

    async def delete_message(self, chat_id, message_id):
        self.alive.pop(message_id, None)

    @property
    def bottom(self) -> str:
        return self.alive[max(self.alive)]


class FakeMsg:
    def __init__(self, text, bot):
        self.text, self.bot = text, bot
        self.chat = Obj()
        self.chat.id = 1
        self.contact = None

    async def answer(self, text, reply_markup=None):
        sent = await self.bot.send_message(1, text, reply_markup)

        async def _delete():
            await self.bot.delete_message(1, sent.message_id)

        sent.delete = _delete
        return sent


def _working_monday() -> date:
    d = date.today() + timedelta(days=14)
    return d - timedelta(days=d.weekday())  # понедельник, 10:00–20:00


def test_full_dialog_keeps_one_prompt_at_bottom(tmp_path):
    async def scenario():
        db = Database(str(tmp_path / "t.db"))
        await db.connect()
        try:
            bot = FakeBot()
            state = FSMContext(MemoryStorage(), StorageKey(1, 1, 1))
            await state.set_state(c.Booking.date)
            await state.update_data(service_id="manicure")
            monday = _working_monday()

            async def say(text, handler, *args):
                await handler(FakeMsg(text, bot), state, bot, *args)
                # главное правило интерфейса: в чате ровно одно активное сообщение бота
                assert len(bot.alive) == 1, (text, bot.alive)
                return (await state.get_state()).split(":")[1]

            assert await say("привет", c.msg_date, BIZ, db) == "date"
            assert "Не похоже на дату" in bot.bottom

            assert await say("01.01.2020", c.msg_date, BIZ, db) == "date"
            assert "уже прошла" in bot.bottom

            sunday = monday + timedelta(days=6)
            assert await say(f"{sunday:%d.%m.%Y}", c.msg_date, BIZ, db) == "date"
            assert "не работаем" in bot.bottom

            assert await say(f"{monday:%d.%m.%Y}", c.msg_date, BIZ, db) == "time"

            # закрываем 15:00–16:00 — это время клиенту предлагаться не должно
            start = datetime.combine(monday, datetime.min.time(), tzinfo=BIZ.tz) + timedelta(hours=15)
            await db.add_block(int(start.timestamp()), int((start + timedelta(hours=1)).timestamp()))

            assert await say("абракадабра", c.msg_time, BIZ, db) == "time"
            assert "Не понял время" in bot.bottom

            assert await say("15:00", c.msg_time, BIZ, db) == "time"
            assert "нельзя" in bot.bottom and "Ближайшее свободное" in bot.bottom

            # «3,5» → 15:30 попадает в блокировку 15:00–16:00, значит остаёмся на шаге времени
            assert await say("3,5", c.msg_time, BIZ, db) == "time"
            assert "нельзя" in bot.bottom
        finally:
            await db.close()

    asyncio.run(scenario())


def test_typed_time_and_rest_of_dialog(tmp_path):
    async def scenario():
        db = Database(str(tmp_path / "t.db"))
        await db.connect()
        try:
            bot = FakeBot()
            state = FSMContext(MemoryStorage(), StorageKey(1, 1, 1))
            await state.set_state(c.Booking.date)
            await state.update_data(service_id="manicure")
            monday = _working_monday()

            async def say(text, handler, *args):
                await handler(FakeMsg(text, bot), state, bot, *args)
                assert len(bot.alive) == 1, (text, bot.alive)
                return (await state.get_state()).split(":")[1]

            assert await say(f"{monday:%d.%m.%Y}", c.msg_date, BIZ, db) == "time"
            assert await say("3,5", c.msg_time, BIZ, db) == "name"
            data = await state.get_data()
            assert datetime.fromtimestamp(data["start_ts"], BIZ.tz).strftime("%H:%M") == "15:30"

            assert await say("A", c.msg_name, BIZ) == "name"  # слишком короткое имя
            assert "от 2 до 50" in bot.bottom
            assert await say("Анна", c.msg_name, BIZ) == "phone"
            assert await say("123", c.msg_phone, BIZ) == "phone"
            assert "российский номер" in bot.bottom
            assert await say("8 900 123 45 67", c.msg_phone, BIZ) == "confirm"
            assert "+7 (900) 123-45-67" in bot.bottom
        finally:
            await db.close()

    asyncio.run(scenario())


def test_time_blocked_by_master_is_refused(tmp_path):
    async def scenario():
        db = Database(str(tmp_path / "t.db"))
        await db.connect()
        try:
            bot = FakeBot()
            state = FSMContext(MemoryStorage(), StorageKey(1, 1, 1))
            await state.set_state(c.Booking.date)
            await state.update_data(service_id="manicure")  # 60 минут
            monday = _working_monday()

            await c.msg_date(FakeMsg(f"{monday:%d.%m.%Y}", bot), state, bot, BIZ, db)

            start = datetime.combine(monday, datetime.min.time(), tzinfo=BIZ.tz) + timedelta(hours=14)
            await db.add_block(int(start.timestamp()), int((start + timedelta(hours=2)).timestamp()))  # 14–16

            for text in ["14:30", "15:00"]:  # запись на 60 мин пересекается с блокировкой
                await c.msg_time(FakeMsg(text, bot), state, bot, BIZ, db)
                assert (await state.get_state()).endswith("time"), text
                assert "нельзя" in bot.bottom

            await c.msg_time(FakeMsg("16:00", bot), state, bot, BIZ, db)  # сразу после блокировки — можно
            assert (await state.get_state()).endswith("name")
        finally:
            await db.close()

    asyncio.run(scenario())
