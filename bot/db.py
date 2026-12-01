"""SQLite-хранилище записей. Время хранится как UTC-epoch (секунды)."""
from __future__ import annotations

import asyncio
import secrets
import time
from pathlib import Path

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id      INTEGER NOT NULL,
    username     TEXT,
    client_name  TEXT NOT NULL,
    phone        TEXT NOT NULL,
    service_id   TEXT NOT NULL,
    service_name TEXT NOT NULL,
    price        INTEGER NOT NULL,
    start_ts     INTEGER NOT NULL,
    end_ts       INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'active',
    reminded     INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_bookings_time ON bookings (status, start_ts);
CREATE INDEX IF NOT EXISTS idx_bookings_user ON bookings (user_id, status, start_ts);

-- время, закрытое мастером вручную (перерыв, отпуск, занят в другом месте)
CREATE TABLE IF NOT EXISTS blocks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    start_ts   INTEGER NOT NULL,
    end_ts     INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_blocks_time ON blocks (start_ts, end_ts);

-- мастера, ставшие админами по одноразовой ссылке (кроме тех, кто указан в ADMIN_IDS)
CREATE TABLE IF NOT EXISTS admins (
    user_id  INTEGER PRIMARY KEY,
    added_at INTEGER NOT NULL
);
-- одноразовые приглашения, которые мастер выпускает командой /invite
CREATE TABLE IF NOT EXISTS invites (
    code       TEXT PRIMARY KEY,
    created_by INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    used_by    INTEGER
);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: str):
        self._path = path
        self._conn: aiosqlite.Connection | None = None
        # Один процесс бота → простой lock гарантирует, что два клиента
        # не займут один и тот же слот одновременно.
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn:
            await self._conn.close()

    @property
    def conn(self) -> aiosqlite.Connection:
        assert self._conn is not None, "Database.connect() не вызван"
        return self._conn

    async def create_booking(
        self,
        *,
        user_id: int,
        username: str | None,
        client_name: str,
        phone: str,
        service_id: str,
        service_name: str,
        price: int,
        start_ts: int,
        end_ts: int,
    ) -> int | None:
        """Создаёт запись. Возвращает id или None, если слот уже занят."""
        async with self._lock:
            cur = await self.conn.execute(
                "SELECT 1 FROM bookings WHERE status='active' AND start_ts < ? AND end_ts > ? LIMIT 1",
                (end_ts, start_ts),
            )
            if await cur.fetchone():
                return None
            cur = await self.conn.execute(
                "SELECT 1 FROM blocks WHERE start_ts < ? AND end_ts > ? LIMIT 1",
                (end_ts, start_ts),
            )
            if await cur.fetchone():
                return None
            cur = await self.conn.execute(
                """INSERT INTO bookings
                   (user_id, username, client_name, phone, service_id, service_name,
                    price, start_ts, end_ts, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (user_id, username, client_name, phone, service_id, service_name,
                 price, start_ts, end_ts, int(time.time())),
            )
            await self.conn.commit()
            return cur.lastrowid

    async def busy_intervals(self, from_ts: int, to_ts: int) -> list[tuple[int, int]]:
        """Занятые интервалы: активные записи и блокировки мастера."""
        cur = await self.conn.execute(
            """SELECT start_ts, end_ts FROM bookings WHERE status='active' AND start_ts < :to AND end_ts > :from
               UNION ALL
               SELECT start_ts, end_ts FROM blocks WHERE start_ts < :to AND end_ts > :from""",
            {"to": to_ts, "from": from_ts},
        )
        return [(r["start_ts"], r["end_ts"]) for r in await cur.fetchall()]

    # ---------- админы ----------

    async def effective_admins(self, owner_ids: frozenset[int]) -> set[int]:
        """Все, кто сейчас мастер: ADMIN_IDS из .env плюс те, кто стал им по ссылке."""
        cur = await self.conn.execute("SELECT user_id FROM admins")
        return set(owner_ids) | {r["user_id"] for r in await cur.fetchall()}

    async def claim_used(self) -> bool:
        cur = await self.conn.execute("SELECT 1 FROM meta WHERE key='claim_used'")
        return await cur.fetchone() is not None

    async def claim_admin(self, user_id: int) -> bool:
        """Делает пользователя мастером, если одноразовая ссылка ещё не использована."""
        async with self._lock:
            if await self.claim_used():
                return False
            await self.conn.execute(
                "INSERT OR IGNORE INTO admins (user_id, added_at) VALUES (?, ?)", (user_id, int(time.time()))
            )
            await self.conn.execute("INSERT INTO meta (key, value) VALUES ('claim_used', '1')")
            await self.conn.commit()
            return True

    async def create_invite(self, created_by: int) -> str:
        code = secrets.token_urlsafe(9)
        async with self._lock:
            await self.conn.execute(
                "INSERT INTO invites (code, created_by, created_at) VALUES (?,?,?)",
                (code, created_by, int(time.time())),
            )
            await self.conn.commit()
        return code

    async def use_invite(self, code: str, user_id: int) -> bool:
        """Погашает приглашение и делает пользователя мастером. False — код неизвестен или уже использован."""
        async with self._lock:
            cur = await self.conn.execute(
                "UPDATE invites SET used_by=? WHERE code=? AND used_by IS NULL", (user_id, code)
            )
            if cur.rowcount == 0:
                return False
            await self.conn.execute(
                "INSERT OR IGNORE INTO admins (user_id, added_at) VALUES (?, ?)", (user_id, int(time.time()))
            )
            await self.conn.commit()
            return True

    # ---------- блокировки ----------

    async def add_block(self, start_ts: int, end_ts: int) -> int:
        async with self._lock:
            cur = await self.conn.execute(
                "INSERT INTO blocks (start_ts, end_ts, created_at) VALUES (?,?,?)",
                (start_ts, end_ts, int(time.time())),
            )
            await self.conn.commit()
            return cur.lastrowid

    async def list_blocks(self, now_ts: int) -> list[aiosqlite.Row]:
        cur = await self.conn.execute(
            "SELECT * FROM blocks WHERE end_ts > ? ORDER BY start_ts", (now_ts,)
        )
        return list(await cur.fetchall())

    async def delete_block(self, block_id: int) -> bool:
        async with self._lock:
            cur = await self.conn.execute("DELETE FROM blocks WHERE id=?", (block_id,))
            await self.conn.commit()
            return cur.rowcount > 0

    async def bookings_overlapping(self, start_ts: int, end_ts: int) -> list[aiosqlite.Row]:
        cur = await self.conn.execute(
            "SELECT * FROM bookings WHERE status='active' AND start_ts < ? AND end_ts > ? ORDER BY start_ts",
            (end_ts, start_ts),
        )
        return list(await cur.fetchall())

    async def get(self, booking_id: int) -> aiosqlite.Row | None:
        cur = await self.conn.execute("SELECT * FROM bookings WHERE id=?", (booking_id,))
        return await cur.fetchone()

    async def user_upcoming(self, user_id: int, now_ts: int) -> list[aiosqlite.Row]:
        cur = await self.conn.execute(
            "SELECT * FROM bookings WHERE user_id=? AND status='active' AND end_ts > ? ORDER BY start_ts",
            (user_id, now_ts),
        )
        return list(await cur.fetchall())

    async def between(self, from_ts: int, to_ts: int) -> list[aiosqlite.Row]:
        cur = await self.conn.execute(
            "SELECT * FROM bookings WHERE status='active' AND start_ts >= ? AND start_ts < ? ORDER BY start_ts",
            (from_ts, to_ts),
        )
        return list(await cur.fetchall())

    async def cancel(self, booking_id: int) -> bool:
        async with self._lock:
            cur = await self.conn.execute(
                "UPDATE bookings SET status='cancelled' WHERE id=? AND status='active'",
                (booking_id,),
            )
            await self.conn.commit()
            return cur.rowcount > 0

    async def due_reminders(self, now_ts: int, until_ts: int) -> list[aiosqlite.Row]:
        cur = await self.conn.execute(
            """SELECT * FROM bookings
               WHERE status='active' AND reminded=0 AND start_ts > ? AND start_ts <= ?""",
            (now_ts, until_ts),
        )
        return list(await cur.fetchall())

    async def mark_reminded(self, booking_id: int) -> None:
        await self.conn.execute("UPDATE bookings SET reminded=1 WHERE id=?", (booking_id,))
        await self.conn.commit()
