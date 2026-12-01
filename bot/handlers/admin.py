"""Панель мастера: /admin — записи на сегодня, завтра, неделю; отмена записи."""
from __future__ import annotations

import html
from datetime import datetime, timedelta

from aiogram import Bot, F, Router
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import CallbackQuery, Message

from .. import keyboards as kb
from ..blocks import BLOCK_USAGE, parse_block
from ..config import Business, Settings
from ..db import Database
from ..utils import fmt_datetime, rub

router = Router(name="admin")


class IsAdmin(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery, settings: Settings, db: Database) -> bool:
        if event.from_user is None:
            return False
        return event.from_user.id in await db.effective_admins(settings.admin_ids)


router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())


def _day_start(biz: Business, offset_days: int) -> datetime:
    today = datetime.now(biz.tz).date() + timedelta(days=offset_days)
    return datetime.combine(today, datetime.min.time(), tzinfo=biz.tz)


async def _send_list(target: Message, biz: Business, db: Database, first: datetime, last: datetime, title: str) -> None:
    rows = await db.between(int(first.timestamp()), int(last.timestamp()))
    if not rows:
        await target.answer(f"{title}\n\nЗаписей нет.")
        return
    await target.answer(f"{title}: {len(rows)}")
    for r in rows:
        start = datetime.fromtimestamp(r["start_ts"], biz.tz)
        contact = f"@{r['username']}" if r["username"] else f'<a href="tg://user?id={r["user_id"]}">профиль</a>'
        await target.answer(
            f"#{r['id']} · <b>{start:%d.%m %H:%M}</b>\n"
            f"💅 {html.escape(r['service_name'])} · {rub(r['price'])}\n"
            f"👤 {html.escape(r['client_name'])} ({contact})\n"
            f"📞 {r['phone']}",
            reply_markup=kb.admin_cancel_kb(r["id"]),
        )


@router.message(Command("admin"))
async def cmd_admin(message: Message) -> None:
    await message.answer(
        "🔧 <b>Панель мастера</b>\n\n"
        "Закрыть время (перерыв, отпуск): <code>/block 05.12 14:00-16:00</code>\n"
        "Подробнее: /block",
        reply_markup=kb.admin_menu(),
    )


@router.message(Command("invite"))
async def cmd_invite(message: Message, bot: Bot, db: Database) -> None:
    """Выпускает новую одноразовую ссылку: для владельца бизнеса, второго мастера или после смены аккаунта."""
    code = await db.create_invite(message.from_user.id)
    username = (await bot.me()).username
    await message.answer(
        "🔗 <b>Одноразовая ссылка для нового мастера:</b>\n"
        f"https://t.me/{username}?start=admin_{code}\n\n"
        "Тот, кто перейдёт по ней, станет мастером: ему будут приходить заявки, а вам нужна новая ссылка "
        "для следующего человека (/invite). Отправляйте её лично и только тому, кому доверяете."
    )


# ---------- блокировки времени ----------

def _fmt_block(biz: Business, start_ts: int, end_ts: int) -> str:
    start = datetime.fromtimestamp(start_ts, biz.tz)
    end = datetime.fromtimestamp(end_ts, biz.tz)
    midnight = datetime.min.time()
    if start.time() == midnight and end.time() == midnight:
        last_day = (end - timedelta(days=1)).date()
        if last_day == start.date():
            return f"{start:%d.%m.%Y}, весь день"
        return f"{start:%d.%m.%Y} — {last_day:%d.%m.%Y}, целые дни"
    if start.date() == end.date():
        return f"{start:%d.%m.%Y} {start:%H:%M}–{end:%H:%M}"
    return f"{start:%d.%m.%Y %H:%M} — {end:%d.%m.%Y %H:%M}"


@router.message(Command("block"))
async def cmd_block(message: Message, command: CommandObject, biz: Business, db: Database) -> None:
    if not command.args:
        await message.answer(BLOCK_USAGE)
        return
    now = datetime.now(biz.tz)
    try:
        start, end = parse_block(command.args, now.date(), biz.tz)
    except ValueError as e:
        await message.answer(f"{e}\n\n{BLOCK_USAGE}")
        return
    if end <= now:
        await message.answer("Это время уже прошло. Укажите будущее.")
        return

    start_ts, end_ts = int(start.timestamp()), int(end.timestamp())
    block_id = await db.add_block(start_ts, end_ts)
    text = f"🔒 Закрыто: {_fmt_block(biz, start_ts, end_ts)} (#{block_id}). Снять: /blocks"

    # блокировка не отменяет уже сделанные записи, поэтому предупреждаем о них
    clash = await db.bookings_overlapping(start_ts, end_ts)
    if clash:
        lines = [
            f"#{r['id']} {datetime.fromtimestamp(r['start_ts'], biz.tz):%d.%m %H:%M} — "
            f"{html.escape(r['client_name'])}, {r['phone']}"
            for r in clash
        ]
        text += "\n\n⚠️ В это время уже есть записи (они остались в силе):\n" + "\n".join(lines)
    await message.answer(text)


async def _send_blocks(target: Message, biz: Business, db: Database) -> None:
    rows = await db.list_blocks(int(datetime.now(biz.tz).timestamp()))
    if not rows:
        await target.answer("Закрытого времени нет.\n\n" + BLOCK_USAGE)
        return
    await target.answer(f"🔒 Закрытое время: {len(rows)}")
    for r in rows:
        await target.answer(
            f"#{r['id']} · {_fmt_block(biz, r['start_ts'], r['end_ts'])}",
            reply_markup=kb.unblock_kb(r["id"]),
        )


@router.message(Command("blocks"))
async def cmd_blocks(message: Message, biz: Business, db: Database) -> None:
    await _send_blocks(message, biz, db)


@router.callback_query(F.data == "adm:blocks")
async def cb_blocks(call: CallbackQuery, biz: Business, db: Database) -> None:
    await _send_blocks(call.message, biz, db)
    await call.answer()


@router.callback_query(F.data.startswith("adm:unblock:"))
async def cb_unblock(call: CallbackQuery, db: Database) -> None:
    block_id = int(call.data.split(":")[2])
    if await db.delete_block(block_id):
        await call.message.edit_text(f"🔓 Блокировка #{block_id} снята.")
    else:
        await call.answer("Уже снята", show_alert=True)
        return
    await call.answer()


@router.callback_query(F.data.startswith("adm:day:"))
async def cb_day(call: CallbackQuery, biz: Business, db: Database) -> None:
    offset = int(call.data.split(":")[2])
    first = _day_start(biz, offset)
    title = "Сегодня" if offset == 0 else "Завтра"
    await _send_list(call.message, biz, db, first, first + timedelta(days=1), f"📅 {title}")
    await call.answer()


@router.callback_query(F.data == "adm:week")
async def cb_week(call: CallbackQuery, biz: Business, db: Database) -> None:
    first = _day_start(biz, 0)
    await _send_list(call.message, biz, db, first, first + timedelta(days=7), "📅 Ближайшие 7 дней")
    await call.answer()


@router.callback_query(F.data.startswith("adm:cancel:"))
async def cb_cancel(call: CallbackQuery, bot: Bot, biz: Business, db: Database) -> None:
    booking_id = int(call.data.split(":")[2])
    row = await db.get(booking_id)
    if not row or not await db.cancel(booking_id):
        await call.answer("Запись уже отменена", show_alert=True)
        return
    start = datetime.fromtimestamp(row["start_ts"], biz.tz)
    await call.message.edit_text(f"❌ Запись #{booking_id} отменена ({start:%d.%m %H:%M}, {html.escape(row['client_name'])}).")
    await call.answer()
    try:
        await bot.send_message(
            row["user_id"],
            f"😔 К сожалению, ваша запись на {fmt_datetime(start)} ({html.escape(row['service_name'])}) отменена мастером.\n"
            f"Запишитесь на другое время: /start",
        )
    except Exception:
        pass
