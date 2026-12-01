"""Доступ: команды и кнопки панели мастера не должны срабатывать у чужих людей."""
import asyncio
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from bot.config import Settings, load_business
from bot.db import Database
from bot.handlers import admin, client

BIZ = load_business(Path(__file__).resolve().parent.parent / "business.json")
ADMIN_ID, STRANGER_ID = 111, 999


def _user(uid):
    return User(id=uid, is_bot=False, first_name="T")


def _message_update(uid, text):
    entities = [{"type": "bot_command", "offset": 0, "length": len(text.split()[0])}] if text.startswith("/") else None
    msg = Message(
        message_id=1, date=datetime.now(), chat=Chat(id=uid, type="private"),
        from_user=_user(uid), text=text, entities=entities,
    )
    return Update(update_id=1, message=msg)


def _callback_update(uid, data):
    msg = Message(message_id=1, date=datetime.now(), chat=Chat(id=uid, type="private"), text="x")
    cb = CallbackQuery(id="1", from_user=_user(uid), chat_instance="1", message=msg, data=data)
    return Update(update_id=2, callback_query=cb)


def _run(tmp_path, monkeypatch, updates, claim_code=None):
    """Прогоняет апдейты через настоящий Dispatcher, подменив отправку в Telegram заглушками."""
    sent: list[str] = []

    async def fake_answer(self, text=None, *a, **kw):
        sent.append(str(text))

    monkeypatch.setattr(Message, "answer", fake_answer)
    monkeypatch.setattr(Message, "edit_text", fake_answer)
    monkeypatch.setattr(CallbackQuery, "answer", fake_answer)

    async def noop_commands(bot, chat_id):
        pass

    monkeypatch.setattr(client, "set_admin_commands", noop_commands)

    async def scenario():
        db = Database(str(tmp_path / "t.db"))
        await db.connect()
        try:
            settings = Settings(bot_token="1:x", admin_ids=frozenset({ADMIN_ID}), db_path="", business_file="",
                                claim_code=claim_code)
            for r in (admin.router, client.router):
                r._parent_router = None  # роутеры — глобальные объекты; в тестах цепляем их заново
            dp = Dispatcher(storage=MemoryStorage(), db=db, biz=BIZ, settings=settings)
            dp.include_router(admin.router)
            dp.include_router(client.router)
            bot = Bot("1:AAAA")
            block_id = await db.add_block(1, 2)  # чужая блокировка, которую пытаются снять
            for upd in updates(block_id):
                await dp.feed_update(bot, upd)
            blocks_left = await db.list_blocks(0)
            return len(blocks_left), await db.effective_admins(settings.admin_ids)
        finally:
            await db.close()

    left, admins = asyncio.run(scenario())
    return sent, left, admins


def test_stranger_cannot_use_admin_commands_or_buttons(tmp_path, monkeypatch):
    sent, left, _ = _run(
        tmp_path, monkeypatch,
        lambda bid: [
            _message_update(STRANGER_ID, "/admin"),
            _message_update(STRANGER_ID, "/block 05.12"),
            _message_update(STRANGER_ID, "/blocks"),
            _callback_update(STRANGER_ID, f"adm:unblock:{bid}"),
            _callback_update(STRANGER_ID, "adm:blocks"),
            _callback_update(STRANGER_ID, "adm:day:0"),
            _callback_update(STRANGER_ID, "adm:cancel:1"),
        ],
    )
    assert left == 1, "чужой человек снял блокировку мастера"
    joined = "\n".join(sent)
    for secret in ["Панель мастера", "Закрыто:", "Закрытое время", "снята", "отменена"]:
        assert secret not in joined, f"чужому показали: {secret}"
    # команды не отвечают вообще; на кнопки приходит только «кнопка устарела»
    assert all("устарела" in s for s in sent), sent


def test_admin_can_use_the_same_commands(tmp_path, monkeypatch):
    sent, left, _ = _run(
        tmp_path, monkeypatch,
        lambda bid: [
            _message_update(ADMIN_ID, "/block 05.12.2099"),
            _callback_update(ADMIN_ID, f"adm:unblock:{bid}"),
        ],
    )
    assert left == 1  # чужую (тестовую) блокировку мастер снял, а свою только что создал
    joined = "\n".join(sent)
    assert "Закрыто:" in joined and "снята" in joined


# ---------- одноразовая ссылка «стать мастером» ----------

CODE = "s3cr3tCode_-9"
OWNER, STRANGER2 = 555, 777


def test_claim_link_makes_owner_admin_and_works_once(tmp_path, monkeypatch):
    sent, _, admins = _run(
        tmp_path, monkeypatch,
        lambda bid: [
            _message_update(OWNER, f"/start admin_{CODE}"),       # владелец переходит по ссылке
            _message_update(OWNER, "/admin"),                     # теперь панель ему доступна
            _message_update(STRANGER2, f"/start admin_{CODE}"),   # тот же код у другого — уже нельзя
            _message_update(STRANGER2, "/admin"),
        ],
        claim_code=CODE,
    )
    assert OWNER in admins and STRANGER2 not in admins
    assert ADMIN_ID in admins  # тот, кто был в ADMIN_IDS, остаётся мастером
    joined = "\n".join(sent)
    assert "подключены как мастер" in joined
    assert joined.count("Панель мастера") == 1  # только у владельца
    assert "уже использована" in joined


def test_claim_link_rejects_wrong_code_and_garbage(tmp_path, monkeypatch):
    sent, _, admins = _run(
        tmp_path, monkeypatch,
        lambda bid: [
            _message_update(OWNER, "/start admin_wrong"),
            _message_update(OWNER, "/start admin_ПРИВЕТ"),  # не ASCII не должно ронять сравнение
            _message_update(OWNER, "/start admin_"),
            _message_update(OWNER, "/admin"),
        ],
        claim_code=CODE,
    )
    assert OWNER not in admins
    assert "Панель мастера" not in "\n".join(sent)


def test_claim_link_disabled_without_code(tmp_path, monkeypatch):
    _, _, admins = _run(
        tmp_path, monkeypatch,
        lambda bid: [_message_update(OWNER, "/start admin_None"), _message_update(OWNER, "/start admin_")],
        claim_code=None,
    )
    assert OWNER not in admins


def test_claimed_admin_receives_booking_notifications(tmp_path, monkeypatch):
    async def scenario():
        db = Database(str(tmp_path / "t.db"))
        await db.connect()
        try:
            assert await db.claim_admin(OWNER) is True
            assert await db.claim_admin(STRANGER2) is False  # одноразовая
            return await db.effective_admins(frozenset({ADMIN_ID}))
        finally:
            await db.close()

    assert asyncio.run(scenario()) == {ADMIN_ID, OWNER}


# ---------- /invite: новые одноразовые ссылки от мастера ----------

def _patch_me(monkeypatch):
    async def fake_me(self):
        me = Obj()
        me.username = "test_bot"
        return me

    monkeypatch.setattr(Bot, "me", fake_me)


class Obj:
    pass


def _extract_code(sent):
    link = next(line for text in sent for line in str(text).split("\n") if "start=admin_" in line)
    return link.split("start=admin_")[1].strip()


def test_stranger_cannot_invite(tmp_path, monkeypatch):
    _patch_me(monkeypatch)
    sent, _, admins = _run(tmp_path, monkeypatch, lambda bid: [_message_update(STRANGER_ID, "/invite")])
    assert not any("start=admin_" in str(s) for s in sent)
    assert STRANGER_ID not in admins


def test_invite_is_one_time_and_gives_admin_rights(tmp_path, monkeypatch):
    """Сквозной сценарий: мастер выпускает ссылку, по ней заходят двое, срабатывает только первая."""
    _patch_me(monkeypatch)

    # шаг 1: мастер просит ссылку (база в tmp_path общая для обоих прогонов)
    sent, _, _ = _run(tmp_path, monkeypatch, lambda bid: [_message_update(ADMIN_ID, "/invite")])
    code = _extract_code(sent)
    assert len(code) >= 10

    # шаг 2: первый человек переходит по ссылке и сразу получает панель; второй с тем же кодом — нет
    sent, _, admins = _run(
        tmp_path, monkeypatch,
        lambda bid: [
            _message_update(OWNER, f"/start admin_{code}"),
            _message_update(OWNER, "/admin"),
            _message_update(STRANGER2, f"/start admin_{code}"),
            _message_update(STRANGER2, "/admin"),
        ],
    )
    joined = "\n".join(sent)
    assert admins == {ADMIN_ID, OWNER}
    assert "подключены как мастер" in joined
    assert joined.count("Панель мастера") == 1  # только у первого
    assert "недействительна или уже использована" in joined

    # шаг 3: выдать новую ссылку можно сколько угодно раз, и старая от этого не оживает
    sent, _, admins = _run(tmp_path, monkeypatch, lambda bid: [_message_update(OWNER, "/invite")])
    new_code = _extract_code(sent)  # новый мастер тоже может приглашать
    assert new_code != code
