"""Настройки: секреты из .env, данные бизнеса (услуги, часы работы) из business.json.

Под нового клиента меняется только business.json и .env — код не трогаем.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    duration: int  # минуты
    price: int  # рубли


@dataclass(frozen=True)
class Business:
    name: str
    about: str
    address: str
    phone: str
    tz: ZoneInfo
    slot_step: int
    horizon_days: int
    min_notice: int
    reminder_hours: int
    # индекс = weekday(): (открытие, закрытие) или None для выходного
    hours: list[tuple[time, time] | None]
    services: dict[str, Service]


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admin_ids: frozenset[int]
    db_path: str
    business_file: str
    claim_code: str | None = None  # секрет одноразовой ссылки «стать мастером»


def _parse_time(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


def load_business(path: str | Path) -> Business:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    hours: list[tuple[time, time] | None] = []
    for key in WEEKDAY_KEYS:
        value = raw["working_hours"].get(key)
        if value is None:
            hours.append(None)
        else:
            open_t, close_t = _parse_time(value[0]), _parse_time(value[1])
            if open_t >= close_t:
                raise ValueError(f"working_hours.{key}: открытие должно быть раньше закрытия")
            hours.append((open_t, close_t))

    services = {
        s["id"]: Service(id=s["id"], name=s["name"], duration=int(s["duration"]), price=int(s["price"]))
        for s in raw["services"]
    }
    if not services:
        raise ValueError("В business.json нет ни одной услуги")
    if len(services) != len(raw["services"]):
        raise ValueError("В business.json повторяется id услуги")
    for sid in services:
        # id попадает в callback_data кнопки (лимит Telegram — 64 байта)
        if not re.fullmatch(r"[a-z0-9_]{1,30}", sid):
            raise ValueError(f"id услуги «{sid}»: только a-z, 0-9 и _, до 30 символов")

    return Business(
        name=raw["name"],
        about=raw.get("about", ""),
        address=raw.get("address", ""),
        phone=raw.get("phone", ""),
        tz=ZoneInfo(raw.get("timezone", "Europe/Moscow")),
        slot_step=int(raw.get("slot_step_minutes", 30)),
        horizon_days=int(raw.get("booking_horizon_days", 14)),
        min_notice=int(raw.get("min_notice_minutes", 60)),
        reminder_hours=int(raw.get("reminder_hours", 2)),
        hours=hours,
        services=services,
    )


def load_settings() -> Settings:
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Не задан BOT_TOKEN в .env")
    admin_ids = frozenset(
        int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x
    )
    return Settings(
        bot_token=token,
        admin_ids=admin_ids,
        db_path=os.getenv("DB_PATH", "data/bookings.db"),
        business_file=os.getenv("BUSINESS_FILE", "business.json"),
        claim_code=os.getenv("ADMIN_CLAIM_CODE", "").strip() or None,
    )
