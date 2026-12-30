"""Scenario and ledger for manual simulated decisions."""

from math import isfinite

import pandas as pd

START_CASH = 10_000.0
FIRST_BAR = 21


def example(market):
    saudi = market == "السعودي"
    zone = "Asia/Riyadh" if saudi else "America/New_York"
    start = "2026-01-04 10:00" if saudi else "2026-01-05 09:30"
    closes = [100, 100.4, 100.2, 100.5, 100.3] * 4
    closes += [100, 101.5, 101.7, 104, 100.6, 98] if saudi else [100, 101.6, 101.8, 103, 105, 109]
    index = pd.date_range(start, periods=len(closes), freq="5min", tz=zone)
    frame = pd.DataFrame({"Close": closes, "Volume": 1_000.0}, index=index)
    frame["Open"] = frame["Close"].shift(fill_value=100)
    frame["High"] = frame[["Close", "Open"]].max(axis=1).add(.2).clip(lower=101)
    frame["Low"] = frame[["Close", "Open"]].min(axis=1).sub(.2)
    frame.loc[frame.index[:FIRST_BAR], "Low"] = 97
    if saudi:
        frame.loc[:, ["Open", "High", "Low", "Close"]] *= .3
    return frame


def new_account():
    return {"cash": START_CASH, "positions": {}, "fills": []}


def entry_check(price, levels):
    trigger, ceiling = levels["trigger"], levels["entry_ceiling"]
    stop, target = levels["invalidation"], levels["objective"]
    if not isfinite(price) or price <= 0:
        return "سعر غير متاح", None
    if price <= stop:
        return "عند الوقف أو دونه", None
    if price < trigger:
        return "أقل من نطاق الدخول", None
    if price > ceiling:
        return "تجاوز منطقة الدخول", None
    ratio = (target - price) / (price - stop) if stop < price < target else None
    return "داخل نطاق الدخول", ratio


def fill(account, symbol, side, quantity, price, source, at):
    """Book a simulated fill at the displayed price, without an execution API."""
    if side not in ("شراء", "بيع") or not isinstance(quantity, int) or quantity < 1:
        raise ValueError("أدخل عددًا صحيحًا موجبًا من الأسهم.")
    if not isfinite(price) or price <= 0:
        raise ValueError("السعر المعروض غير صالح للمحاكاة.")
    positions = dict(account["positions"])
    held, cost = positions.get(symbol, (0, 0))
    value = round(quantity * price, 2)
    if not isfinite(value) or value <= 0:
        raise ValueError("تعذّر حساب قيمة العملية التدريبية.")
    cash = account["cash"]
    realized = None
    if side == "شراء":
        if value > cash:
            raise ValueError("الرصيد التدريبي لا يكفي لهذه الكمية.")
        positions[symbol] = held + quantity, round(cost + value, 2)
        cash -= value
    else:
        if quantity > held:
            raise ValueError("الكمية أكبر من الأسهم التدريبية التي تملكها.")
        allocated = round(cost * quantity / held, 2)
        realized = round(value - allocated, 2)
        if quantity == held:
            del positions[symbol]
        else:
            positions[symbol] = held - quantity, round(cost - allocated, 2)
        cash += value
    event = {"السهم": symbol, "العملية": side, "الكمية": quantity, "السعر": price,
             "النتيجة المحققة": realized, "مصدر السعر": source, "وقت البيانات": at}
    return {"cash": round(cash, 2), "positions": positions, "fills": [event, *account["fills"][:99]]}
