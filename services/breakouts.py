"""Closed-bar rules shared by the opportunity card, event log and historical test."""

from math import isfinite

import pandas as pd

from services.chart_analysis import last_chart_bar_closed
from services.chart_status import equity_session_close, market_calendar

LABEL = "اختراق مقاومة 20 شمعة"
KEY = "closed_breakout"
OPEN = "بانتظار التأكيد"
ENTRY = "تأكدت"
CANCEL = "أُلغيت"
EXIT = "إشارة خروج مستقلة"
STOP = "بلغ الوقف"
TARGET = "بلغ الهدف"
EXPIRED = "انتهت المتابعة"
TERMINAL = {CANCEL, EXIT, STOP, TARGET, EXPIRED}
HORIZON = 20
CALENDAR_INTERVALS = ("1d", "1wk", "1mo")
COLORS = (
    ("trigger", "المقاومة / تأكيد الدخول", "#F4D28B"),
    ("entry_ceiling", "الحد الأعلى للدخول", "#D4AE6A"),
    ("invalidation", "الوقف", "#FF8E9D"),
    ("objective", "الهدف", "#64E4B5"),
)


def marker_style(kind):
    if kind == ENTRY:
        return "belowBar", "arrowUp", "#64E4B5"
    if kind == EXIT:
        return "aboveBar", "arrowDown", "#F4D28B"
    if kind == STOP:
        return "aboveBar", "arrowDown", "#FF8E9D"
    if kind == TARGET:
        return "aboveBar", "square", "#64E4B5"
    return "aboveBar", "circle", "#D2DCE6"


def completed_bars(frame, symbol, interval, now):
    """The newest bar is usable only after its scheduled end."""
    if frame.empty:
        return frame
    saudi = symbol.endswith(".SR")
    zone = "Asia/Riyadh" if saudi else "America/New_York"
    current = pd.Timestamp(now)
    starts = frame.index
    if starts.tz is None:
        starts = starts.tz_localize(zone, ambiguous="NaT", nonexistent="NaT")
    before = starts <= current
    frame = frame.loc[before]
    if frame.empty:
        return frame
    last = starts[before][-1].tz_convert(zone)
    if interval in (*CALENDAR_INTERVALS, "1h", "60m", "30m", "15m", "5m", "1m"):
        calendar = market_calendar("XSAU" if saudi else "XNYS")
        session = pd.Timestamp(last.date())
        try:
            if interval == "1wk":
                week_end = pd.Period(session, freq="W-SAT" if saudi else "W-SUN").end_time.normalize()
                session = calendar.date_to_session(week_end, direction="previous")
            elif interval == "1mo":
                month_end = session + pd.offsets.MonthEnd(0)
                session = calendar.date_to_session(month_end, direction="previous")
            if interval in CALENDAR_INTERVALS:
                return frame if current >= equity_session_close(calendar, session) else frame.iloc[:-1]
            session_end = calendar.session_close(session)
        except ValueError:
            return frame.iloc[:-1]
        minutes = 60 if interval == "1h" else int(interval[:-1])
        closed = last < session_end and current >= min(last + pd.Timedelta(minutes=minutes), session_end)
    else:
        closed = last_chart_bar_closed(last, interval, now)
    return frame if closed else frame.iloc[:-1]


def setup_levels(prior):
    if len(prior) < 20:
        return None
    trigger = float(prior["High"].iloc[-20:].max())
    stop = float(prior["Low"].iloc[-5:].min())
    if not all(map(isfinite, (trigger, stop))) or not 0 < stop < trigger:
        return None
    risk = trigger - stop
    return dict(trigger=trigger, entry_ceiling=trigger + risk / 4,
                invalidation=stop, objective=trigger + 2 * risk)


def is_breakout(close, levels):
    return levels is not None and close > levels["trigger"]


def make_setup(frame, symbol, period, interval):
    if len(frame) < 21:
        return None
    close = float(frame["Close"].iloc[-1])
    prior_levels = setup_levels(frame.iloc[:-1])
    if is_breakout(close, prior_levels):
        levels = prior_levels
        state = ENTRY
    else:
        levels = setup_levels(frame)
        if levels is None or not levels["invalidation"] < close <= levels["trigger"]:
            return None
        if levels["trigger"] - close > (levels["entry_ceiling"] - levels["trigger"]):
            return None
        state = OPEN
    anchor = pd.Timestamp(frame.index[-1]).isoformat()
    return dict(symbol=symbol, period=period, interval=interval, anchor=anchor,
                levels=levels, close=close, state=state)


def pending_state(close, levels):
    if close <= levels["invalidation"]:
        return CANCEL
    if is_breakout(close, levels):
        return ENTRY
    return OPEN


def closed_exit(close, levels):
    if close <= levels["invalidation"]:
        return STOP
    if close >= levels["objective"]:
        return TARGET
    if close < levels["trigger"]:
        return EXIT
    return None


def event(kind, timestamp, close):
    return {"kind": kind, "at": pd.Timestamp(timestamp).isoformat(), "close": float(close)}


def initial_events(item):
    return [event(ENTRY, item["anchor"], item["close"])] if item["state"] == ENTRY else []


def follow(item, frame, previous):
    """Keep fixed price levels and refuse to infer missed events when history is incomplete."""
    if previous and previous[-1]["kind"] in TERMINAL:
        return previous, None
    anchor = pd.Timestamp(item["anchor"])
    if (frame.empty or (anchor.tz is None) != (frame.index.tz is None)
            or anchor not in frame.index):
        return previous, "تعذّر التحقق من الشمعة المرجعية. عُرضت آخر حالة مؤكدة."
    events = initial_events(item)
    state = item["state"]
    levels = item["levels"]
    bars = frame.loc[frame.index > anchor, "Close"].head(HORIZON)
    for timestamp, close in bars.items():
        kind = None
        if state == OPEN:
            status = pending_state(close, levels)
            if status != OPEN:
                kind = status
        else:
            kind = closed_exit(close, levels)
        if kind:
            events.append(event(kind, timestamp, close))
            state = kind
            if kind in TERMINAL:
                break
    if state not in TERMINAL and len(bars) == HORIZON:
        events.append(event(EXPIRED, bars.index[-1], bars.iloc[-1]))
    if events[:len(previous)] != previous:
        return previous, "تغيّرت شموع المصدر. عُرضت آخر حالة مؤكدة."
    return events, None


RETEST = "breakout_retest"
RETEST_LABEL = "إعادة اختبار المقاومة بعد الاختراق"
STRATEGIES = {KEY: LABEL, RETEST: RETEST_LABEL}


def retest_levels(frame):
    """Confirm the first successful retest within five bars of a fixed breakout."""
    if len(frame) < 22:
        return None
    current = frame.iloc[-1]
    for distance in range(1, min(5, len(frame) - 21) + 1):
        index = len(frame) - 1 - distance
        levels = setup_levels(frame.iloc[index-20:index])
        if not is_breakout(frame["Close"].iloc[index], levels):
            continue
        resistance = levels["trigger"]
        subsequent = frame.iloc[index+1:-1]
        past_closes = subsequent["Close"]
        if (past_closes.lt(resistance).any() or past_closes.ge(levels["objective"]).any()
                or ((subsequent["Low"] <= resistance) & past_closes.gt(resistance)).any()):
            continue
        if (current["Low"] <= resistance < current["Close"] <= levels["entry_ceiling"]
                and current["Low"] > levels["invalidation"]):
            return levels
    return None


def make_retest(frame, symbol, period, interval):
    levels = retest_levels(frame)
    if levels is None:
        return None
    return dict(symbol=symbol, period=period, interval=interval, strategy=RETEST,
                anchor=pd.Timestamp(frame.index[-1]).isoformat(),
                levels=levels, close=float(frame["Close"].iloc[-1]), state=ENTRY)
