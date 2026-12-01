from __future__ import annotations

from datetime import datetime

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

from .config import Business
from .utils import rub

HOME_BTN = InlineKeyboardButton(text="🏠 В меню", callback_data="menu:home")


def main_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📅 Записаться", callback_data="book:start")
    kb.button(text="🗂 Мои записи", callback_data="my:list")
    kb.button(text="📍 Контакты", callback_data="menu:contacts")
    kb.adjust(1)
    return kb.as_markup()


def home_only() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[HOME_BTN]])


def services_kb(biz: Business) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in biz.services.values():
        kb.button(text=f"{s.name} — {rub(s.price)}", callback_data=f"book:svc:{s.id}")
    kb.adjust(1)
    kb.row(HOME_BTN)
    return kb.as_markup()


def services_back_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="⬅️ Другая услуга", callback_data="book:start"), HOME_BTN]]
    )


def times_kb(slots: list[datetime]) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for s in slots:
        kb.button(text=f"{s:%H:%M}", callback_data=f"book:time:{s:%H%M}")
    kb.adjust(4)
    kb.row(InlineKeyboardButton(text="⬅️ Другой день", callback_data="book:back_days"), HOME_BTN)
    return kb.as_markup()


def phone_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Отправить мой номер", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
        input_field_placeholder="+7 900 000-00-00",
    )


def confirm_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Подтвердить запись", callback_data="book:confirm")
    kb.button(text="✖️ Отмена", callback_data="menu:home")
    kb.adjust(1)
    return kb.as_markup()


def my_booking_kb(booking_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить", callback_data=f"my:cancel:{booking_id}")]]
    )


def cancel_confirm_kb(booking_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="Да, отменить", callback_data=f"my:cancel_yes:{booking_id}")
    kb.button(text="Нет, оставить", callback_data="my:list")
    kb.adjust(2)
    return kb.as_markup()


def admin_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="Сегодня", callback_data="adm:day:0")
    kb.button(text="Завтра", callback_data="adm:day:1")
    kb.button(text="Ближайшие 7 дней", callback_data="adm:week")
    kb.button(text="🔒 Блокировки", callback_data="adm:blocks")
    kb.adjust(2, 1, 1)
    return kb.as_markup()


def unblock_kb(block_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🔓 Снять", callback_data=f"adm:unblock:{block_id}")]]
    )


def admin_cancel_kb(booking_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="❌ Отменить запись", callback_data=f"adm:cancel:{booking_id}")]]
    )
