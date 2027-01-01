import os

import pandas as pd
import streamlit as st

from services import breakouts, signal_ledger, signal_quality, opportunity_flow as flow, workspace_tools_ui as storage
from services import opportunity_notifications as notifications
from services import alpaca_data, training, waiting_ui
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


def show_decision(item, state, *, location, close=None, candle=None, observed=None, warning=None, quote=None):
    """Render the same saved levels and next condition wherever a signal appears."""
    levels = item["levels"]
    currency = "ريال" if item["symbol"].endswith(".SR") else "دولار"
    trigger, ceiling = levels["trigger"], levels["entry_ceiling"]
    stop, target = levels["invalidation"], levels["objective"]
    stamp = pd.Timestamp(candle or item["anchor"])
    if stamp.tz is None:
        stamp = stamp.tz_localize(signal_quality.zone_for(item["symbol"]))
    local = stamp.tz_convert("Asia/Riyadh")
    rule = breakouts.STRATEGIES.get(item.get("strategy", breakouts.KEY), "قاعدة سابقة")
    with st.container(border=True, key=f"nama_{location}_decision"):
        st.markdown(f"**{state}** · {rule}")
        st.write(flow.explain_state(item, state))
        if state == breakouts.OPEN:
            st.write(f"**شرط التأكيد** · إغلاق شمعة فوق {trigger:,.4f} {currency}.")
        if state not in breakouts.TERMINAL:
            st.write(f"**منطقة الدخول بعد التأكيد** · {trigger:,.4f}–{ceiling:,.4f} {currency}")
        st.write(f"**الوقف** {stop:,.4f} · **الهدف** {target:,.4f} {currency}")
        if state not in breakouts.TERMINAL and 0 < stop < trigger <= ceiling < target:
            worst = (target - ceiling) / (ceiling - stop)
            best = (target - trigger) / (trigger - stop)
            st.caption(f"العائد إلى المخاطرة {worst:.2f}–{best:.2f} قبل التكاليف.")
        if state == breakouts.ENTRY:
            st.caption("بعد التأكيد، إغلاق شمعة تحت المقاومة يعطي إشارة خروج إذا لم يُرصد الوقف أو الهدف.")
        if state == breakouts.ENTRY and close is not None and close > ceiling:
            st.warning("إغلاق التأكيد تجاوز الحد الأعلى لمنطقة الدخول.")
        if quote and state not in breakouts.TERMINAL:
            price, source, checked_at = quote
            assessment, ratio = training.entry_check(price, levels)
            st.write(f"**فحص نطاق الدخول** · {price:,.4f} {currency} · {assessment}")
            if ratio is not None:
                st.caption(f"العائد إلى المخاطرة من هذا السعر {ratio:.2f} قبل التكاليف.")
            st.caption(f"{source} · {checked_at} بتوقيت الرياض. الفحص يعتمد على السعر المعروض.")
        st.caption(f"{signal_ledger.source_label(item)} · {item['interval']} · "
                   f"بداية شمعة الدليل {local:%d/%m/%Y %H:%M} بتوقيت الرياض")
        if observed is not None:
            local_observed = pd.Timestamp(observed).tz_convert("Asia/Riyadh")
            st.caption(f"رُصدت الحالة {local_observed:%d/%m/%Y %H:%M} بتوقيت الرياض.")
        if warning:
            st.warning(warning)


def show_chart_signal(item, events, warning, *, location="chart", quote=None):
    latest = events[-1] if events else None
    show_decision(item, flow.current_state(item, events), location=location,
                  close=latest["close"] if latest else item["close"], candle=latest["at"] if latest else None,
                  warning=warning, quote=quote)


@st.cache_data(ttl=10, show_spinner=False)
def _quote(symbol, feed):
    return alpaca_data.get_latest_quote(symbol, feed)


def show_spread(item, feed, session_open):
    symbol = item["symbol"]
    with st.expander("العرض والطلب"):
        if feed not in alpaca_data.LIVE_QUOTE_FEEDS:
            st.caption("تظهر أسعار العرض والطلب عند توفر تغذية Alpaca لحظية لهذا السهم.")
            return
        if not session_open:
            st.caption("يتاح فحص العرض والطلب أثناء الجلسة الرئيسية.")
            return
        key = (symbol, feed)
        if st.button("حدّث العرض والطلب"):
            st.session_state.entry_book = (key, _quote(symbol, feed))
        saved = st.session_state.get("entry_book")
        if not saved or saved[0] != key:
            return
        quote = saved[1]
        if quote is None:
            st.info("تعذّر جلب عرض وطلب صالحين من التغذية المختارة.")
            return
        now = pd.Timestamp.now(tz="UTC")
        if not quote.is_current(now):
            st.info("مرّت أكثر من دقيقة على اللقطة أو أن وقتها غير صالح. حدّث العرض والطلب.")
            return
        spread = quote.ask - quote.bid
        mid = (quote.ask + quote.bid) / 2
        coverage = "بورصة IEX فقط" if feed == "iex" else "تغذية SIP"
        status, ratio = training.entry_check(quote.ask, item["levels"])
        st.write(f"أفضل طلب شراء **{quote.bid:,.4f}** · أفضل عرض بيع **{quote.ask:,.4f}** دولار")
        st.write(f"**الفرق {spread:,.4f} دولار ({spread / mid:.2%})** · سعر الشراء المعروض {status}.")
        if ratio is not None:
            st.caption(f"العائد إلى المخاطرة من أفضل عرض بيع {ratio:.2f} قبل التكاليف.")
        st.caption(f"Alpaca · {coverage} · {quote.at.tz_convert('Asia/Riyadh'):%d/%m/%Y %H:%M:%S} بتوقيت الرياض.")


def show_card(item, frame, owner=None):
    symbol, levels = item["symbol"], item["levels"]
    tracking = tracked_opportunities(owner)
    key = tracking_key(item)
    events = tracking.get(key, (None, breakouts.initial_events(item)))[1]
    currency = "SAR" if symbol.endswith(".SR") else "USD"
    with st.container(border=True):
        st.markdown(f"### {symbol}")
        quote = None
        if not frame.empty:
            stamp = pd.Timestamp(frame.index[-1])
            if stamp.tz is None:
                stamp = stamp.tz_localize(signal_quality.zone_for(symbol))
            quote = (float(frame["Close"].iloc[-1]), "إغلاق آخر شمعة في الفحص · Yahoo Finance",
                     stamp.tz_convert("Asia/Riyadh").strftime("%d/%m/%Y %H:%M"))
        show_chart_signal(item, events, None, location="scanner", quote=quote)
        if not frame.empty:
            st.plotly_chart(price_chart(frame, [], currency, levels=levels), width="stretch",
                            key="breakout_preview")
        st.button("فتح الفرصة في الشارت الرئيسي", on_click=st.session_state.__setitem__,
                  args=("open_breakout", item))
        st.button("اختبر هذه الفرصة", key="backtest_scan_opportunity",
                  on_click=st.session_state.__setitem__, args=("open_opportunity_backtest", item))
        follow_action(item, owner, key_prefix="scan")
        waiting_ui.capture(owner, item, flow.current_state(item, events), location="scanner")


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


def refresh_tracked(owner, tracking, now):
    """Refresh once per source and interval, then persist newly observed states."""
    pending = {key: (item, events) for key, (item, events) in tracking.items()
               if not events or events[-1]["kind"] not in breakouts.TERMINAL}
    groups, prices = {}, {}
    for key, (item, _) in pending.items():
        symbol, period, interval = (item[name] for name in ("symbol", "period", "interval"))
        if item.get("feed"):
            price_key = (symbol, period, interval, item["feed"])
            if price_key not in prices:
                prices[price_key] = breakouts.completed_bars(load_prices(item), symbol, interval, now)
        else:
            groups.setdefault((period, interval), set()).add(symbol)
    for (period, interval), symbols in groups.items():
        histories, _ = get_history_batch(sorted(symbols), period, interval)
        for symbol in symbols:
            prices[symbol, period, interval, None] = breakouts.completed_bars(
                histories.get(symbol, pd.DataFrame()), symbol, interval, now)

    refreshed, warnings = dict(tracking), []
    observed_at = pd.Timestamp.now(tz="UTC")
    for key, (item, previous) in pending.items():
        symbol, period, interval = (item[name] for name in ("symbol", "period", "interval"))
        frame = prices[symbol, period, interval, item.get("feed")]
        quality = signal_quality.assess(symbol, interval, frame, now, feed=item.get("feed"))
        events, warning = (breakouts.follow(item, frame, previous) if quality.usable else (previous, quality.status))
        if events != previous:
            evidence = signal_ledger.observations(item, events, frame, observed_at)
            if owner:
                if not notifications.update_tracking(owner, tracking_payload(item, previous),
                                                     tracking_payload(item, events), evidence=evidence):
                    warning = "تغيّر السجل في جلسة أخرى."
                    events = previous
            else:
                st.session_state["breakout_tracking"][key] = (item, events)
                signal_ledger.save(owner, evidence)
            refreshed[key] = item, events
        if warning:
            warnings.append(f"{symbol} · {warning}")
    return refreshed, warnings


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
    if active:
        tracking, warnings = refresh_tracked(owner, tracking, pd.Timestamp.now(tz="UTC"))
        for warning in warnings:
            st.warning(warning)
    rows, timelines = [], {}
    for key, (item, events) in tracking.items():
        symbol, interval = item["symbol"], item["interval"]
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
