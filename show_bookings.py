"""Показывает записи из базы в терминале.

    python show_bookings.py          # предстоящие записи
    python show_bookings.py --all    # все, включая прошедшие и отменённые
"""
import argparse
import os
import sqlite3
from datetime import datetime

from dotenv import load_dotenv

from bot.config import load_business

load_dotenv()
parser = argparse.ArgumentParser()
parser.add_argument("--all", action="store_true", help="показать все записи, не только предстоящие")
args = parser.parse_args()

biz = load_business(os.getenv("BUSINESS_FILE", "business.json"))
db_path = os.getenv("DB_PATH", "data/bookings.db")
if not os.path.exists(db_path):
    raise SystemExit(f"Базы нет: {db_path}. Бот ещё не запускался или запущен из другой папки.")

# открываем только на чтение: случайно ничего не испортим
conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
now = int(datetime.now().timestamp())
query = "SELECT * FROM bookings"
if not args.all:
    query += f" WHERE status='active' AND end_ts > {now}"
rows = conn.execute(query + " ORDER BY start_ts").fetchall()

if not rows:
    print("Записей нет.")
for r in rows:
    start = datetime.fromtimestamp(r["start_ts"], biz.tz)
    mark = "" if r["status"] == "active" else f"  [{r['status']}]"
    print(f"#{r['id']:<3} {start:%d.%m.%Y %H:%M}  {r['service_name']:<22} {r['price']:>6} ₽  "
          f"{r['client_name']}, {r['phone']}{mark}")
print(f"\nВсего: {len(rows)}")
