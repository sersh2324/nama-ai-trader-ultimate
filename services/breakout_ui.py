import hashlib
import json

import pandas as pd
import streamlit as st

from services import breakouts, workspace_tools_ui as storage
from services.charts import price_chart
from services.market_data import get_history_batch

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


def key_id(key):
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()


def tracked_opportunities(owner):
    if not owner:
        guest = st.session_state.setdefault("breakout_tracking", {})
        return {tracking_key(item): (item, events) for item, events in guest.values()}
    return {tracking_key(row["setup"]): (row["setup"], row["events"])
            for row in storage.items(owner, "breakout").values()}


def tracking_payload(item, events):
    return {"id": key_id(tracking_key(item)), "setup": item, "events": events}


def show_chart_signal(item, events, warning):
    levels = item["levels"]
    state = events[-1]["kind"] if events else item["state"]
    reason = REASONS[state]
    if item.get("strategy") == breakouts.RETEST and state == breakouts.ENTRY:
        reason = "عاد السعر إلى المقاومة السابقة وأغلق فوقها داخل نطاق الدخول."
    with st.container(border=True):
        st.markdown(f"**{state}** · {reason}")
        st.write(f"الدخول بعد التأكيد {levels['trigger']:,.4f}–{levels['entry_ceiling']:,.4f} · "
                 f"الوقف {levels['invalidation']:,.4f} · الهدف {levels['objective']:,.4f}")
        if state == breakouts.ENTRY and events[-1]["close"] > levels["entry_ceiling"]:
            st.warning("إغلاق التأكيد تجاوز الحد الأعلى لمنطقة الدخول.")
        if warning:
            st.warning(warning)


def show_card(item, frame, owner=None):
    symbol, interval, levels = item["symbol"], item["interval"], item["levels"]
    tracking = tracked_opportunities(owner)
    key = tracking_key(item)
    events = tracking.get(key, (None, breakouts.initial_events(item)))[1]
    state = events[-1]["kind"] if events else item["state"]
    currency = "SAR" if symbol.endswith(".SR") else "USD"
    with st.container(border=True):
        st.markdown(f"### {symbol} · {state}")
        description = REASONS[state]
        if item.get("strategy") == breakouts.RETEST and state == breakouts.ENTRY:
            description = "عاد السعر إلى المقاومة السابقة ثم أغلق فوقها داخل نطاق الدخول."
        st.write(description)
        st.caption(f"{interval} · {currency} · Yahoo Finance · بداية الشمعة المرجعية {item['anchor']}")
        st.write(f"**منطقة الدخول بعد الإغلاق فوق المقاومة** "
                 f"{levels['trigger']:,.4f}–{levels['entry_ceiling']:,.4f}")
        st.write(f"**الوقف** {levels['invalidation']:,.4f} · **الهدف** {levels['objective']:,.4f}")
        st.caption("بعد التأكيد، إغلاق شمعة تحت المقاومة يولّد إشارة خروج مستقلة قبل الوقف إن لم يُبلغ الوقف.")
        if state == breakouts.ENTRY and events[-1]["close"] > levels["entry_ceiling"]:
            st.warning("إغلاق التأكيد تجاوز الحد الأعلى لمنطقة الدخول.")
        st.plotly_chart(price_chart(frame, [], currency, levels=levels), width="stretch",
                        key="breakout_preview")
        st.button("فتح الفرصة في الشارت الرئيسي", on_click=st.session_state.__setitem__,
                  args=("open_breakout", item))
        active_count = sum(not prior or prior[-1]["kind"] not in breakouts.TERMINAL
                           for _, prior in tracking.values())
        if key not in tracking and st.button("تابع الفرصة في التنبيهات", disabled=active_count >= 25):
            if owner:
                storage.save(owner, "breakout", tracking_payload(item, events))
            else:
                st.session_state["breakout_tracking"][key] = (item, events)
            st.rerun()
        if key in tracking:
            st.caption("أضيفت للمتابعة في تبويب التنبيهات.")
        elif active_count >= 25:
            st.caption("بلغت المتابعة الحد الأقصى وهو 25 فرصة نشطة.")


@st.fragment(run_every="60s")
def show_event_log(active, owner=None):
    st.subheader("سجل إشارات الاختراق")
    if owner and not active:
        return
    tracking = tracked_opportunities(owner)
    if not tracking:
        st.caption("أضف فرصة للمتابعة من تبويب اكتشاف الفرص.")
        return
    storage.storage_caption(owner)
    st.caption("يُحدّث السجل داخل هذا التبويب عند فتحه وكل دقيقة أثناء عرضه.")
    st.button("تحديث إشارات الاختراق الآن")
    now = pd.Timestamp.now(tz="UTC")
    groups, prices, rows = {}, {}, []
    if active:
        for item, events in tracking.values():
            if not events or events[-1]["kind"] not in breakouts.TERMINAL:
                groups.setdefault((item["period"], item["interval"]), set()).add(item["symbol"])
        for (period, interval), symbols in groups.items():
            histories, _ = get_history_batch(sorted(symbols), period, interval)
            for symbol in symbols:
                prices[symbol, period, interval] = breakouts.completed_bars(
                    histories.get(symbol, pd.DataFrame()), symbol, interval, now)
    for key, (item, events) in tracking.items():
        symbol, period, interval = (item[name] for name in ("symbol", "period", "interval"))
        if active and (not events or events[-1]["kind"] not in breakouts.TERMINAL):
            price_key = (symbol, period, interval)
            previous = events
            events, warning = breakouts.follow(item, prices[price_key], previous)
            if events != previous:
                if owner:
                    if not storage.update(owner, "breakout", tracking_payload(item, previous),
                                          tracking_payload(item, events)):
                        warning = "تغيّر السجل في جلسة أخرى."
                        events = previous
                else:
                    st.session_state["breakout_tracking"][key] = (item, events)
            if warning:
                st.warning(f"{symbol} · {warning}")
        for record in events:
            reason = REASONS[record["kind"]]
            if item.get("strategy") == breakouts.RETEST and record["kind"] == breakouts.ENTRY:
                reason = "عاد السعر إلى المقاومة السابقة وأغلق فوقها داخل نطاق الدخول."
            rows.append({"السهم": symbol, "الفاصل": interval, "الإشارة": record["kind"],
                         "بداية شمعة الإشارة": record["at"], "الإغلاق": record["close"],
                         "السبب": reason})
    if rows:
        table = pd.DataFrame(rows).sort_values("بداية شمعة الإشارة", key=lambda value: pd.to_datetime(
            value, utc=True, format="ISO8601"), ascending=False)
        st.dataframe(table, hide_index=True, width="stretch")
    else:
        st.info("الفرص المتابَعة بانتظار أول إشارة.")
