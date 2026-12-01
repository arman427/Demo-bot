import asyncio
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.blocks import parse_block
from bot.config import load_business
from bot.db import Database

BIZ = load_business(Path(__file__).resolve().parent.parent / "business.json")
TODAY = date(2026, 12, 1)


def _p(text):
    return parse_block(text, TODAY, BIZ.tz)


def test_whole_day():
    start, end = _p("05.12")
    assert start == datetime(2026, 12, 5, 0, 0, tzinfo=BIZ.tz)
    assert end == datetime(2026, 12, 6, 0, 0, tzinfo=BIZ.tz)


def test_part_of_day():
    for text in ["05.12 14:00-16:00", "05.12 14-16", "5 декабря 14:00 - 16:00"]:
        start, end = _p(text)
        assert (start.day, start.hour, end.hour) == (5, 14, 16), text


def test_relative_date_and_time():
    start, end = _p("завтра 10-12")
    assert (start.day, start.hour, end.hour) == (2, 10, 12)


def test_day_range_inclusive():
    start, end = _p("20.12 по 31.12")
    assert start.day == 20 and end == datetime(2027, 1, 1, tzinfo=BIZ.tz)


def test_dash_date_is_not_time_range():
    # «05-12» — это дата, а не диапазон часов
    start, end = _p("05-12")
    assert (start.month, start.day) == (12, 5) and (end - start) == timedelta(days=1)


def test_end_of_day_24():
    start, end = _p("05.12 18-24")
    assert end == datetime(2026, 12, 6, 0, 0, tzinfo=BIZ.tz)


@pytest.mark.parametrize(
    "bad", ["", "привет", "05.12 16:00-14:00", "05.12 25:00-26:00", "10.12 по 05.12", "05.12 14:75-16:00"]
)
def test_bad_input(bad):
    with pytest.raises(ValueError):
        _p(bad)


def test_block_closes_slots_and_blocks_booking(tmp_path):
    async def scenario():
        db = Database(str(tmp_path / "t.db"))
        await db.connect()
        try:
            await db.add_block(1000, 2000)
            busy = await db.busy_intervals(0, 5000)
            base = dict(user_id=1, username=None, client_name="А", phone="+7", service_id="x",
                        service_name="X", price=1)
            inside = await db.create_booking(**base, start_ts=1500, end_ts=2500)
            after = await db.create_booking(**base, start_ts=2000, end_ts=3000)  # встык — можно
            return busy, inside, after
        finally:
            await db.close()

    busy, inside, after = asyncio.run(scenario())
    assert (1000, 2000) in busy
    assert inside is None and after is not None


def test_unblock(tmp_path):
    async def scenario():
        db = Database(str(tmp_path / "t.db"))
        await db.connect()
        try:
            block_id = await db.add_block(1000, 2000)
            assert await db.delete_block(block_id) is True
            assert await db.delete_block(block_id) is False
            return await db.busy_intervals(0, 5000)
        finally:
            await db.close()

    assert asyncio.run(scenario()) == []
