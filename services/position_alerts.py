"""Private tracking of manually recorded long stock positions."""

import json
import math
import re
from uuid import uuid4

import pandas as pd

from services.monitoring import storage


def make_position(symbol, market, quantity, entry, stop, target, partial, opened_at):
    symbol = symbol.strip().upper()
    if market == "السعودي" and re.fullmatch(r"[0-9]{4,5}", symbol):
        symbol += ".SR"
    valid_symbol = (re.fullmatch(r"[0-9]{4,5}\.SR", symbol) if market == "السعودي"
                    else re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", symbol))
    if not valid_symbol or (market == "الأمريكي" and symbol.endswith(".SR")):
        raise ValueError("أدخل رمزًا صالحًا في السوق المختار.")
    if not all(map(math.isfinite, (quantity, entry, stop, target, partial))):
        raise ValueError("تحقق من قيم السعر والكمية.")
    if not (0 < stop < entry < target and 0 < partial <= quantity):
        raise ValueError("يلزم وقف أقل من الدخول وهدف أعلى منه، وكمية هدف ضمن الكمية المسجّلة.")
    return dict(id=uuid4().hex, symbol=symbol, market=market, quantity=quantity,
                remaining=quantity, entry=entry, stop=stop, target=target,
                partial=partial, opened_at=pd.Timestamp(opened_at).isoformat())


def save(owner, item):
    snapshot = {key: value for key, value in item.items() if key != "remaining"}
    with storage() as (db, m):
        db.execute(f"INSERT INTO manual_positions (owner, id, snapshot, remaining) VALUES ({m}, {m}, {m}, {m})",
                   (owner, item["id"], json.dumps(snapshot), item["remaining"]))


def positions(owner):
    with storage() as (db, m):
        rows = db.execute(f"SELECT snapshot, remaining FROM manual_positions WHERE owner = {m} "
                          "AND remaining > 0", (owner,)).fetchall()
    return [dict(json.loads(snapshot), remaining=remaining) for snapshot, remaining in rows]


def record_reduction(owner, item, amount):
    remaining = next_remaining(item, amount)
    with storage() as (db, m):
        cursor = db.execute(f"UPDATE manual_positions SET remaining = {m} WHERE owner = {m} "
                            f"AND id = {m} AND remaining = {m}",
                            (remaining, owner, item["id"], item["remaining"]))
        return cursor.rowcount == 1


def next_remaining(item, amount):
    if not math.isfinite(amount) or not 0 < amount <= item["remaining"]:
        raise ValueError("أدخل كمية موجبة ضمن الكمية المتبقية.")
    return max(0.0, round(item["remaining"] - amount, 8))


def exit_signal(item, frame, now):
    """Evaluate 5-minute closes after the position was recorded, with stop priority."""
    if frame.empty or item["remaining"] <= 0:
        return None
    zone = "Asia/Riyadh" if item["market"] == "السعودي" else "America/New_York"
    starts = pd.DatetimeIndex(frame.index)
    if starts.tz is None:
        starts = starts.tz_localize(zone, ambiguous="NaT", nonexistent="NaT")
    close_times = starts + pd.Timedelta(minutes=5)
    usable = (starts >= pd.Timestamp(item["opened_at"])) & (close_times <= pd.Timestamp(now))
    closes = pd.Series(frame["Close"].to_numpy(), index=close_times)[usable].sort_index()
    stop_hits = closes[closes <= item["stop"]]
    target_hits = closes[closes >= item["target"]]
    if not stop_hits.empty:
        return "إغلاق عند الوقف أو دونه", item["remaining"], stop_hits.index[0], stop_hits.iloc[0]
    outstanding = round(item["partial"] - (item["quantity"] - item["remaining"]), 8)
    if not target_hits.empty and outstanding > 0:
        return "إغلاق عند الهدف أو فوقه", min(outstanding, item["remaining"]), target_hits.index[0], target_hits.iloc[0]
    return None
