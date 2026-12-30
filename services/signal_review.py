"""Read-only measurement of published signals and proposed exposure."""

from math import isfinite

import pandas as pd

from services import breakouts, signal_quality
from services.chart_status import market_calendar

OUTSIDE_ENTRY_RANGE = "الافتتاح خارج نطاق الدخول"


def recent_changes(rows, watch_symbols, tracked_ids, after, now):
    """Use the time NAMA observed a change, even if the candle began earlier."""
    latest = {}
    for row in rows:
        key = row["opportunity"]
        if not row.get("setup") or (key not in tracked_ids and row["symbol"] not in watch_symbols):
            continue
        observed = pd.Timestamp(row["observed_at"])
        if not after < observed <= now:
            continue
        bar = pd.Timestamp(row["bar"])
        if bar.tz is None:
            bar = bar.tz_localize(signal_quality.zone_for(row["symbol"]))
        order = observed, bar, row["state"] != breakouts.OPEN
        if key not in latest or order > latest[key][0]:
            latest[key] = order, row
    return [row for _, row in sorted(latest.values(), key=lambda change: change[0][0], reverse=True)]


def published(rows):
    grouped = {}
    for row in rows:
        grouped.setdefault(row["opportunity"], []).append(row)
    for records in grouped.values():
        records.sort(key=lambda row: (pd.Timestamp(row["bar"]), row["state"] != breakouts.OPEN))
    return grouped


def opening_time(stamp, item):
    stamp = pd.Timestamp(stamp)
    zone = signal_quality.zone_for(item["symbol"])
    stamp = stamp.tz_localize(zone) if stamp.tz is None else stamp.tz_convert(zone)
    if item["interval"] == "1d":
        return market_calendar(signal_quality.market_for(item["symbol"])).session_open(pd.Timestamp(stamp.date()))
    return stamp


def consecutive_daily_bars(first, second, item):
    if item["interval"] != "1d":
        return True
    calendar = market_calendar(signal_quality.market_for(item["symbol"]))
    zone = signal_quality.zone_for(item["symbol"])
    stamps = [pd.Timestamp(bar) for bar in (first, second)]
    dates = [pd.Timestamp((bar if bar.tz is None else bar.tz_convert(zone)).date()) for bar in stamps]
    return calendar.next_session(dates[0]) == dates[1]


def positive_price(value):
    return pd.notna(value) and isfinite(value) and value > 0


def evaluate(records, bars, fee, slippage):
    item = records[0]["setup"]
    entry = next((row for row in records if row["state"] == breakouts.ENTRY), None)
    terminal = next((row for row in records if row["state"] in breakouts.TERMINAL), None)
    state = records[-1]["state"]
    result = {"الحالة الموثقة": state, "المحاكاة": "بانتظار التأكيد", "عائد بعد التكاليف %": None}
    if not entry:
        if terminal:
            result["المحاكاة"] = "انتهت قبل تأكيد الدخول"
        return result
    if item["interval"] not in (*signal_quality.INTRADAY, "1d"):
        return {**result, "المحاكاة": "محاكاة الافتتاح غير متاحة لهذا الفاصل"}
    anchor = pd.Timestamp(item["anchor"])
    stamp = pd.Timestamp(entry["bar"])
    if bars.empty or anchor not in bars.index or stamp not in bars.index:
        return {**result, "المحاكاة": "الشموع المرجعية خارج السجل المتاح"}
    existing = [{"at": row["bar"], "kind": row["state"], "close": row["candle"]["Close"]}
                for row in records if row["state"] != breakouts.OPEN]
    _, warning = breakouts.follow(item, bars, existing)
    if warning:
        return {**result, "المحاكاة": "لم تتطابق الشموع مع الدليل المحفوظ"}
    index = bars.index.get_loc(stamp) + 1
    if index >= len(bars):
        return {**result, "المحاكاة": "بانتظار افتتاح تالٍ موثق"}
    try:
        if not consecutive_daily_bars(stamp, bars.index[index], item):
            return {**result, "المحاكاة": "افتتاح الجلسة التالية غير موجود في السجل"}
        entry_open = opening_time(bars.index[index], item)
    except ValueError:
        return {**result, "المحاكاة": "لم يُتحقق من وقت افتتاح الجلسة"}
    if entry_open < pd.Timestamp(entry["observed_at"]):
        return {**result, "المحاكاة": "تأخر تسجيل التأكيد عن الافتتاح التالي"}
    price = bars["Open"].iloc[index]
    lower, upper = item["levels"]["trigger"], item["levels"]["entry_ceiling"]
    if not positive_price(price):
        return {**result, "المحاكاة": "سعر الافتتاح غير متاح"}
    if not lower <= price <= upper:
        return {**result, "المحاكاة": OUTSIDE_ENTRY_RANGE}
    if terminal is None:
        return {**result, "المحاكاة": "دخول افتراضي · المتابعة مفتوحة"}
    end = pd.Timestamp(terminal["bar"])
    if end not in bars.index or end < bars.index[index]:
        return {**result, "المحاكاة": "لم يُتحقق من شمعة الخروج"}
    exit_index = bars.index.get_loc(end) + 1
    if exit_index >= len(bars) or not positive_price(bars["Open"].iloc[exit_index]):
        return {**result, "المحاكاة": "بانتظار سعر افتتاح الخروج"}
    try:
        if not consecutive_daily_bars(end, bars.index[exit_index], item):
            return {**result, "المحاكاة": "افتتاح جلسة الخروج التالية غير موجود في السجل"}
        exit_open = opening_time(bars.index[exit_index], item)
    except ValueError:
        return {**result, "المحاكاة": "لم يُتحقق من وقت افتتاح الخروج"}
    if exit_open < pd.Timestamp(terminal["observed_at"]):
        return {**result, "المحاكاة": "تأخر رصد الخروج عن الافتتاح التالي"}
    exit_price = bars["Open"].iloc[exit_index]
    return {**result, "المحاكاة": terminal["state"],
            "عائد بعد التكاليف %": round((exit_price / price - 1) * 100 - fee - slippage, 3)}


def risk_rows(positions):
    return [{"السوق": "السعودي" if symbol.endswith(".SR") else "الأمريكي",
             "العملة": "SAR" if symbol.endswith(".SR") else "USD",
             "المجموعة": group or "غير مصنّف", "السهم": symbol,
             "قيمة المراكز": round(entry * qty, 2),
             "الخسارة المقدّرة عند الوقف": round((entry - stop) * qty, 2)}
            for symbol, group, qty, entry, stop in positions
            if all(isfinite(value) for value in (qty, entry, stop)) and qty > 0 and 0 < stop < entry]
