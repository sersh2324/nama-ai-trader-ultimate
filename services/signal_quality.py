"""Assess whether the most recent completed regular-session bar can drive signals."""

from dataclasses import dataclass
from functools import lru_cache

import pandas as pd

from services.chart_status import equity_session_close, market_calendar

INTRADAY = {"1m": 1, "2m": 2, "5m": 5, "15m": 15, "30m": 30, "60m": 60, "1h": 60}


@dataclass(frozen=True)
class Quality:
    status: str
    usable: bool
    market_open: bool = False


@lru_cache(maxsize=128)
def _session(market, day):
    calendar = market_calendar(market)
    session = calendar.date_to_session(day, direction="previous")
    previous = calendar.previous_session(session)
    return (session, calendar.session_open(session), calendar.session_close(session),
            previous, calendar.session_open(previous), calendar.session_close(previous))


def market_for(symbol):
    return "XSAU" if symbol.endswith(".SR") else "XNYS"


def zone_for(symbol):
    return "Asia/Riyadh" if symbol.endswith(".SR") else "America/New_York"


def assess(symbol, interval, completed, now, *, feed=None, stale=False, live_trade=False):
    if completed.empty or stale:
        return Quality("البيانات غير متاحة أو تعذّر تحديثها", False)
    market, zone = market_for(symbol), zone_for(symbol)
    now = pd.Timestamp(now).tz_convert("UTC")
    local_now = now.tz_convert(zone)
    day = pd.Timestamp(local_now.date())
    last = pd.Timestamp(completed.index[-1])
    last = last.tz_localize(zone) if last.tz is None else last.tz_convert(zone)
    if last > local_now:
        return Quality("وقت شمعة غير صالح", False)
    try:
        session, opened, closed, previous, previous_open, previous_close = _session(market, day)
    except ValueError:
        return Quality("تعذّر تحديد جلسة السوق", False)
    is_open = opened <= now < closed
    grace = pd.Timedelta(minutes=5 if feed in ("sip", "iex") else 20)
    if interval in INTRADAY:
        step = pd.Timedelta(minutes=INTRADAY[interval])
        cutoff = now - grace
        if cutoff < opened + step:
            opened, closed = previous_open, previous_close
        end = min(cutoff, closed)
        # Count from the regular open and accept bars aligned to an earlier provider grid.
        # For short final bars and an early close, use the final scheduled start.
        offset = max(0, (end - opened - pd.Timedelta(nanoseconds=1)) // step)
        expected = opened + step * offset if end == closed else opened + step * max(0, (end - opened) // step - 1)
        drift = min(step / 2, pd.Timedelta(minutes=30)) if step >= pd.Timedelta(hours=1) else pd.Timedelta(0)
        overdue = last < expected - drift
    elif interval == "1d":
        required = previous if now < equity_session_close(market_calendar(market), session) + grace else session
        overdue = last.date() < required.date()
    elif interval in ("1wk", "1mo"):
        frequency = ("W-SAT" if market == "XSAU" else "W-SUN") if interval == "1wk" else "M"
        expected = pd.Period(day, freq=frequency) - 1
        overdue = pd.Period(last.date(), freq=frequency) < expected
    else:
        return Quality("فاصل غير مدعوم للتحقق", False, is_open)
    if overdue:
        return Quality("الشموع متقادمة · عُلّقت الإشارات", False, is_open)
    if not is_open:
        return Quality("السوق مغلق · آخر شموع مكتملة متاحة", True)
    if live_trade and feed:
        return Quality("بث نشط · صفقة حديثة", True, True)
    return Quality("شموع من المزوّد · قد تصل بتأخير", True, True)
