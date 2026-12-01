"""Разбор аргументов команды /block.

Форматы:
    /block 05.12                 весь день
    /block 05.12 14:00-16:00     часть дня (можно 14-16)
    /block завтра 10-12          даты понимаем так же, как у клиента
    /block 20.12 по 31.12        несколько дней подряд (отпуск), включительно
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, tzinfo

from .utils import parse_date

BLOCK_USAGE = (
    "Как закрыть время:\n"
    "<code>/block 05.12</code> — весь день\n"
    "<code>/block 05.12 14:00-16:00</code> — часть дня\n"
    "<code>/block завтра 10-12</code>\n"
    "<code>/block 20.12 по 31.12</code> — несколько дней (отпуск)\n\n"
    "Список и снятие: /blocks"
)

# пробел перед диапазоном обязателен, иначе «05-12» (дата) приняли бы за время
_TIME_RANGE = re.compile(r"\s(\d{1,2}(?::\d{2})?)\s*[-–—]\s*(\d{1,2}(?::\d{2})?)$")


def _minutes(raw: str) -> int:
    hours, _, mins = raw.partition(":")
    total = int(hours) * 60 + int(mins or 0)
    if int(mins or 0) > 59 or total > 24 * 60:
        raise ValueError("Не понял время. Пример: 14:00-16:00")
    return total


def _midnight(day: date, tz: tzinfo) -> datetime:
    return datetime.combine(day, datetime.min.time(), tzinfo=tz)


def parse_block(text: str, today: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """Возвращает (начало, конец) блокировки или бросает ValueError с понятным текстом."""
    text = " ".join(text.split())
    if not text:
        raise ValueError("Укажите дату.")

    m = _TIME_RANGE.search(text)
    if m:
        day = parse_date(text[: m.start()], today)
        if day is None:
            raise ValueError("Не понял дату.")
        start_min, end_min = _minutes(m[1]), _minutes(m[2])
        if end_min <= start_min:
            raise ValueError("Конец должен быть позже начала.")
        base = _midnight(day, tz)
        return base + timedelta(minutes=start_min), base + timedelta(minutes=end_min)

    first_raw, _, last_raw = text.partition(" по ")
    first = parse_date(first_raw, today)
    last = parse_date(last_raw, today) if last_raw else first
    if first is None or last is None:
        raise ValueError("Не понял дату.")
    if last < first:
        raise ValueError("Последний день раньше первого.")
    if (last - first).days > 365:
        raise ValueError("Слишком длинный период (максимум год).")
    return _midnight(first, tz), _midnight(last + timedelta(days=1), tz)
