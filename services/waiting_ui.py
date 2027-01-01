"""Capture and review a decision to wait on a real opportunity."""

from dataclasses import dataclass

import pandas as pd
import streamlit as st

from services import breakouts, monitoring, opportunity_flow as flow, signal_ledger, signal_quality
from services import workspace_tools_ui as storage

KIND = "wait_decision"
REASONS = ("أنتظر التأكيد", "السعر غير مناسب", "المخاطرة أعلى من خطتي", "أنتظر خبرًا أو إعلانًا", "سبب آخر")


def _bar_start(value, symbol):
    stamp = pd.Timestamp(value)
    return stamp.tz_localize(signal_quality.zone_for(symbol)) if stamp.tz is None else stamp


@dataclass(frozen=True)
class Review:
    message: str
    event: dict | None = None


def review_wait(record, raw, now):
    item = record["setup"]
    symbol, interval = item["symbol"], item["interval"]
    closed = breakouts.completed_bars(raw, symbol, interval, now)
    events, warning = breakouts.follow(item, closed, [])
    if warning:
        return Review(warning)
    saved_at = pd.Timestamp(record["saved_at"])
    next_events = [event for event in events if _bar_start(event["at"], symbol) >= saved_at]
    if next_events:
        latest = next_events[-1]
        return Review(flow.explain_state(item, latest["kind"]), latest)
    if events and events[-1]["kind"] in breakouts.TERMINAL:
        return Review("انتهت الفرصة في شمعة بدأت قبل تسجيل قرار الانتظار.")
    if closed.empty or _bar_start(closed.index[-1], symbol) < saved_at:
        return Review("لا توجد شمعة مكتملة بدأت بعد تسجيل الانتظار.")
    return Review("لم تتغيّر حالة الفرصة في الشموع المكتملة التي بدأت بعد القرار.")


def capture(owner, item, state, *, location):
    if state not in (breakouts.OPEN, breakouts.ENTRY):
        return
    opportunity = signal_ledger.source_id(item)
    with st.expander("قررت أنتظر"):
        if opportunity in storage.items(owner, KIND):
            st.caption("هذا القرار محفوظ في «متابعتي ← المراقبة ← سجل قررت أنتظر».")
            return
        with st.form(f"wait_decision_{location}_{opportunity}", border=False):
            reason = st.selectbox("سبب الانتظار", REASONS)
            if st.form_submit_button("احفظ قرار الانتظار"):
                record = {"id": opportunity, "setup": item, "state": state, "reason": reason,
                          "saved_at": pd.Timestamp.now(tz="UTC").isoformat()}
                storage.save(owner, KIND, record)
                st.rerun()


def _riyadh(value, symbol):
    return _bar_start(value, symbol).tz_convert("Asia/Riyadh").strftime("%d/%m/%Y %H:%M")


def show_journal(owner, title):
    with st.expander("سجل قررت أنتظر"):
        rows = storage.items(owner, KIND)
        if not rows:
            st.caption("احفظ قرار الانتظار من بطاقة فرصة في الماسح أو الشارت.")
            return
        storage.storage_caption(owner)
        ordered = sorted(rows, key=lambda key: pd.Timestamp(rows[key]["saved_at"]), reverse=True)
        chosen = st.selectbox("قرار للمراجعة", ordered, key="wait_journal_selection",
                              format_func=lambda key: f"{title(rows[key]['setup']['symbol'])} · "
                              f"{_riyadh(rows[key]['saved_at'], rows[key]['setup']['symbol'])}")
        record = rows[chosen]
        item = record["setup"]
        symbol = item["symbol"]
        st.write(f"**قرارك** · {record['reason']} · كانت الفرصة {record['state']}")
        st.caption(f"{signal_ledger.source_label(item)} · {item['interval']} · أوقات العرض بتوقيت الرياض")
        st.button("افتح شمعة الفرصة المحفوظة", on_click=st.session_state.__setitem__,
                  args=("open_breakout", {**item, "focus_at": item["anchor"]}))
        if st.button("راجع ما حدث بعد قرار الانتظار"):
            now = pd.Timestamp.now(tz="UTC")
            with st.spinner("جارٍ مراجعة الشموع من مصدر الفرصة…"):
                raw = monitoring.load_prices({**item, "feed": item.get("feed")})
                result = review_wait(record, raw, now)
                st.session_state.wait_review = (owner, chosen, result)
                if result.event and result.event != record.get("outcome"):
                    updated = {**record, "outcome": result.event,
                               "reviewed_at": pd.Timestamp.now(tz="UTC").isoformat()}
                    if not storage.update(owner, KIND, record, updated):
                        st.caption("تغيّر سجل القرار من جلسة أخرى. أعد فتحه لرؤية آخر نتيجة محفوظة.")
        saved = st.session_state.get("wait_review")
        result = saved[2] if saved and saved[:2] == (owner, chosen) else None
        if result is None and record.get("outcome"):
            result = Review(flow.explain_state(item, record["outcome"]["kind"]), record["outcome"])
        if result:
            st.write(result.message)
            if result.event:
                event = result.event
                st.caption(f"{event['kind']} · بداية الشمعة {_riyadh(event['at'], symbol)} · "
                           f"الإغلاق {event['close']:,.4f}")
                st.button("افتح شمعة النتيجة", on_click=st.session_state.__setitem__,
                          args=("open_breakout", {**item, "focus_at": event["at"]}))
        st.caption("تراجع الأداة الشموع المكتملة التي بدأت بعد حفظ الانتظار حتى نهاية متابعة الفرصة.")
