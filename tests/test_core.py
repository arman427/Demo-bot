import asyncio
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bot.config import load_business
from bot.db import Database
from bot.slots import day_slots
from bot.utils import normalize_phone, rub

BIZ = load_business(Path(__file__).resolve().parent.parent / "business.json")


def test_phone_formats():
    expected = "+7 (900) 123-45-67"
    for raw in ["89001234567", "+7 900 123-45-67", "79001234567", "9001234567", "8 (900) 123 45 67"]:
        assert normalize_phone(raw) == expected
    for raw in ["12345", "+1 202 555 0100", "abc", "89001234"]:
        assert normalize_phone(raw) is None


def test_rub():
    # неразрывные пробелы: сумма не переносится на другую строку
    assert rub(1500) == "1 500 ₽"
    assert rub(800) == "800 ₽"


def _monday():
    d = date.today() + timedelta(days=30)
    return d - timedelta(days=d.weekday())


def test_slots_basic_and_closing_time():
    day = _monday()  # Пн 10:00–20:00, шаг 30
    now = datetime.now(BIZ.tz)
    slots = day_slots(BIZ, day, 60, [], now)
    assert slots[0].strftime("%H:%M") == "10:00"
    assert slots[-1].strftime("%H:%M") == "19:00"  # 19:00 + 60 мин = закрытие


def test_slots_closed_day():
    sunday = _monday() + timedelta(days=6)
    assert day_slots(BIZ, sunday, 30, [], datetime.now(BIZ.tz)) == []


def test_slots_exclude_busy():
    day = _monday()
    now = datetime.now(BIZ.tz)
    busy_start = datetime.combine(day, datetime.strptime("12:00", "%H:%M").time(), tzinfo=BIZ.tz)
    busy = [(int(busy_start.timestamp()), int((busy_start + timedelta(minutes=60)).timestamp()))]
    times = {s.strftime("%H:%M") for s in day_slots(BIZ, day, 60, busy, now)}
    # занято 12:00–13:00
    assert "11:00" in times  # 11:00–12:00 встык, не пересекается
    assert "11:30" not in times and "12:00" not in times and "12:30" not in times
    assert "13:00" in times


def test_slots_min_notice():
    now = datetime.now(BIZ.tz)
    today_slots = day_slots(BIZ, now.date(), 30, [], now)
    earliest = now + timedelta(minutes=BIZ.min_notice)
    assert all(s >= earliest for s in today_slots)


def test_double_booking_blocked(tmp_path):
    async def scenario():
        db = Database(str(tmp_path / "t.db"))
        await db.connect()
        base = dict(user_id=1, username=None, client_name="А", phone="+7", service_id="x",
                    service_name="X", price=1)
        a = await db.create_booking(**base, start_ts=1000, end_ts=2000)
        b = await db.create_booking(**base, start_ts=1500, end_ts=2500)  # пересечение
        c = await db.create_booking(**base, start_ts=2000, end_ts=3000)  # встык — можно
        await db.cancel(a)
        d = await db.create_booking(**base, start_ts=1000, end_ts=2000)  # после отмены свободно
        await db.close()
        return a, b, c, d

    a, b, c, d = asyncio.run(scenario())
    assert a is not None and b is None and c is not None and d is not None


def test_parse_date():
    from bot.utils import parse_date

    today = date(2026, 12, 1)  # вторник
    cases = {
        "25.12": date(2026, 12, 25),
        "25.12.2027": date(2027, 12, 25),
        "25.12.27": date(2027, 12, 25),
        "25/12": date(2026, 12, 25),
        "25 декабря": date(2026, 12, 25),
        "25 дек 2027": date(2027, 12, 25),
        "5 января": date(2027, 1, 5),  # год не указан, в этом году прошло → следующий
        "1.12": date(2026, 12, 1),  # сегодня
        "сегодня": today,
        "Завтра": date(2026, 12, 2),
        "послезавтра": date(2026, 12, 3),
        "в пятницу": date(2026, 12, 4),
        "вторник": date(2026, 12, 8),  # сегодня вторник → следующий
        "25": date(2026, 12, 25),
        "15": date(2026, 12, 15),
        "31 февраля": None,
        "привет": None,
        "": None,
        "32.12": None,
        "13.13": None,
    }
    for raw, expected in cases.items():
        assert parse_date(raw, today) == expected, raw

    # просто число, которое в этом месяце уже прошло → следующий месяц
    assert parse_date("5", date(2026, 12, 10)) == date(2027, 1, 5)
    # 31 в месяце без 31-го → ближайший месяц, где оно есть
    assert parse_date("31", date(2026, 4, 10)) == date(2026, 5, 31)


def test_parse_relative_dates():
    from bot.utils import parse_date

    today = date(2026, 12, 1)  # вторник
    cases = {
        "через 5 дней": date(2026, 12, 6),
        "через 10 дней": date(2026, 12, 11),
        "Через 1 день": date(2026, 12, 2),
        "через два дня": date(2026, 12, 3),
        "через пять дней": date(2026, 12, 6),
        "через неделю": date(2026, 12, 8),
        "через 2 недели": date(2026, 12, 15),
        "через две недели": date(2026, 12, 15),
        "через месяц": date(2027, 1, 1),
        "через 3 месяца": date(2027, 3, 1),
        "10 дней": date(2026, 12, 11),
        "следующая пятница": date(2026, 12, 4),
        "в следующую субботу": date(2026, 12, 5),
        "через 0 дней": today,
        # мусор не должен превращаться в дату
        "через пятницу": None,
        "через": None,
        "через сто лет": None,
        "через 99999 дней": None,
        "через 999 месяцев": None,
    }
    for raw, expected in cases.items():
        assert parse_date(raw, today) == expected, raw

    # конец месяца: 31 января + 1 месяц = 28 февраля
    assert parse_date("через месяц", date(2027, 1, 31)) == date(2027, 2, 28)


def test_parse_time_candidates():
    from bot.utils import parse_time_candidates as p

    assert p("15:30") == [(15, 30)]
    assert p("15.30") == [(15, 30)]
    assert p("15 30") == [(15, 30)]
    assert p("1530") == [(15, 30)]
    assert p("в 15") == [(15, 0)]
    assert p("15ч") == [(15, 0)]
    assert p("3 часа") == [(3, 0), (15, 0)]
    assert p("3,5") == [(3, 30), (15, 30)]  # десятичные часы
    assert p("10") == [(10, 0), (22, 0)]
    assert p("0:30") == [(0, 30)]
    for bad in ["привет", "25", "24:00", "15:75", "3,7", "завтра", "", "25.12"]:
        assert p(bad) == [], bad
