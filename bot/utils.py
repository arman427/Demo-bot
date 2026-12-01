"""Форматирование и валидация: рубли, даты по-русски, телефон +7."""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, timedelta

WEEKDAYS_SHORT = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
WEEKDAYS_FULL = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]


def rub(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " ₽"


def fmt_day_short(d: date) -> str:
    return f"{WEEKDAYS_SHORT[d.weekday()]} {d:%d.%m}"


def fmt_datetime(dt: datetime) -> str:
    return f"{dt:%d.%m.%Y}, {WEEKDAYS_FULL[dt.weekday()]}, {dt:%H:%M}"


def normalize_phone(raw: str) -> str | None:
    """Приводит номер к виду +7 (999) 123-45-67. Принимает 8…, +7…, 7… или 10 цифр."""
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits[0] in "78":
        digits = digits[1:]
    if len(digits) != 10 or digits[0] in "01":
        return None
    return f"+7 ({digits[:3]}) {digits[3:6]}-{digits[6:8]}-{digits[8:]}"


def clean_name(raw: str) -> str | None:
    name = " ".join(raw.split())
    if not (2 <= len(name) <= 50):
        return None
    return name


# ---------- разбор даты, написанной клиентом ----------

_MONTH_PREFIX = {
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "мая": 5, "май": 5, "июн": 6,
    "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12,
}
_WEEKDAY_PREFIX = {"пон": 0, "вто": 1, "сре": 2, "чет": 3, "пят": 4, "суб": 5, "вос": 6}
_RELATIVE = {"сегодня": 0, "завтра": 1, "послезавтра": 2}


_NUM_WORDS = {
    "один": 1, "одну": 1, "два": 2, "две": 2, "три": 3, "четыре": 4, "пять": 5,
    "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10,
    "одиннадцать": 11, "двенадцать": 12, "тринадцать": 13, "четырнадцать": 14,
    "пятнадцать": 15, "двадцать": 20, "тридцать": 30,
}
_MAX_AHEAD = {"d": 5000, "w": 700, "m": 160}  # защита от переполнения даты


def _to_int(raw: str) -> int | None:
    return int(raw) if raw.isdigit() else _NUM_WORDS.get(raw)


def _unit_kind(word: str) -> str | None:
    if word in ("день", "дня", "дней", "дни"):
        return "d"
    if word.startswith("недел"):
        return "w"
    if word.startswith("месяц"):
        return "m"
    return None


def _shift(today: date, kind: str, count: int) -> date | None:
    if count > _MAX_AHEAD[kind]:
        return None
    if kind == "d":
        return today + timedelta(days=count)
    if kind == "w":
        return today + timedelta(weeks=count)
    month_index = today.month - 1 + count
    year, month = today.year + month_index // 12, month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, min(today.day, last_day))


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _year_from(raw: str | None) -> int | None:
    if raw is None:
        return None
    year = int(raw)
    return year + 2000 if year < 100 else year


def _resolve(day: int, month: int, year: int | None, today: date) -> date | None:
    """Если год не указан и дата в этом году уже прошла — берём следующий год."""
    if year is not None:
        return _safe_date(year, month, day)
    result = _safe_date(today.year, month, day)
    if result is not None and result < today:
        result = _safe_date(today.year + 1, month, day)
    return result


def parse_date(text: str, today: date) -> date | None:
    """Понимает: 25.12, 25.12.2027, 25/12, 25 декабря, 25 дек 2027, завтра, в пятницу, 25.
    Возвращает None, если это не дата."""
    s = re.sub(r"[,]+", " ", text.lower().strip())
    s = re.sub(r"\s+", " ", s).removeprefix("на ").removeprefix("в ").strip()
    if not s:
        return None

    if s in _RELATIVE:
        return today + timedelta(days=_RELATIVE[s])

    # через N дней/недель/месяцев: «через 5 дней», «через две недели», «через месяц», «10 дней»
    m = re.fullmatch(r"через (?:([а-яё]+|\d{1,4}) )?([а-яё]+)", s)
    if m:
        count_raw, unit = m[1], m[2]
    else:
        m = re.fullmatch(r"(\d{1,4}) ([а-яё]+)", s)
        count_raw, unit = (m[1], m[2]) if m else (None, None)
    if unit is not None:
        kind = _unit_kind(unit)
        count = 1 if count_raw is None else _to_int(count_raw)
        if kind is not None and count is not None:
            return _shift(today, kind, count)

    # «следующая пятница» = просто ближайшая пятница
    s = re.sub(r"^следующ[а-яё]+ ", "", s)

    # день недели: ближайший такой день строго после сегодняшнего
    if re.fullmatch(r"[а-яё]+", s) and s[:3] in _WEEKDAY_PREFIX:
        ahead = (_WEEKDAY_PREFIX[s[:3]] - today.weekday()) % 7 or 7
        return today + timedelta(days=ahead)

    # 25.12 / 25.12.2027 / 25-12-27 / 25/12
    m = re.fullmatch(r"(\d{1,2})[./\-](\d{1,2})(?:[./\-](\d{2}|\d{4}))?", s)
    if m:
        return _resolve(int(m[1]), int(m[2]), _year_from(m[3]), today)

    # 25 декабря / 25 дек 2027
    m = re.fullmatch(r"(\d{1,2}) ([а-яё]+)(?: (\d{4}))?(?: ?г(?:ода|\.)?)?", s)
    if m and m[2][:3] in _MONTH_PREFIX:
        return _resolve(int(m[1]), _MONTH_PREFIX[m[2][:3]], _year_from(m[3]), today)

    # просто число: ближайшее такое число месяца (сегодня тоже подходит)
    m = re.fullmatch(r"(\d{1,2})", s)
    if m:
        day = int(m[1])
        year, month = today.year, today.month
        for _ in range(13):
            found = _safe_date(year, month, day)
            if found is not None and found >= today:
                return found
            month += 1
            if month > 12:
                month, year = 1, year + 1
    return None


# ---------- разбор времени, написанного клиентом ----------

def parse_time_candidates(text: str) -> list[tuple[int, int]]:
    """Время из текста: 15:30, 15.30, 15 30, 1530, 15, «в 15», «3 часа», 3,5 (= 3:30).
    Для часов 1–11 добавляется вариант +12: клиент мог иметь в виду вечер.
    Возвращает список кандидатов (час, минута) в порядке приоритета; пустой — если это не время."""
    s = text.lower().strip()
    s = re.sub(r"\b(в|на|к|около)\b", " ", s)
    s = re.sub(r"\s*(часов|часа|час|ч)\b\.?", "", s)
    s = re.sub(r"\s+", " ", s).strip()

    hour = minute = None
    if m := re.fullmatch(r"(\d{1,2})[:.,\- ](\d{2})", s):
        hour, minute = int(m[1]), int(m[2])
    elif m := re.fullmatch(r"(\d{1,2})[.,](\d)", s):  # десятичные часы: 3,5 = 3:30
        hour, minute = int(m[1]), {"0": 0, "5": 30}.get(m[2])
    elif m := re.fullmatch(r"(\d{1,2})(\d{2})", s):  # 1530, 930
        hour, minute = int(m[1]), int(m[2])
    elif re.fullmatch(r"\d{1,2}", s):
        hour, minute = int(s), 0

    if hour is None or minute is None or hour > 23 or minute > 59:
        return []
    result = [(hour, minute)]
    if 1 <= hour <= 11:
        result.append((hour + 12, minute))
    return result
