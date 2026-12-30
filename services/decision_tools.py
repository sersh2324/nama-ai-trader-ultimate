"""Calculations for the decision, replay, and scanner views."""

from collections import Counter

import numpy as np
import pandas as pd

from services import breakouts
from services.chart_status import equity_session_close, market_calendar

TIMEFRAMES = {"1d": ("يومي", "6mo"), "1h": ("ساعة", "60d"), "5m": ("٥ دقائق", "5d")}
CHECKS = ("إغلاق يؤكد الاختراق", "السعر ضمن منطقة الدخول", "الخسارة عند الوقف ضمن الحد")
JOURNAL_ERRORS = ("دخول قبل التأكيد", "دخول خارج النطاق", "تجاوز حد المخاطرة", "خروج قبل الشرط", "خروج بعد شرط الخروج")


def decision_row(frame, symbol, interval, now):
    confirmed = breakouts.completed_bars(frame, symbol, interval, now)
    if len(confirmed) < 21:
        return None
    close = float(confirmed["Close"].iloc[-1])
    average = confirmed["Close"].ewm(span=20, adjust=False).mean()
    trend = ("صاعد" if close > average.iloc[-1] > average.iloc[-2] else
             "هابط" if close < average.iloc[-1] < average.iloc[-2] else "محايد")
    levels = breakouts.setup_levels(confirmed.iloc[:-1])
    return dict(trend=trend, close=close, at=confirmed.index[-1], levels=levels)


def decision_checks(setup, state, price, quantity, risk_limit):
    if not setup or not np.isfinite(price):
        return (None,) * len(CHECKS)
    within = setup["trigger"] < price <= setup["entry_ceiling"]
    risk = None if quantity <= 0 or risk_limit <= 0 else (
        price > setup["invalidation"] and (price - setup["invalidation"]) * quantity <= risk_limit
    )
    return state == breakouts.ENTRY, within, risk


def volume_ratio(frame):
    if len(frame) < 21:
        return None
    volume = frame["Volume"].tail(21)
    if volume.isna().any() or (volume < 0).any():
        return None
    baseline = volume.iloc[:-1].mean()
    return float(volume.iloc[-1] / baseline) if baseline > 0 else None


def volume_profile(frame, bins):
    bars = frame[["High", "Low", "Close", "Volume"]].dropna()
    bars = bars.loc[bars["Volume"] > 0]
    if bars.empty:
        return pd.DataFrame()
    prices = bars[["High", "Low", "Close"]].mean(axis=1)
    low, high = float(bars["Low"].min()), float(bars["High"].max())
    if low == high:
        return pd.DataFrame({"السعر": [low], "الحجم": [bars["Volume"].sum()]})
    boundaries = np.linspace(low, high, bins + 1)
    volumes, _ = np.histogram(prices, bins=boundaries, weights=bars["Volume"])
    return pd.DataFrame({"السعر": (boundaries[1:] + boundaries[:-1]) / 2, "الحجم": volumes})


def market_name(symbol):
    return "السعودي" if symbol.endswith(".SR") else "الأمريكي"


def latest_session_close_move(frame, symbol, now):
    completed = breakouts.completed_bars(frame, symbol, "1d", now)
    if len(completed) < 2:
        return None
    market = "XSAU" if symbol.endswith(".SR") else "XNYS"
    calendar = market_calendar(market)
    try:
        expected = calendar.minute_to_past_session(pd.Timestamp(now).floor("min"))
        if equity_session_close(calendar, expected) > pd.Timestamp(now):
            expected = calendar.previous_session(expected)
    except ValueError:
        return None
    date = completed.index[-1].date()
    previous_date = completed.index[-2].date()
    if date != expected.date() or previous_date != calendar.previous_session(expected).date():
        return None
    close, previous = completed["Close"].iloc[-1], completed["Close"].iloc[-2]
    return float((close / previous - 1) * 100) if previous > 0 else None


def journal_summary(records):
    reviews = [row["review"] for row in records if row.get("review")]
    executed = [item for item in reviews if item["outcome"] != "لم أنفذها"]
    return {
        "reviews": len(reviews), "executed": len(executed),
        "outcomes": Counter(item["outcome"] for item in executed),
        "discipline": Counter(item["discipline"] for item in executed),
        "mistakes": Counter(mistake for item in executed for mistake in item.get("mistakes", [])),
    }
