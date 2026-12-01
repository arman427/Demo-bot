"""Сценарий клиента: меню → запись (услуга → дата → время → имя → телефон → подтверждение).

Правило интерфейса: активный вопрос с кнопками всегда последнее сообщение в чате.
Когда клиент пишет текстом, прошлая подсказка удаляется и отправляется новая внизу
(ошибка и кнопки в одном сообщении), чтобы не приходилось листать вверх.
"""
from __future__ import annotations

import html
import secrets
from contextlib import suppress
from datetime import date, datetime, time, timedelta

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from .. import keyboards as kb
from ..commands import set_admin_commands
from ..config import Business, Service, Settings
from ..db import Database
from ..slots import day_range_ts, day_slots
from ..utils import (
    WEEKDAYS_SHORT,
    clean_name,
    fmt_datetime,
    fmt_day_short,
    normalize_phone,
    parse_date,
    parse_time_candidates,
    rub,
)

router = Router(name="client")

SESSION_EXPIRED = "Сессия устарела, нажмите /start и начните заново."
DATE_HINT = (
    "Напишите, например: <b>25.12</b>, <b>25 декабря</b>, <b>завтра</b>, "
    "<b>в пятницу</b> или <b>через 10 дней</b>."
)


class Booking(StatesGroup):
    date = State()
    time = State()
    name = State()
    phone = State()
    confirm = State()


def _now(biz: Business) -> datetime:
    return datetime.now(biz.tz)


def _greeting(biz: Business) -> str:
    text = f"👋 Добро пожаловать в <b>{html.escape(biz.name)}</b>!"
    if biz.about:
        text += f"\n{html.escape(biz.about)}"
    return text + "\n\nЧто хотите сделать?"


# ---------- «подсказка всегда внизу» ----------

async def _drop_prompt(bot: Bot, chat_id: int, state: FSMContext) -> None:
    old = (await state.get_data()).get("prompt_id")
    if old:
        with suppress(TelegramAPIError):
            await bot.delete_message(chat_id, old)
        await state.update_data(prompt_id=None)


async def _show(bot: Bot, chat_id: int, state: FSMContext, text: str, markup=None) -> None:
    """Удаляет прошлую подсказку и отправляет новую в самый низ чата."""
    await _drop_prompt(bot, chat_id, state)
    sent = await bot.send_message(chat_id, text, reply_markup=markup)
    await state.update_data(prompt_id=sent.message_id)


async def _edit(call: CallbackQuery, state: FSMContext, text: str, markup=None) -> None:
    """Для нажатий на кнопки: правим сообщение на месте (оно и так последнее)."""
    await call.message.edit_text(text, reply_markup=markup)
    await state.update_data(prompt_id=call.message.message_id)


def _with_error(error: str | None, text: str) -> str:
    return f"{error}\n\n{text}" if error else text


# ---------- тексты шагов ----------

def _date_prompt(biz: Business, service: Service, error: str | None = None) -> str:
    last = _now(biz).date() + timedelta(days=biz.horizon_days)
    return _with_error(
        error,
        f"<b>{html.escape(service.name)}</b> · {service.duration} мин · {rub(service.price)}\n\n"
        f"📅 На какую дату хотите записаться?\n{DATE_HINT}\n\n"
        f"Запись открыта до {last:%d.%m.%Y}.",
    )


def _time_prompt(service: Service, day: date, error: str | None = None) -> str:
    return _with_error(
        error,
        f"<b>{html.escape(service.name)}</b>, {fmt_day_short(day)}.{day.year}\n\n"
        "🕒 Выберите время кнопкой или напишите своё, например <b>15:30</b>.\n"
        "Другой день: кнопка ниже или дата сообщением.",
    )


def _name_prompt(start: datetime, error: str | None = None) -> str:
    return _with_error(error, f"🕒 {fmt_datetime(start)}\n\nКак вас зовут? Напишите имя сообщением.")


PHONE_PROMPT = "Оставьте номер телефона: нажмите кнопку ниже или напишите в формате +7 900 000-00-00."


# ---------- меню ----------

@router.message(Command("start"))
async def cmd_start(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    bot: Bot,
    biz: Business,
    db: Database,
    settings: Settings,
) -> None:
    await _drop_prompt(bot, message.chat.id, state)
    await state.clear()

    # одноразовая ссылка владельца: t.me/<бот>?start=admin_<код>
    if command.args and command.args.startswith("admin_"):
        await _claim_admin(message, command.args, bot, db, settings)
        return
    await message.answer(_greeting(biz), reply_markup=kb.main_menu())


async def _claim_admin(message: Message, arg: str, bot: Bot, db: Database, settings: Settings) -> None:
    user_id = message.from_user.id
    if user_id in await db.effective_admins(settings.admin_ids):
        await message.answer("Вы уже мастер. Панель: /admin")
        return
    code = arg.removeprefix("admin_")
    # сравнение за постоянное время; в байтах, потому что в аргументе может быть любой юникод
    is_install_code = bool(settings.claim_code) and secrets.compare_digest(
        code.encode(), settings.claim_code.encode()
    )
    if is_install_code:
        if not await db.claim_admin(user_id):
            await message.answer("Эта ссылка уже использована.")
            return
    elif not await db.use_invite(code, user_id):
        await message.answer("Ссылка недействительна или уже использована.")
        return
    with suppress(TelegramAPIError):
        await set_admin_commands(bot, message.chat.id)
    await message.answer(
        "✅ <b>Вы подключены как мастер.</b>\n\n"
        "Сюда будут приходить заявки клиентов.\n"
        "Панель: /admin\n"
        "Закрыть время (перерыв, отпуск): <code>/block 05.12 14:00-16:00</code>"
    )


@router.callback_query(F.data == "menu:home")
async def cb_home(call: CallbackQuery, state: FSMContext, biz: Business) -> None:
    await state.clear()
    await call.message.edit_text(_greeting(biz), reply_markup=kb.main_menu())
    await call.answer()


@router.callback_query(F.data == "menu:contacts")
async def cb_contacts(call: CallbackQuery, biz: Business) -> None:
    lines = [f"📍 <b>{html.escape(biz.name)}</b>"]
    if biz.address:
        lines.append(f"Адрес: {html.escape(biz.address)}")
    if biz.phone:
        lines.append(f"Телефон: {html.escape(biz.phone)}")
    lines.append("\n<b>Часы работы:</b>")
    names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    for i, h in enumerate(biz.hours):
        lines.append(f"{names[i]}: " + (f"{h[0]:%H:%M}–{h[1]:%H:%M}" if h else "выходной"))
    await call.message.edit_text("\n".join(lines), reply_markup=kb.home_only())
    await call.answer()


# ---------- запись: услуга ----------

@router.callback_query(F.data == "book:start")
async def cb_book_start(call: CallbackQuery, state: FSMContext, biz: Business) -> None:
    await state.clear()
    await call.message.edit_text("Выберите услугу:", reply_markup=kb.services_kb(biz))
    await call.answer()


async def _ask_date_cb(call: CallbackQuery, state: FSMContext, biz: Business) -> None:
    service = biz.services[(await state.get_data())["service_id"]]
    await state.set_state(Booking.date)
    await _edit(call, state, _date_prompt(biz, service), kb.services_back_kb())


@router.callback_query(F.data.startswith("book:svc:"))
async def cb_service(call: CallbackQuery, state: FSMContext, biz: Business) -> None:
    service_id = call.data.split(":", 2)[2]
    if service_id not in biz.services:
        await call.answer("Услуга не найдена", show_alert=True)
        return
    await state.clear()
    await state.update_data(service_id=service_id)
    await _ask_date_cb(call, state, biz)
    await call.answer()


@router.callback_query(F.data == "book:back_days")
async def cb_back_days(call: CallbackQuery, state: FSMContext, biz: Business) -> None:
    if "service_id" not in await state.get_data():
        await call.answer("Сессия устарела, начните заново", show_alert=True)
        return
    await _ask_date_cb(call, state, biz)
    await call.answer()


# ---------- запись: дата (текстом) ----------

def _work_days_text(biz: Business) -> str:
    names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    return ", ".join(n for n, h in zip(names, biz.hours) if h) or "—"


async def _slots_for(biz: Business, db: Database, service: Service, day: date) -> list[datetime]:
    busy = await db.busy_intervals(*day_range_ts(biz, day, day))
    return day_slots(biz, day, service.duration, busy, _now(biz))


async def _apply_date(bot: Bot, chat_id: int, state: FSMContext, biz: Business, db: Database, raw: str) -> None:
    """Разбирает написанную клиентом дату и показывает либо время, либо ошибку (внизу чата)."""
    service = biz.services[(await state.get_data())["service_id"]]
    now = _now(biz)
    today = now.date()
    last = today + timedelta(days=biz.horizon_days)

    async def fail(error: str) -> None:
        await state.set_state(Booking.date)
        await _show(bot, chat_id, state, _date_prompt(biz, service, error), kb.services_back_kb())

    day = parse_date(raw, today)
    if day is None:
        await fail("Не похоже на дату 🤔")
        return
    if day < today:
        await fail(f"Дата {day:%d.%m.%Y} уже прошла 🙈")
        return
    if day > last:
        await fail(f"Запись открыта только до {last:%d.%m.%Y}.")
        return
    if biz.hours[day.weekday()] is None:
        await fail(f"В этот день ({fmt_day_short(day)}) мы не работаем 🙈\nРаботаем: {_work_days_text(biz)}.")
        return

    # одним запросом берём занятость до конца горизонта: нужна и для дня, и для подсказки
    busy = await db.busy_intervals(*day_range_ts(biz, day, last))
    slots = day_slots(biz, day, service.duration, busy, now)
    if not slots:
        nearby: list[str] = []
        probe = day
        while probe < last and len(nearby) < 3:
            probe += timedelta(days=1)
            if day_slots(biz, probe, service.duration, busy, now):
                nearby.append(f"{probe:%d.%m} ({WEEKDAYS_SHORT[probe.weekday()]})")
        error = f"На {day:%d.%m.%Y} свободного времени нет 😔"
        if nearby:
            error += "\nБлижайшие свободные даты: " + ", ".join(nearby) + "."
        await fail(error)
        return

    await state.update_data(day=day.isoformat())
    await state.set_state(Booking.time)
    await _show(bot, chat_id, state, _time_prompt(service, day), kb.times_kb(slots))


@router.message(Booking.date, F.text)
async def msg_date(message: Message, state: FSMContext, bot: Bot, biz: Business, db: Database) -> None:
    if "service_id" not in await state.get_data():
        await message.answer(SESSION_EXPIRED)
        return
    await _apply_date(bot, message.chat.id, state, biz, db, message.text)


@router.message(Booking.date)
async def msg_date_not_text(message: Message, state: FSMContext, bot: Bot, biz: Business) -> None:
    service = biz.services[(await state.get_data())["service_id"]]
    await _show(
        bot, message.chat.id, state,
        _date_prompt(biz, service, "Нужна дата текстом 🙂"), kb.services_back_kb(),
    )


# ---------- запись: время (кнопкой или текстом) ----------

async def _ask_name(bot: Bot, chat_id: int, state: FSMContext, start: datetime) -> None:
    await state.update_data(start_ts=int(start.timestamp()))
    await state.set_state(Booking.name)
    await _show(bot, chat_id, state, _name_prompt(start), kb.home_only())


@router.callback_query(F.data.startswith("book:time:"))
async def cb_time(call: CallbackQuery, state: FSMContext, biz: Business) -> None:
    data = await state.get_data()
    if "service_id" not in data or "day" not in data:
        await call.answer("Сессия устарела, начните заново", show_alert=True)
        return
    hhmm = call.data.split(":", 2)[2]
    start = datetime.combine(
        date.fromisoformat(data["day"]), time(int(hhmm[:2]), int(hhmm[2:])), tzinfo=biz.tz
    )
    await state.update_data(start_ts=int(start.timestamp()))
    await state.set_state(Booking.name)
    await _edit(call, state, _name_prompt(start), kb.home_only())
    await call.answer()


@router.message(Booking.time, F.text)
async def msg_time(message: Message, state: FSMContext, bot: Bot, biz: Business, db: Database) -> None:
    data = await state.get_data()
    if "service_id" not in data or "day" not in data:
        await message.answer(SESSION_EXPIRED)
        return
    chat_id = message.chat.id
    service = biz.services[data["service_id"]]
    day = date.fromisoformat(data["day"])
    slots = await _slots_for(biz, db, service, day)
    by_hm = {(s.hour, s.minute): s for s in slots}
    candidates = parse_time_candidates(message.text)

    # 1) написали подходящее свободное время → идём дальше
    for hm in candidates:
        if hm in by_hm:
            await _ask_name(bot, chat_id, state, by_hm[hm])
            return

    # 2) это не время, но похоже на дату (например «15.12» или «завтра») → меняем день
    if parse_date(message.text, _now(biz).date()) is not None:
        await _apply_date(bot, chat_id, state, biz, db, message.text)
        return

    # 3) ошибка: показываем её вместе с кнопками, внизу чата
    if not slots:  # день успели занять, пока клиент думал
        await state.set_state(Booking.date)
        await _show(
            bot, chat_id, state,
            _date_prompt(biz, service, "На этот день свободное время закончилось 😔"),
            kb.services_back_kb(),
        )
        return

    if candidates:
        def minutes(h: int, m: int) -> int:
            return h * 60 + m

        def gap(c: tuple[int, int]) -> int:
            return min(abs(minutes(*c) - minutes(s.hour, s.minute)) for s in slots)

        best = min(candidates, key=gap)
        near = sorted(sorted(slots, key=lambda s: abs(minutes(s.hour, s.minute) - minutes(*best)))[:3])
        error = (
            f"На {best[0]:02d}:{best[1]:02d} записаться нельзя: время занято или вне графика.\n"
            "Ближайшее свободное: " + ", ".join(f"{s:%H:%M}" for s in near) + "."
        )
    else:
        error = "Не понял время 🤔 Напишите, например, 15:30."
    await _show(bot, chat_id, state, _time_prompt(service, day, error), kb.times_kb(slots))


@router.message(Booking.time)
async def msg_time_not_text(message: Message, state: FSMContext, bot: Bot, biz: Business, db: Database) -> None:
    data = await state.get_data()
    service = biz.services[data["service_id"]]
    day = date.fromisoformat(data["day"])
    slots = await _slots_for(biz, db, service, day)
    await _show(
        bot, message.chat.id, state,
        _time_prompt(service, day, "Нужно время текстом 🙂"), kb.times_kb(slots),
    )


# ---------- имя и телефон ----------

@router.message(Booking.name, F.text)
async def msg_name(message: Message, state: FSMContext, bot: Bot, biz: Business) -> None:
    chat_id = message.chat.id
    data = await state.get_data()
    name = clean_name(message.text)
    if not name:
        start = datetime.fromtimestamp(data["start_ts"], biz.tz)
        await _show(bot, chat_id, state, _name_prompt(start, "Напишите имя от 2 до 50 символов."), kb.home_only())
        return
    await state.update_data(name=name)
    await state.set_state(Booking.phone)
    await _show(bot, chat_id, state, PHONE_PROMPT, kb.phone_kb())


@router.message(Booking.name)
async def msg_name_not_text(message: Message, state: FSMContext, bot: Bot, biz: Business) -> None:
    start = datetime.fromtimestamp((await state.get_data())["start_ts"], biz.tz)
    await _show(bot, message.chat.id, state, _name_prompt(start, "Нужно имя текстом 🙂"), kb.home_only())


@router.message(Booking.phone, F.contact | F.text)
async def msg_phone(message: Message, state: FSMContext, bot: Bot, biz: Business) -> None:
    chat_id = message.chat.id
    raw = message.contact.phone_number if message.contact else message.text
    phone = normalize_phone(raw)
    if not phone:
        await _show(
            bot, chat_id, state,
            "Не похоже на российский номер 🤔\n" + PHONE_PROMPT + "\nПример: +7 900 123-45-67",
            kb.phone_kb(),
        )
        return
    await state.update_data(phone=phone)
    await state.set_state(Booking.confirm)

    data = await state.get_data()
    service = biz.services[data["service_id"]]
    start = datetime.fromtimestamp(data["start_ts"], biz.tz)

    # убираем клавиатуру с кнопкой «Отправить номер»: для этого нужно сообщение, сразу удаляем его
    await _drop_prompt(bot, chat_id, state)
    tmp = await message.answer("⏳", reply_markup=ReplyKeyboardRemove())
    with suppress(TelegramAPIError):
        await tmp.delete()

    await _show(
        bot, chat_id, state,
        "<b>Проверьте запись:</b>\n\n"
        f"💅 {html.escape(service.name)}\n"
        f"🕒 {fmt_datetime(start)}\n"
        f"⏱ {service.duration} мин\n"
        f"💰 {rub(service.price)}\n"
        f"👤 {html.escape(data['name'])}\n"
        f"📞 {phone}",
        kb.confirm_kb(),
    )


@router.message(Booking.phone)
async def msg_phone_other(message: Message, state: FSMContext, bot: Bot) -> None:
    await _show(
        bot, message.chat.id, state,
        "Нужен номер текстом или кнопкой 🙂\n" + PHONE_PROMPT, kb.phone_kb(),
    )


# ---------- подтверждение ----------

@router.callback_query(Booking.confirm, F.data == "book:confirm")
async def cb_confirm(
    call: CallbackQuery,
    state: FSMContext,
    bot: Bot,
    biz: Business,
    db: Database,
    settings: Settings,
) -> None:
    data = await state.get_data()
    service = biz.services[data["service_id"]]
    start = datetime.fromtimestamp(data["start_ts"], biz.tz)
    end_ts = int((start + timedelta(minutes=service.duration)).timestamp())

    if start < _now(biz):
        await call.answer("Это время уже прошло, выберите другое", show_alert=True)
        await _ask_date_cb(call, state, biz)
        return

    booking_id = await db.create_booking(
        user_id=call.from_user.id,
        username=call.from_user.username,
        client_name=data["name"],
        phone=data["phone"],
        service_id=service.id,
        service_name=service.name,
        price=service.price,
        start_ts=data["start_ts"],
        end_ts=end_ts,
    )
    if booking_id is None:
        await call.answer("Это время только что заняли 😔 Выберите другое.", show_alert=True)
        await _ask_date_cb(call, state, biz)
        return

    # записались меньше чем за reminder_hours до визита — напоминание уже не нужно
    if (start - _now(biz)).total_seconds() <= biz.reminder_hours * 3600:
        await db.mark_reminded(booking_id)

    await state.clear()
    await call.message.edit_text(
        f"✅ <b>Вы записаны!</b>\n\n"
        f"💅 {html.escape(service.name)}\n"
        f"🕒 {fmt_datetime(start)}\n"
        f"💰 {rub(service.price)}\n"
        + (f"📍 {html.escape(biz.address)}\n" if biz.address else "")
        + f"\nНапомним за {biz.reminder_hours} ч. Отменить запись можно в разделе «Мои записи».",
        reply_markup=kb.home_only(),
    )
    await call.answer()

    link = f"@{call.from_user.username}" if call.from_user.username else f'<a href="tg://user?id={call.from_user.id}">профиль</a>'
    for admin_id in await db.effective_admins(settings.admin_ids):
        try:
            await bot.send_message(
                admin_id,
                f"🆕 <b>Новая запись #{booking_id}</b>\n\n"
                f"💅 {html.escape(service.name)} · {rub(service.price)}\n"
                f"🕒 {fmt_datetime(start)}\n"
                f"👤 {html.escape(data['name'])} ({link})\n"
                f"📞 {data['phone']}",
                reply_markup=kb.admin_cancel_kb(booking_id),
            )
        except Exception:  # админ мог не запускать бота, не роняем клиента
            pass


# ---------- мои записи ----------

@router.callback_query(F.data == "my:list")
async def cb_my_list(call: CallbackQuery, state: FSMContext, biz: Business, db: Database) -> None:
    await state.clear()
    rows = await db.user_upcoming(call.from_user.id, int(_now(biz).timestamp()))
    if not rows:
        await call.message.edit_text("У вас нет предстоящих записей.", reply_markup=kb.main_menu())
        await call.answer()
        return
    await call.message.edit_text("🗂 <b>Ваши записи:</b>", reply_markup=kb.home_only())
    for r in rows:
        start = datetime.fromtimestamp(r["start_ts"], biz.tz)
        await call.message.answer(
            f"#{r['id']} · {html.escape(r['service_name'])}\n🕒 {fmt_datetime(start)}\n💰 {rub(r['price'])}",
            reply_markup=kb.my_booking_kb(r["id"]),
        )
    await call.answer()


async def _own_active(call: CallbackQuery, db: Database, booking_id: int):
    row = await db.get(booking_id)
    if not row or row["user_id"] != call.from_user.id or row["status"] != "active":
        await call.answer("Запись не найдена или уже отменена", show_alert=True)
        return None
    return row


@router.callback_query(F.data.startswith("my:cancel:"))
async def cb_cancel_ask(call: CallbackQuery, db: Database) -> None:
    booking_id = int(call.data.split(":")[2])
    if not await _own_active(call, db, booking_id):
        return
    await call.message.edit_text("Точно отменить запись?", reply_markup=kb.cancel_confirm_kb(booking_id))
    await call.answer()


@router.callback_query(F.data.startswith("my:cancel_yes:"))
async def cb_cancel_yes(
    call: CallbackQuery, bot: Bot, biz: Business, db: Database, settings: Settings
) -> None:
    booking_id = int(call.data.split(":")[2])
    row = await _own_active(call, db, booking_id)
    if not row:
        return
    await db.cancel(booking_id)
    start = datetime.fromtimestamp(row["start_ts"], biz.tz)
    await call.message.edit_text(f"Запись #{booking_id} отменена.", reply_markup=kb.home_only())
    await call.answer()
    for admin_id in await db.effective_admins(settings.admin_ids):
        try:
            await bot.send_message(
                admin_id,
                f"❌ <b>Клиент отменил запись #{booking_id}</b>\n"
                f"{html.escape(row['service_name'])}, {fmt_datetime(start)}\n"
                f"{html.escape(row['client_name'])}, {row['phone']}",
            )
        except Exception:
            pass


# ---------- запасные обработчики (должны идти последними) ----------

@router.callback_query()
async def cb_stale(call: CallbackQuery) -> None:
    """Кнопка из старого сообщения (бот перезапускался или шаг уже пройден)."""
    await call.answer("Эта кнопка устарела. Нажмите /start", show_alert=True)


@router.message(F.text, ~F.text.startswith("/"))
async def msg_unknown(message: Message, state: FSMContext, bot: Bot, biz: Business) -> None:
    """Текст вне сценария записи: показываем меню вместо молчания."""
    await _drop_prompt(bot, message.chat.id, state)
    await state.clear()
    await message.answer("Не совсем понял 🙂 Выберите действие:\n\n" + _greeting(biz), reply_markup=kb.main_menu())
