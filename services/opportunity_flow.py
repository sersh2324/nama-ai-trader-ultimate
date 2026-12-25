"""Shared opportunity state, timeline and chart context."""

import hashlib
import json

import pandas as pd

from services import breakouts

REASONS = {
    breakouts.OPEN: "السعر قريب من أعلى قمة في آخر 20 شمعة مكتملة.",
    breakouts.ENTRY: "أغلقت شمعة فوق مقاومة آخر 20 شمعة.",
    breakouts.CANCEL: "أغلق السعر عند مستوى الإلغاء أو دونه قبل تأكيد الاختراق.",
    breakouts.EXIT: "أغلقت شمعة تحت المقاومة التي اخترقها السعر.",
    breakouts.STOP: "أغلقت شمعة عند الوقف أو دونه.",
    breakouts.TARGET: "أغلقت شمعة عند الهدف أو فوقه.",
    breakouts.EXPIRED: "انقضت 20 شمعة تالية للشمعة المرجعية.",
}


def tracking_key(item):
    return item["symbol"], item["interval"], item["anchor"], item.get("strategy", breakouts.KEY)


def record_id(item):
    return hashlib.sha256(json.dumps(tracking_key(item)).encode()).hexdigest()


def current_state(item, events):
    return events[-1]["kind"] if events else item["state"]


def explain_state(item, state):
    if item.get("strategy") == breakouts.RETEST and state == breakouts.ENTRY:
        return "عاد السعر إلى المقاومة السابقة ثم أغلق فوقها داخل نطاق الدخول."
    return REASONS[state]


def timeline(item, events):
    return [breakouts.event(breakouts.OPEN, item["anchor"], item["close"])] + list(events) if (
        item["state"] == breakouts.OPEN
    ) else list(events) or breakouts.initial_events(item)


def chart_window(frame, stamp):
    """Center the saved event on its exact bar, across either provider timezone."""
    if frame.empty:
        return frame
    value = pd.Timestamp(stamp)
    zone = frame.index.tz
    if zone is None and value.tzinfo:
        value = value.tz_localize(None)
    elif zone is not None:
        value = value.tz_localize(zone) if value.tzinfo is None else value.tz_convert(zone)
    index = frame.index.get_indexer([value])[0]
    return frame.iloc[max(0, index - 20):index + 11] if index >= 0 else frame.iloc[:0]
