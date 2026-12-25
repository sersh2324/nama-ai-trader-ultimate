import os

import pandas as pd
import streamlit as st

from services import breakouts, signal_ledger, signal_quality, opportunity_flow as flow, workspace_tools_ui as storage
from services import opportunity_notifications as notifications
from services.monitoring import load_prices
from services.charts import price_chart
from services.market_data import get_history_batch

from services.opportunity_flow import tracking_key


def tracked_opportunities(owner):
    if not owner:
        guest = st.session_state.setdefault("breakout_tracking", {})
        return {tracking_key(item): (item, events) for item, events in guest.values()}
    return {tracking_key(row["setup"]): (row["setup"], row["events"])
            for row in storage.items(owner, "breakout").values()}


def tracking_payload(item, events):
    return {"id": flow.record_id(item), "setup": item, "events": events}


def show_chart_signal(item, events, warning):
    levels = item["levels"]
    state = flow.current_state(item, events)
    reason = flow.explain_state(item, state)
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
        st.write(flow.explain_state(item, state))
        st.caption(f"{interval} · {currency} · Yahoo Finance · بداية الشمعة المرجعية {item['anchor']}")
        st.write(f"**منطقة الدخول بعد الإغلاق فوق المقاومة** "
                 f"{levels['trigger']:,.4f}–{levels['entry_ceiling']:,.4f}")
        st.write(f"**الوقف** {levels['invalidation']:,.4f} · **الهدف** {levels['objective']:,.4f}")
        st.caption("بعد التأكيد، إغلاق شمعة تحت المقاومة يولّد إشارة خروج مستقلة قبل الوقف إن لم يُبلغ الوقف.")
        if state == breakouts.ENTRY and events[-1]["close"] > levels["entry_ceiling"]:
            st.warning("إغلاق التأكيد تجاوز الحد الأعلى لمنطقة الدخول.")
        if not frame.empty:
            st.plotly_chart(price_chart(frame, [], currency, levels=levels), width="stretch",
                            key="breakout_preview")
        st.button("فتح الفرصة في الشارت الرئيسي", on_click=st.session_state.__setitem__,
                  args=("open_breakout", item))
        st.button("اختبر هذه الفرصة", key="backtest_scan_opportunity",
                  on_click=st.session_state.__setitem__, args=("open_opportunity_backtest", item))
        follow_action(item, owner, key_prefix="scan")


def follow_action(item, owner, *, key_prefix, events=None):
    tracking = tracked_opportunities(owner)
    key = tracking_key(item)
    if events is None:
        events = breakouts.initial_events(item)
    active_count = sum(not prior or prior[-1]["kind"] not in breakouts.TERMINAL
                       for _, prior in tracking.values())
    if key not in tracking and st.button("تابع الفرصة في التنبيهات", key=f"follow-{key_prefix}", disabled=active_count >= 25):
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
        st.caption("اختر فرصة واضغط «تابع الفرصة في التنبيهات».")
        if st.button("انتقل إلى الفرص"):
            st.session_state.workspace_tab = "الفرص"
            st.rerun(scope="app")
        return
    storage.storage_caption(owner)
    st.caption("يُحدّث السجل داخل هذا التبويب عند فتحه وكل دقيقة أثناء عرضه.")
    st.button("تحديث إشارات الاختراق الآن")
    now = pd.Timestamp.now(tz="UTC")
    groups, prices, rows, timelines = {}, {}, [], {}
    if active:
        for item, events in tracking.values():
            if not events or events[-1]["kind"] not in breakouts.TERMINAL:
                if item.get("feed"):
                    key = tracking_key(item)
                    prices[key] = breakouts.completed_bars(
                        load_prices(item), item["symbol"], item["interval"], now)
                else:
                    groups.setdefault((item["period"], item["interval"]), set()).add(item["symbol"])
        for (period, interval), symbols in groups.items():
            histories, _ = get_history_batch(sorted(symbols), period, interval)
            for symbol in symbols:
                prices[symbol, period, interval] = breakouts.completed_bars(
                    histories.get(symbol, pd.DataFrame()), symbol, interval, now)
    for key, (item, events) in tracking.items():
        symbol, period, interval = (item[name] for name in ("symbol", "period", "interval"))
        if active and (not events or events[-1]["kind"] not in breakouts.TERMINAL):
            price_key = key if item.get("feed") else (symbol, period, interval)
            previous = events
            frame = prices[price_key]
            quality = signal_quality.assess(symbol, interval, frame, now, feed=item.get("feed"))
            events, warning = (breakouts.follow(item, frame, previous) if quality.usable
                               else (previous, quality.status))
            if events != previous:
                evidence = signal_ledger.observations(item, events, frame, now)
                if owner:
                    if not notifications.update_tracking(owner, tracking_payload(item, previous),
                                                         tracking_payload(item, events), evidence=evidence):
                        warning = "تغيّر السجل في جلسة أخرى."
                        events = previous
                else:
                    st.session_state["breakout_tracking"][key] = (item, events)
                    signal_ledger.save(owner, evidence)
            if warning:
                st.warning(f"{symbol} · {warning}")
        timelines[key] = (item, flow.timeline(item, events))
        for record in events:
            reason = flow.explain_state(item, record["kind"])
            rows.append({"السهم": symbol, "الفاصل": interval, "الإشارة": record["kind"],
                         "بداية شمعة الإشارة": record["at"], "الإغلاق": record["close"],
                         "السبب": reason})
    if rows:
        table = pd.DataFrame(rows).sort_values("بداية شمعة الإشارة", key=lambda value: pd.to_datetime(
            value, utc=True, format="ISO8601"), ascending=False)
        st.dataframe(table, hide_index=True, width="stretch")
    else:
        st.info("الفرص المتابَعة بانتظار أول إشارة.")


    with st.expander("سجل القرار لكل فرصة"):
        chosen = st.selectbox("الفرصة المتابَعة", list(timelines), key="timeline_opportunity",
                              format_func=lambda key: f"{key[0]} · {key[1]} · {breakouts.STRATEGIES[key[3]]} · {key[2]}")
        item, history = timelines[chosen]
        for index, record in enumerate(history):
            kind = record["kind"]
            with st.container(border=True):
                st.write(f"**{kind}** · {flow.explain_state(item, kind)}")
                st.caption(f"بداية شمعة الحدث {record['at']} · إغلاق {record['close']:,.4f}")
                if st.button("افتح شمعة الحدث", key=f"timeline-event-{flow.record_id(item)}-{index}"):
                    st.session_state.open_breakout = {**item, "focus_at": record["at"]}
                    st.rerun(scope="app")


def show_telegram_settings(owner):
    with st.expander("تنبيهات تيليجرام"):
        if owner:
            with st.expander("معرّف ربط حسابي"):
                st.code(owner, language=None)
        if not os.getenv("NAMA_DATABASE_URL") or not notifications.recipient(owner):
            st.caption("تتاح التنبيهات الخارجية للحساب المرتبط بمحادثة خاصة بعد إعداد قاعدة البيانات والبوت.")
            return
        previous = storage.items(owner, "telegram").get("preferences")
        enabled = st.checkbox("أرسل تغيّرات فرصي المتابَعة إلى تيليجرام",
                              value=bool(previous and previous["enabled"]))
        st.caption("تُرسل الأحداث الجديدة فقط، ويظهر في الرسالة رابط شمعة الحدث. يحتاج الإرسال إلى تشغيل عامل المتابعة.")
        if st.button("احفظ تفضيل تيليجرام"):
            if notifications.save_preference(owner, previous, enabled):
                st.success("حُفظ تفضيل التنبيهات.")
            else:
                st.warning("تغيّر التفضيل في جلسة أخرى. أعد فتح الصفحة.")
