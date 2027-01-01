"""Decision tools using closed bars and private workspace settings."""

from html import escape
from time import monotonic

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from services import breakouts, decision_tools as tools
from services import workspace_tools_ui as storage
from services.backtest import run_backtest
from services.chart_status import chart_status
from services.charts import price_chart
from services.market_data import get_fundamentals_news, get_history, get_history_batch

MARKETS = ("السعودي", "الأمريكي")


@st.cache_data(ttl=60, show_spinner=False)
def history(symbol, period, interval):
    return get_history(symbol, period, interval)


def show_decision(symbol, setup, currency):
    with st.expander("خريطة القرار وقائمة التحقق"):
        if st.button("حدّث خريطة القرار"):
            now = pd.Timestamp.now(tz="UTC")
            intervals = {}
            with st.spinner("جارٍ فحص الشموع المكتملة في الأطر الثلاثة…"):
                for timeframe, (_, period) in tools.TIMEFRAMES.items():
                    intervals[timeframe] = tools.decision_row(
                        history(symbol, period, timeframe), symbol, timeframe, now)
            st.session_state.decision_map = (symbol, now, intervals)
        saved = st.session_state.get("decision_map")
        if not saved or saved[0] != symbol:
            st.caption("حمّل اتجاه اليومي والساعة و٥ دقائق من آخر إغلاق متاح لكل إطار.")
            return
        _, fetched, rows = saved
        cols = st.columns(len(tools.TIMEFRAMES))
        for col, (frame, (label, _)) in zip(cols, tools.TIMEFRAMES.items()):
            row = rows[frame]
            if row:
                levels = row["levels"]
                col.metric(label, row["trend"])
                col.caption(f"بداية شمعة الإغلاق {row['at']}")
                if levels:
                    col.write(f"مقاومة {levels['trigger']:,.4f} · دعم {levels['invalidation']:,.4f}")
                col.button(f"عرض {label}", key=f"decision-frame-{frame}",
                           on_click=st.session_state.__setitem__, args=("open_decision_frame", frame))
            else:
                col.info(f"{label} · بيانات غير كافية")
        directions = {row["trend"] for row in rows.values() if row and row["trend"] != "محايد"}
        if len(directions) > 1:
            st.warning("اتجاهات الأطر تختلف. راجع الإطار الذي تعارض مع خطة الدخول.")
        st.caption(f"Yahoo Finance · قد تتأخر البيانات · وقت التحديث {fetched.tz_convert('Asia/Riyadh'):%H:%M} بتوقيت الرياض.")
        quantity = st.number_input("الكمية المخططة", min_value=0.0, key=f"decision-qty-{symbol}")
        budget = st.number_input(f"حد الخسارة المخططة {currency}", min_value=0.0,
                                 key=f"decision-budget-{symbol}")
        lower = rows["5m"]
        if not lower and not setup:
            st.info("قائمة التحقق تحتاج شمعة ٥ دقائق قابلة للتقييم.")
            return
        if setup:
            st.caption("تستخدم القائمة إطار الفرصة ومستوياتها الثابتة، مع فحص آخر إغلاق من مصدرها.")
            levels = setup["levels"]
            current = history(symbol, setup["period"], setup["interval"])
            complete = breakouts.completed_bars(current, symbol, setup["interval"], fetched)
            events, warning = breakouts.follow(setup, complete, [])
            if warning:
                st.warning(warning)
                return
            lower = {"close": float(complete["Close"].iloc[-1])}
            st.caption(f"بداية شمعة التحقق {complete.index[-1]}")
            state = events[-1]["kind"] if events else setup["state"]
        else:
            levels = lower["levels"]
            state = breakouts.ENTRY if breakouts.is_breakout(lower["close"], levels) else breakouts.OPEN
            st.caption("تُحسب القائمة على آخر شمعة ٥ دقائق مكتملة ومستوياتها المرجعية.")
        for label, result in zip(tools.CHECKS, tools.decision_checks(levels, state, lower["close"], quantity, budget)):
            st.write(f"{'✓ تحقق' if result is True else '✗ لم يتحقق' if result is False else '— يحتاج بيانات'} · {label}")
        st.caption("مخاطرة الوقف تقدير سعري قبل الرسوم والفجوات. القائمة مبنية على الإغلاق المعروض.")


def show_volume(frame):
    with st.expander("خريطة السيولة والحجم"):
        if not st.checkbox("اعرض توزيع الحجم حسب السعر"):
            return
        count = st.select_slider("عدد الشموع لتحليل الحجم", [30, 60, 120, 200], value=60)
        plotted = tools.volume_profile(frame.tail(count), bins=24)
        if plotted.empty:
            st.info("لا يتوفر حجم تداول قابل للتحليل.")
            return
        figure = go.Figure(go.Bar(x=plotted["الحجم"], y=plotted["السعر"], orientation="h"))
        figure.update_layout(height=325, xaxis_title="حجم التداول", yaxis_title="السعر")
        st.plotly_chart(figure, width="stretch", key="workspace-volume-profile")
        ratio = tools.volume_ratio(frame)
        if ratio is not None:
            st.metric("حجم آخر شمعة مكتملة مقارنة بمتوسط 20 سابقة", f"{ratio:.2f}×")
        st.caption("توزيع تقريبي. يُنسب حجم كل شمعة إلى متوسط أعلى وأدنى سعر والإغلاق. تعتمد الخريطة على حجم المزود للفترة المعروضة.")


def show_analysis_export(frame, symbol, interval, currency, source, levels, reason):
    with st.expander("تصدير لقطة التحليل PNG"):
        if not st.checkbox("جهّز لقطة للمشاركة"):
            return
        show_levels = st.checkbox("أظهر مستويات التحليل في اللقطة", value=True)
        show_reason = st.checkbox("أظهر سبب الإشارة في اللقطة", value=bool(reason))
        show_source = st.checkbox("أظهر مصدر البيانات وتاريخها", value=True)
        title = f"NAMA · {escape(symbol)} · {escape(interval)}"
        if show_source:
            title += f"<br>{escape(source)} · {escape(str(frame.index[-1]))}"
        figure = price_chart(frame.tail(60), [], currency, scenario_levels=levels if show_levels else None,
                             title=title)
        if show_reason and reason:
            figure.add_annotation(text=escape(reason), xref="paper", yref="paper", x=0, y=-0.17,
                                  showarrow=False, xanchor="left")
            figure.update_layout(margin_b=110)
        st.plotly_chart(figure, width="stretch", key="analysis-export", config={
            "displayModeBar": True, "displaylogo": False,
            "toImageButtonOptions": {"format": "png", "filename": f"nama-{symbol}-{interval}", "scale": 2},
        })
        st.caption("اضغط زر الكاميرا في الرسم لتنزيل الصورة.")


def show_replay(symbol, currency):
    pending = st.session_state.get("replay_event")
    event_date = pending[1] if pending and pending[0] == symbol else None
    with st.expander("إعادة تشغيل الشارت", expanded=bool(event_date)):
        if event_date:
            st.session_state.replay_interval = "1d"
            st.session_state.pop("replay_event")
        interval = st.selectbox("فاصل إعادة التشغيل", ["5m", "1h", "1d"], key="replay_interval")
        period = tools.TIMEFRAMES[interval][1]
        key = symbol, interval
        manual_load = st.button("حمّل سجل إعادة التشغيل")
        if manual_load or event_date:
            with st.spinner("جارٍ تحميل السجل…"):
                frame = breakouts.completed_bars(history(symbol, period, interval), symbol, interval,
                                                 pd.Timestamp.now(tz="UTC"))
                st.session_state.replay_bars = (key, frame)
        saved = st.session_state.get("replay_bars")
        if not saved or saved[0] != key:
            return
        frame = saved[1]
        if len(frame) < 22:
            st.info("السجل غير كافٍ لإعادة التشغيل.")
            return
        dates = list(dict.fromkeys(frame.index[20:].date))[::-1]
        date_key = f"replay-date-{symbol}-{interval}"
        if event_date:
            prior = [day for day in dates if day < event_date]
            if not prior or event_date > dates[0] or event_date < dates[-1]:
                st.info("تاريخ الحدث خارج سجل التدريب المتاح.")
            else:
                st.session_state[date_key] = prior[0]
                selected_step = f"replay-step-{symbol}-{interval}-{prior[0]}"
                st.session_state.pop(selected_step, None)
                st.session_state[f"{selected_step}-practice"] = True
                st.caption(f"التدريب يبدأ من آخر جلسة قبل {event_date}.")
        date = st.selectbox("جلسة البداية", dates, index=None if date_key in st.session_state else min(1, len(dates)-1),
                            key=date_key)
        if date is None:
            return
        first = next(index for index, day in enumerate(frame.index.date) if day == date)
        first = max(first, 20)
        last = min(len(frame)-1, first+119)
        step_key = f"replay-step-{symbol}-{interval}-{date}"
        practice = st.toggle("درّبني على تأكيد الاختراق", key=f"{step_key}-practice",
                             help="اختر إجابتك قبل كشف الشمعة التالية.")
        autoplay = st.toggle("تشغيل الشموع تلقائيًا", key=f"{step_key}-play", disabled=practice) and not practice
        if not autoplay:
            st.session_state.pop(f"{step_key}-last-tick", None)

        stopped = st.session_state.get(step_key, first) >= last
        @st.fragment(run_every="1s" if autoplay and not stopped else None)
        def render():
            position = min(last, max(first, st.session_state.setdefault(step_key, first)))
            if autoplay and position < last:
                now = monotonic()
                tick_key = f"{step_key}-last-tick"
                previous_tick = st.session_state.setdefault(tick_key, now)
                if now - previous_tick >= 0.9:
                    position += 1
                    st.session_state[step_key] = position
                    st.session_state[tick_key] = now
                    if position == last:
                        st.rerun(scope="app")
            a, b, c = st.columns(3)
            a.button("الشمعة السابقة", disabled=autoplay or position <= first, on_click=st.session_state.__setitem__,
                     args=(step_key, max(first, position-1)))
            b.button("الشمعة التالية", disabled=practice or autoplay or position >= last,
                     on_click=st.session_state.__setitem__,
                     args=(step_key, min(last, position+1)))
            c.button("إعادة من البداية", disabled=autoplay, on_click=st.session_state.__setitem__, args=(step_key, first))
            if position == last:
                st.caption("انتهى المقطع. أوقف التشغيل التلقائي للعودة إلى البداية.")
            revealed = frame.iloc[:position+1]
            if practice:
                answer_key = f"{step_key}-answer"
                feedback = st.session_state.get(answer_key)
                if feedback and feedback["position"] == position and position > first:
                    st.write(feedback["text"])
                reference = breakouts.setup_levels(revealed)
                if reference and position < last:
                    resistance = reference["trigger"]
                    invalidation = reference["invalidation"]
                    st.caption(f"تأكيد فوق {resistance:,.4f} · إلغاء عند {invalidation:,.4f} أو دونه.")
                    answer = st.radio("كيف ستتغيّر الحالة عند إغلاق الشمعة التالية؟",
                                      (breakouts.ENTRY, breakouts.CANCEL, breakouts.OPEN),
                                      index=None, horizontal=True,
                                      key=f"{step_key}-choice-{position}")
                    if st.button("اكشف الشمعة وصحّح إجابتي", disabled=answer is None):
                        close = float(frame["Close"].iloc[position + 1])
                        actual = breakouts.pending_state(close, reference)
                        result = "إجابتك صحيحة." if answer == actual else "الإجابة تختلف عن نتيجة الشمعة."
                        st.session_state[answer_key] = {"position": position + 1,
                            "text": f"{result} الحالة: {actual}. الإغلاق {close:,.4f}، التأكيد فوق {resistance:,.4f}، "
                                    f"والإلغاء عند {invalidation:,.4f} أو دونه."}
                        st.session_state[step_key] = position + 1
                        st.rerun(scope="app")
            prior = breakouts.setup_levels(revealed.iloc[:-1])
            signal = breakouts.is_breakout(revealed["Close"].iloc[-1], prior)
            retest = breakouts.retest_levels(revealed)
            retained = st.session_state.get("replay_setup")
            replay_id = key, date
            if position == first or not retained or retained[0] != replay_id or retained[1] > position:
                item = None
                for offset in range(first, position+1):
                    item = item or breakout_at(frame.iloc[:offset+1], symbol, period, interval)
            else:
                item = retained[2] or breakout_at(revealed, symbol, period, interval)
            st.session_state.replay_setup = replay_id, position, item
            levels = prior if signal else retest
            st.caption(f"شمعة {position-first+1} من {last-first+1} · {revealed.index[-1]} · Yahoo Finance")
            if item:
                events, _ = breakouts.follow(item, revealed, [])
                if events:
                    state = events[-1]
                    st.write(f"{state['kind']} · {state['at']} · {state['close']:,.4f}")
                    levels = item["levels"]
            st.plotly_chart(price_chart(revealed.tail(60), [], currency, levels=levels), width="stretch",
                            key="historical-candle-replay")
            st.caption("يستند التقييم إلى الشموع التي ظهرت حتى هذه النقطة. تُتابع أول إشارة مؤكدة من بداية العرض.")

        render()

def breakout_at(frame, symbol, period, interval):
    item = breakouts.make_setup(frame, symbol, period, interval)
    if item and item["state"] == breakouts.ENTRY:
        return item
    return breakouts.make_retest(frame, symbol, period, interval)


def backtest_bars(symbol, period, interval, *, load=None):
    """Freeze each input until a new historical test explicitly refreshes it."""
    key = (symbol, period, interval)
    snapshots = st.session_state.setdefault("backtest_snapshots", {})
    if key not in snapshots:
        raw = (load or get_history)(symbol, period, interval)
        snapshots[key] = breakouts.completed_bars(raw, symbol, interval, pd.Timestamp.now(tz="UTC")).copy()
    return snapshots[key]


def backtest_range(bars):
    if bars.empty:
        return "غير متاح"
    return f"{bars.index[0]:%Y-%m-%d} — {bars.index[-1]:%Y-%m-%d}"


def show_backtest_candle(trades, frame, symbol):
    with st.expander("راجع شمعة الدخول أو الخروج"):
        selected = st.selectbox("صفقة المحاكاة", range(len(trades)),
                                format_func=lambda i: f"{trades.iloc[i]['entry_date']} · "
                                f"{trades.iloc[i]['reason']} · {trades.iloc[i]['return_pct']:+.2f}%")
        trade = trades.iloc[selected]
        choices = {"إشارة الدخول": ("signal_date", trade.get("signal_reason") or "تحقّق شرط الاستراتيجية."),
                   "تنفيذ الدخول": ("entry_date", "افتتاح شمعة الدخول في المحاكاة."),
                   "سبب الخروج": ("exit_trigger_date", trade["reason"]),
                   "تنفيذ الخروج": ("exit_date", trade["reason"])}
        label = st.radio("الشمعة", list(choices), horizontal=True, key="bt_review_candle")
        field, reason = choices[label]
        requested = trade.get(field, trade["exit_date"])
        if st.button("اعرض شمعة صفقة المحاكاة"):
            st.session_state.bt_candle_shown = (symbol, requested, label)
        if st.session_state.get("bt_candle_shown") != (symbol, requested, label):
            return
        stamp = pd.Timestamp(requested)
        if stamp not in frame.index:
            st.info("شمعة الصفقة خارج صورة البيانات المحفوظة لهذا الاختبار.")
            return
        position = frame.index.get_loc(stamp)
        window = frame.iloc[max(0, position - 12):position + 9]
        figure = price_chart(window, [], "SAR" if symbol.endswith(".SR") else "USD", title=symbol)
        row = frame.loc[stamp]
        price = row["Close"] if label in ("إشارة الدخول", "سبب الخروج") else trade[
            "entry" if label == "تنفيذ الدخول" else "exit"]
        figure.add_trace(go.Scatter(x=[stamp], y=[price], mode="markers", name=label,
                                    marker={"size": 13, "color": "#F4D28B", "symbol": "diamond"}), row=1, col=1)
        st.caption(f"{label} · {requested} · {reason}")
        st.plotly_chart(figure, width="stretch", key="bt_trade_candle")


def show_stress(symbols, strategy, threshold, period, interval, horizon, fee, slippage, holdout):
    with st.expander("اختبار تحمّل الاستراتيجية"):
        key = (tuple(symbols), strategy, threshold, period, interval, horizon, fee, slippage, holdout)
        if st.button("اختبر أثر التكاليف وتأخر الدخول", disabled=not symbols):
            results = []
            with st.spinner("جارٍ حساب السيناريوهات…"):
                for name, symbol in symbols:
                    bars = backtest_bars(symbol, period, interval)
                    if len(bars) < (86 if holdout else 61):
                        results.append({"السوق": name, "السهم": symbol, "السيناريو": "بيانات غير كافية"})
                        continue
                    cutoff = bars.index[int(len(bars) * 0.70)] if holdout else None
                    cases = (("الأساس", fee, slippage, 0), ("رسوم أعلى", fee+0.15, slippage, 0),
                             ("انزلاق أعلى", fee, slippage+0.25, 0), ("تأخر شمعة إضافية", fee, slippage, 1),
                             ("تكاليف أعلى وتأخر", fee+0.15, slippage+0.25, 1))
                    for label, total_fee, friction, delay in cases:
                        _, stats = run_backtest(bars, strategy, threshold, horizon, total_fee, friction,
                                                evaluate_from=cutoff, entry_delay=delay)
                        results.append({"السوق": name, "السهم": symbol, "السيناريو": label,
                                        "نطاق البيانات": backtest_range(bars),
                                        "عدد الصفقات": stats["trades"], "صافي العائد %": stats["net_return_pct"],
                                        "أقصى تراجع %": stats["max_drawdown_pct"]})
            st.session_state.stress_output = (key, results)
        saved = st.session_state.get("stress_output")
        if saved and saved[0] == key:
            st.dataframe(saved[1], hide_index=True, width="stretch")
        st.caption("تستخدم المقارنة والتحمّل الشموع المحفوظة نفسها لكل سهم. المصدر: Yahoo Finance.")
        st.caption("الرسوم الأعلى تضيف 0.15 نقطة مئوية والانزلاق الأعلى 0.25 نقطة مئوية. التأخر يعني الدخول بعد شمعة إضافية. تُعرض كل عينة سوق على حدة.")


def show_rule_performance(fee, slippage, horizon):
    with st.expander("أداء القواعد حسب السوق", key="rule_performance"):
        market = st.radio("سوق المقارنة", MARKETS, horizontal=True, key="performance_market")
        sample = ("2222.SR", "1120.SR", "2010.SR") if market == "السعودي" else ("AAPL", "MSFT", "SPY")
        rule = st.selectbox("قاعدة الأداء", list(breakouts.STRATEGIES),
                            format_func=breakouts.STRATEGIES.get, key="performance_rule")
        period = st.selectbox("سنوات بيانات الأداء", ["2y", "5y"], index=1)
        holdout = st.checkbox("عرض آخر 30% من السجل فقط", value=True, key="performance_holdout")
        key = (sample, rule, period, horizon, fee, slippage, holdout)
        st.caption(f"العينة المحددة: {'، '.join(sample)}. الشموع يومية من Yahoo Finance. "
                   "تُعرض النتائج لكل سهم على حدة.")
        if st.button("احسب أداء القاعدة"):
            report = []
            with st.spinner("جارٍ اختبار القاعدة على العينة…"):
                for symbol in sample:
                    bars = backtest_bars(symbol, period, "1d")
                    row = {"السهم": symbol, "عدد الشموع المتاحة": len(bars)}
                    split = int(len(bars) * .70) if holdout else 59
                    if len(bars) < (86 if holdout else 61):
                        report.append({**row, "الحالة": "سجل غير كافٍ"})
                        continue
                    cutoff = bars.index[split]
                    _, result = run_backtest(bars, rule, 70, horizon, fee, slippage, evaluate_from=cutoff)
                    _, delayed = run_backtest(bars, rule, 70, horizon, fee, slippage,
                                              evaluate_from=cutoff, entry_delay=1)
                    report.append({**row, "الفترة المقيمة": backtest_range(bars.iloc[split:]),
                                   "صفقات": result["trades"], "عائد بعد التكاليف %": result["net_return_pct"],
                                   "أقصى تراجع %": result["max_drawdown_pct"],
                                   "صفقات عند التأخر": delayed["trades"],
                                   "عائد عند تأخر شمعة %": delayed["net_return_pct"],
                                   "الحالة": "عينة صفقات محدودة" if result["trades"] < 10 else "اكتمل"})
            st.session_state.rule_performance_output = key, report
        saved = st.session_state.get("rule_performance_output")
        if saved and saved[0] == key:
            st.dataframe(saved[1], hide_index=True, width="stretch")
            st.caption(f"رسوم {fee:.2f}% · انزلاق {slippage:.2f}% لكل صفقة · حد الاحتفاظ {horizon} شمعة.")


def show_grid(owner, symbols, label):
    with st.expander("لوحة متابعة بأربعة شارتات"):
        original = storage.items(owner, "grid").get("layout")
        saved = original["slots"] if original else []
        count = st.selectbox("عدد الشارتات", [1, 2, 3, 4], index=max(0, len(saved)-1))
        config = []
        with st.form("grid-config"):
            for index in range(count):
                left, right = st.columns(2)
                known = saved[index] if index < len(saved) else None
                choices = list(dict.fromkeys([*([known[0]] if known else []), *symbols]))
                if not choices:
                    break
                symbol = left.selectbox(f"سهم الشارت {index+1}", choices, format_func=label,
                                        key=f"workspace-grid-symbol-{index}")
                frames = list(tools.TIMEFRAMES)
                frame = right.selectbox(f"فاصل الشارت {index+1}", frames,
                                        index=frames.index(known[1]) if known else 0,
                                        format_func=lambda unit: tools.TIMEFRAMES[unit][0])
                config.append([symbol, frame])
            if st.form_submit_button("احفظ واعرض اللوحة", disabled=not config):
                changed = {"id": "layout", "slots": config}
                if original:
                    if not storage.update(owner, "grid", original, changed):
                        st.warning("تغيّر الترتيب في جلسة أخرى. حدّث الصفحة.")
                        return
                else:
                    storage.save(owner, "grid", changed)
                st.rerun()
        storage.storage_caption(owner)
        if not saved:
            return
        columns = st.columns(2 if len(saved) > 1 else 1)
        now = pd.Timestamp.now(tz="UTC")
        for index, (symbol, interval) in enumerate(saved):
            with columns[index % len(columns)]:
                period = tools.TIMEFRAMES[interval][1]
                frame = history(symbol, period, interval)
                st.markdown(f"**{symbol} · {tools.TIMEFRAMES[interval][0]}**")
                if frame.empty:
                    st.info("تعذّر جلب السعر.")
                    continue
                currency = "SAR" if symbol.endswith(".SR") else "USD"
                quality = chart_status(currency, now, historical=False, stale=False,
                                       feed=None, connection=None, last_trade=None)
                st.caption(f"{quality} · Yahoo Finance · {frame.index[-1]}")
                figure = price_chart(frame.tail(45), [], currency)
                figure.update_layout(height=350)
                st.plotly_chart(figure, width="stretch", key=f"grid-chart-{index}")


def scanner_filter(owner, market, scan_settings):
    with st.expander("فلاتر الماسح المحفوظة"):
        storage.storage_caption(owner)
        existing = {key: item for key, item in storage.items(owner, "scanner_filter").items()
                    if item["market"] == market}
        labels = {key: item["name"] for key, item in existing.items()}
        selected = st.selectbox("فلتر محفوظ", [None, *labels],
                                format_func=lambda key: labels.get(key, "بدون فلتر محفوظ"), key=f"filter-selection-{market}")
        prefix = f"scan-filter-{market}"
        if selected and st.button("طبّق الفلتر المحفوظ"):
            item = existing[selected]
            st.session_state[f"{prefix}-volume"] = item["volume"]
            st.session_state[f"{prefix}-distance"] = item["distance"]
            st.session_state[f"{prefix}-score"] = item["score"]
            if item.get("settings") and item["settings"] != scan_settings:
                st.session_state.pending_scanner_settings = item["settings"]
                st.rerun()
        left, middle, right = st.columns(3)
        score = left.number_input("أدنى درجة قواعد للفلتر", 0, 100, 0, key=f"{prefix}-score")
        volume = middle.number_input("أدنى حجم نسبي ×", 0.0, 10.0, 0.0, step=0.1, key=f"{prefix}-volume")
        distance = right.number_input("أقصى مسافة عن قمة 20 شمعة %", 0.0, 20.0, 0.0, step=0.5,
                                      key=f"{prefix}-distance")
        name = st.text_input("اسم الفلتر", max_chars=60).strip()
        if st.button("احفظ إعدادات الفلتر", disabled=not name):
            key = f"{market}:{name.casefold()}"
            item = dict(id=key, name=name, market=market, volume=volume, distance=distance,
                        score=score, settings=scan_settings)
            original = existing.get(key)
            if original:
                if storage.update(owner, "scanner_filter", original, item):
                    st.toast("حُدّث الفلتر.")
                else:
                    st.warning("تغيّر الفلتر في جلسة أخرى.")
            else:
                storage.save(owner, "scanner_filter", item)
                st.rerun()
        st.caption("الصفر يعطّل الشرط. يُحفظ أيضًا النمط والفاصل والفترة والاستراتيجية وحد الدرجة الأساسي.")
        return score, volume, distance


def filter_exclusions(frame, score, filters):
    reasons = []
    min_score, min_volume, max_distance = filters
    if score < min_score:
        reasons.append(f"درجة {score} أقل من الحد {min_score}.")
    if min_volume:
        ratio = tools.volume_ratio(frame)
        if ratio is None:
            reasons.append("لا تتوفر بيانات حجم كافية لهذا الشرط.")
        elif ratio < min_volume:
            reasons.append(f"الحجم النسبي {ratio:.2f} أقل من {min_volume:.2f}.")
    if max_distance:
        levels = breakouts.setup_levels(frame.iloc[:-1])
        if not levels or abs(frame["Close"].iloc[-1] / levels["trigger"] - 1) * 100 > max_distance:
            reasons.append(f"السهم خارج نطاق {max_distance:g}% من المقاومة، أو تعذّر حسابها.")
    return reasons


def filter_matches(frame, score, filters):
    return not filter_exclusions(frame, score, filters)


def session_day(now):
    return pd.Timestamp(now).tz_convert("Asia/Riyadh").date().isoformat()


def register_scan(frames, interval, period, scan_when, total_symbols, markets):
    latest = st.session_state.setdefault("market_scan_samples", {})
    when = pd.Timestamp(scan_when)
    for market in markets:
        subset = {symbol: frame for symbol, frame in frames.items() if tools.market_name(symbol) == market}
        opportunities = []
        for symbol, frame in subset.items():
            bars = breakouts.completed_bars(frame, symbol, interval, when)
            for item in (breakouts.make_setup(bars, symbol, period, interval),
                         breakouts.make_retest(bars, symbol, period, interval)):
                if item:
                    opportunities.append(item)
        latest[market] = {"at": when, "symbols": list(subset), "opportunities": opportunities,
                          "requested": sum(tools.market_name(symbol) == market for symbol in total_symbols)}


def show_today(tracked):
    with st.expander("فرص اليوم", expanded=True):
        now = pd.Timestamp.now(tz="UTC")
        latest = st.session_state.get("market_scan_samples", {})
        current = {market: sample for market, sample in latest.items()
                   if session_day(sample["at"]) == session_day(now)}
        if not current:
            st.info("شغّل ماسح الفرص لعرض أحدث دفعة في هذه الجلسة.")
            return
        market = st.selectbox("سوق فرص اليوم", ["السوقان", *MARKETS])
        statuses = st.multiselect("حالات فرص اليوم", [breakouts.OPEN, breakouts.ENTRY, *sorted(breakouts.TERMINAL)])
        rows, visible = [], []
        for name, data in current.items():
            if market not in ("السوقان", name):
                continue
            st.caption(f"{name} · {len(data['symbols'])} من {data['requested']} رموز · "
                       f"وقت الفحص {data['at'].tz_convert('Asia/Riyadh'):%H:%M} بتوقيت الرياض")
            for item in data["opportunities"]:
                key = (item["symbol"], item["interval"], item["anchor"], item.get("strategy", breakouts.KEY))
                events = tracked.get(key, (None, []))[1]
                state = events[-1]["kind"] if events else item["state"]
                if not statuses or state in statuses:
                    visible.append(item)
                    rows.append({"السوق": name, "السهم": item["symbol"], "الفاصل": item["interval"],
                                 "الاستراتيجية": breakouts.STRATEGIES[item.get("strategy", breakouts.KEY)],
                                 "الحالة": state, "شمعة الفحص": item["anchor"]})
        if not rows:
            st.info("لا توجد فرص مطابقة للفلتر في الدفعات المعروضة.")
            return
        st.dataframe(rows, hide_index=True, width="stretch")
        index = st.selectbox("فرصة للشارت", range(len(rows)), format_func=lambda i: (
            f"{rows[i]['السهم']} · {rows[i]['الاستراتيجية']} · {rows[i]['الحالة']}"))
        st.button("افتح فرصة اليوم على الشارت", on_click=st.session_state.__setitem__,
                  args=("open_breakout", visible[index]))
        st.caption("الحالة من آخر فحص أو آخر حدث موثّق للفرصة المحفوظة. تُحدّث الفرص المحفوظة في تبويب التنبيهات.")


@st.cache_data(ttl=86400, show_spinner=False)
def sector_name(symbol):
    info, _ = get_fundamentals_news(symbol)
    return info.get("sector") or "قطاع غير متاح"


def show_market_summary():
    with st.expander("ملخص آخر جلسة وحركة القطاعات"):
        samples = st.session_state.get("market_scan_samples", {})
        if not samples:
            st.caption("شغّل الماسح لتحديد عينة من السوق.")
            return
        key = ("sector_activity", tuple((market, group["at"]) for market, group in samples.items()))
        if st.button("احسب الصعود والهبوط والقطاعات"):
            now = pd.Timestamp.now(tz="UTC")
            summaries, sectors = [], []
            with st.spinner("جارٍ تحميل إغلاقات عينة السوق وتصنيف القطاعات…"):
                for market, sample in samples.items():
                    # Bound provider work while showing who is included in the comparison.
                    universe = sorted(sample["symbols"])[:40]
                    frames, _ = get_history_batch(universe, "1mo", "1d")
                    moves = {}
                    for symbol, frame in frames.items():
                        snapshot = tools.latest_session_snapshot(frame, symbol, now)
                        if snapshot is not None:
                            moves[symbol] = snapshot
                    summaries.append({"السوق": market, "في العينة": len(universe), "إغلاقات مطابقة": len(moves),
                                      "صاعدة": sum(row["move"] > 0 for row in moves.values()),
                                      "هابطة": sum(row["move"] < 0 for row in moves.values()),
                                      "ثابتة": sum(row["move"] == 0 for row in moves.values())})
                    for symbol in sorted(moves)[:12]:
                        sectors.append({"السوق": market, "القطاع": sector_name(symbol),
                                        "التغير %": moves[symbol]["move"],
                                        "تقدير قيمة التداول": moves[symbol]["value"]})
            st.session_state.breadth_output = key, summaries, sectors
        saved = st.session_state.get("breadth_output")
        if saved and saved[0] == key:
            st.dataframe(saved[1], hide_index=True, width="stretch")
            if saved[2]:
                st.dataframe(tools.sector_activity(saved[2]), hide_index=True, width="stretch")
        st.caption("Yahoo Finance · العينة أول 40 سهمًا أبجديًا من آخر دفعة لكل سوق. يُحسب تغير الإغلاق لجلسات متطابقة، "
                   "وتُصنّف القطاعات لأول 12 سهمًا متوفرًا. قيمة التداول تقديرية (الإغلاق × الحجم)، "
                   "وحصة كل قطاع محسوبة داخل عينة سوقه.")


def show_journal_summary(records):
    with st.expander("تحليل مفكّرة الصفقات"):
        result = tools.journal_summary(records)
        if not result["reviews"]:
            st.caption("سجّل مراجعة بعد الصفقة لعرض الملخص.")
            return
        st.metric("صفقات منفذة ومراجَعة", result["executed"])
        st.write(f"التزام كامل {result['discipline']['نعم']} · جزئي {result['discipline']['جزئيًا']} · غير ملتزم {result['discipline']['لا']}")
        if result["outcomes"]:
            st.write(" · ".join(f"{label} {count}" for label, count in result["outcomes"].items()))
        if result["mistakes"]:
            st.dataframe([{"السبب الذي سجلته": label, "التكرار": count}
                          for label, count in result["mistakes"].most_common()],
                         hide_index=True, width="stretch")
        else:
            st.caption("تظهر الأنماط بعد إضافة أسباب الانحراف عن الخطة في مراجعاتك.")
