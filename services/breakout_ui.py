import pandas as pd
import streamlit as st

from services import breakouts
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
    return item["symbol"], item["interval"], item["anchor"]


def show_card(item, frame):
    symbol, interval, levels = item["symbol"], item["interval"], item["levels"]
    tracking = st.session_state.setdefault("breakout_tracking", {})
    key = tracking_key(item)
    events = tracking.get(key, (None, breakouts.initial_events(item)))[1]
    state = events[-1]["kind"] if events else item["state"]
    currency = "SAR" if symbol.endswith(".SR") else "USD"
    with st.container(border=True):
        st.markdown(f"### {symbol} · {state}")
        st.write(REASONS[state])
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
        if key not in tracking and st.button("تابع الفرصة في التنبيهات", disabled=len(tracking) >= 25):
            tracking[key] = (item, events)
            st.rerun()
        if key in tracking:
            st.caption("أضيفت للمتابعة في تبويب التنبيهات.")
        elif len(tracking) >= 25:
            st.caption("بلغ سجل هذه الجلسة الحد الأقصى وهو 25 فرصة.")


@st.fragment(run_every="60s")
def show_event_log(active):
    st.subheader("سجل إشارات الاختراق")
    tracking = st.session_state.get("breakout_tracking", {})
    if not tracking:
        st.caption("أضف فرصة للمتابعة من تبويب اكتشاف الفرص.")
        return
    st.caption("السجل خاص بجلسة المتصفح. يُحدّث داخل هذا التبويب عند فتحه وكل دقيقة أثناء عرضه.")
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
            events, warning = breakouts.follow(item, prices[price_key], events)
            tracking[key] = (item, events)
            if warning:
                st.warning(f"{symbol} · {warning}")
        for record in events:
            rows.append({"السهم": symbol, "الفاصل": interval, "الإشارة": record["kind"],
                         "بداية شمعة الإشارة": record["at"], "الإغلاق": record["close"],
                         "السبب": REASONS[record["kind"]]})
    if rows:
        table = pd.DataFrame(rows).sort_values("بداية شمعة الإشارة", key=lambda value: pd.to_datetime(
            value, utc=True, format="ISO8601"), ascending=False)
        st.dataframe(table, hide_index=True, width="stretch")
    else:
        st.info("الفرص المتابَعة بانتظار أول إشارة.")
