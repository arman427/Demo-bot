"""Расчёт свободных слотов. Чистые функции без обращения к Telegram и БД."""
from __future__ import annotations

from datetime import date, datetime, timedelta

from .config import Business


def day_slots(
    biz: Business,
    day: date,
    duration_min: int,
    busy: list[tuple[int, int]],
    now: datetime,
) -> list[datetime]:
    """Свободные начала записи на день `day` для услуги длительностью `duration_min`."""
    hours = biz.hours[day.weekday()]
    if hours is None:
        return []

    open_dt = datetime.combine(day, hours[0], tzinfo=biz.tz)
    close_dt = datetime.combine(day, hours[1], tzinfo=biz.tz)
    earliest = now + timedelta(minutes=biz.min_notice)
    step = timedelta(minutes=biz.slot_step)
    duration = timedelta(minutes=duration_min)

    result: list[datetime] = []
    start = open_dt
    while start + duration <= close_dt:
        if start >= earliest:
            s_ts, e_ts = int(start.timestamp()), int((start + duration).timestamp())
            if not any(b_start < e_ts and b_end > s_ts for b_start, b_end in busy):
                result.append(start)
        start += step
    return result


def day_range_ts(biz: Business, first: date, last: date) -> tuple[int, int]:
    """UTC-epoch границы [first 00:00, last+1 00:00) в часовом поясе бизнеса."""
    start = datetime.combine(first, datetime.min.time(), tzinfo=biz.tz)
    end = datetime.combine(last + timedelta(days=1), datetime.min.time(), tzinfo=biz.tz)
    return int(start.timestamp()), int(end.timestamp())
