"""Screens for post-publication evaluation, session preparation and plan risk."""

import pandas as pd
import streamlit as st

from services import breakouts, monitoring, research, signal_ledger, signal_quality, signal_review, usage
from services import workspace_tools_ui as workspace
from services import waiting_ui
from services.backtest import run_backtest
from services.breakout_ui import refresh_tracked, show_decision, tracked_opportunities
from services.market_data import get_history
from services.workspace_tools_ui import company_events

INTERVAL_LABELS = {
    "1m": "دقيقة", "2m": "دقيقتان", "5m": "5 دقائق", "15m": "15 دقيقة",
    "30m": "30 دقيقة", "60m": "ساعة", "1h": "ساعة", "1d": "يومي", "1wk": "أسبوعي", "1mo": "شهري",
}


def show_attention(owner, watch, title):
    st.subheader("يستحق انتباهك")
    symbols = {symbol for symbol, _, _ in watch}
    tracked = {signal_ledger.source_id(item) for item, _ in tracked_opportunities(owner).values()}
    now = pd.Timestamp.now(tz="UTC")
    after = now - pd.Timedelta(days=7)
    actionable = {breakouts.ENTRY, breakouts.CANCEL, breakouts.EXIT, breakouts.TARGET, breakouts.STOP}
    signals = signal_review.recent_changes(signal_ledger.recent(owner), symbols, tracked, after, now)
    entries = [(row["observed_at"], "إشارة", row["setup"], row["bar"], row["state"])
               for row in signals if row["state"] in actionable]
    for record in workspace.items(owner, waiting_ui.KIND).values():
        outcome = record.get("outcome")
        if outcome and after <= pd.Timestamp(record["reviewed_at"]) <= now:
            entries.append((record["reviewed_at"], "نتيجة انتظار", record["setup"], outcome["at"], outcome["kind"]))
    if not entries:
        st.caption("احفظ سهمًا أو تابع فرصة لتظهر هنا تغيّراتها ونتائج قرارات الانتظار.")
        return
    distinct = {(signal_ledger.source_id(item), bar, state): (at, kind, item, bar, state)
                for at, kind, item, bar, state in entries}
    for index, (_, kind, item, bar, state) in enumerate(
            sorted(distinct.values(), key=lambda row: pd.Timestamp(row[0]), reverse=True)[:4]):
        with st.container(border=True, horizontal=True, vertical_alignment="center"):
            st.write(f"**{title(item['symbol'])}** · {kind} · {state}")
            st.button("افتح شمعة الحدث", key=f"attention_candle_{index}", on_click=st.session_state.__setitem__,
                      args=("open_breakout", {**item, "focus_at": bar}))


def show_updates(owner, watch, title):
    with st.container(key="nama_home_updates"):
        st.subheader("وش تغيّر من آخر مراجعة؟")
        symbols = {symbol for symbol, _, _ in watch}
        tracking = tracked_opportunities(owner)
        if not symbols and not tracking:
            st.caption("احفظ سهمًا للمراقبة أو تابع فرصة حتى تظهر مستجداتها هنا.")
            return
        usage.record(owner, "signal_follow")
        now = pd.Timestamp.now(tz="UTC")
        if any(not events or events[-1]["kind"] not in breakouts.TERMINAL for _, events in tracking.values()):
            if st.button("تحقّق من الفرص المتابَعة"):
                with st.spinner("جارٍ التحقق من الشموع المكتملة…"):
                    _, warnings = refresh_tracked(owner, tracking, now)
                now = pd.Timestamp.now(tz="UTC")
                if warnings:
                    with st.expander("تعذّر تحديث بعض الفرص"):
                        for warning in warnings:
                            st.write(warning)
        tracked = {signal_ledger.source_id(item) for item, _ in tracking.values()}
        previous = workspace.items(owner, "signal_updates").get("last_review")
        after = pd.Timestamp(previous["observed_at"]) if previous else now - pd.Timedelta(days=7)
        changes = signal_review.recent_changes(signal_ledger.recent(owner), symbols, tracked, after, now)
        if previous:
            st.caption(f"آخر مراجعة {after.tz_convert('Asia/Riyadh'):%d/%m/%Y %H:%M} بتوقيت الرياض.")
        else:
            st.caption("أحدث التغيّرات التي رصدها نماء خلال آخر 7 أيام.")
        if not changes:
            st.caption("لا توجد مستجدات مرصودة للأسهم والفرص التي تتابعها.")
            return
        by_id = {row["opportunity"]: row for row in changes}
        chosen = st.selectbox(f"فرص لها مستجدات ({len(changes)})", list(by_id), key="home_signal_update",
                              format_func=lambda key: f"{title(by_id[key]['symbol'])} · {by_id[key]['state']} · "
                              f"{INTERVAL_LABELS.get(by_id[key]['interval'], by_id[key]['interval'])}")
        row = by_id[chosen]
        show_decision(row["setup"], row["state"], location="home", close=row["candle"]["Close"],
                      candle=row["bar"], observed=row["observed_at"])
        with st.container(horizontal=True, gap="small"):
            st.button("افتح شمعة المستجد على الشارت", on_click=st.session_state.__setitem__,
                      args=("open_breakout", {**row["setup"], "focus_at": row["bar"]}))
            if st.button("تمت مراجعة المستجدات"):
                checkpoint = {"id": "last_review", "observed_at": changes[0]["observed_at"]}
                if previous and not workspace.update(owner, "signal_updates", previous, checkpoint):
                    st.warning("تغيّر وقت المراجعة من جلسة أخرى. أعد فتح الصفحة.")
                else:
                    if not previous:
                        workspace.save(owner, "signal_updates", checkpoint)
                    st.rerun()


def show_performance(owner, fee, slippage):
    with st.expander("أداء الإشارات بعد رصدها"):
        market = st.radio("سوق متابعة الأداء", ("السعودي", "الأمريكي"), horizontal=True)
        rule = st.selectbox("قاعدة المتابعة", ["الكل", *breakouts.STRATEGIES],
                            format_func=lambda key: breakouts.STRATEGIES.get(key, key))
        market_code = "XSAU" if market == "السعودي" else "XNYS"
        records = [row for row in signal_ledger.recent(owner)
                   if row["market"] == market_code and rule in ("الكل", row["rule"])]
        intervals = sorted({row["interval"] for row in records})
        selected_interval = st.selectbox("فاصل الإشارة", ["الكل", *intervals],
                                         format_func=lambda key: INTERVAL_LABELS.get(key, key))
        groups = signal_review.published(row for row in records if selected_interval in ("الكل", row["interval"]))
        groups = dict(sorted(groups.items(), key=lambda pair: pd.Timestamp(pair[1][0]["observed_at"]),
                             reverse=True)[:12])
        st.caption("أحدث 12 فرصة مطابقة من سجل أدلتك، بما فيها الفرص المنتظرة والملغاة. "
                   "تُجلب الشموع عند طلب المراجعة.")
        if not groups:
            st.info("لا توجد فرص موثّقة تطابق التصفية الحالية.")
            return
        confirmed = {key for key, history in groups.items() if any(row["state"] == breakouts.ENTRY for row in history)}
        signature = ("observed-sample", owner, market, rule, selected_interval, fee, slippage, tuple(sorted(groups)))
        if st.button("راجع نتائج الإشارات"):
            now = pd.Timestamp.now(tz="UTC")
            cache, table, updates = {}, [], []
            with st.spinner("جارٍ مراجعة الشموع من مصادر الإشارات الأصلية…"):
                for opportunity, history in groups.items():
                    item = history[0].get("setup")
                    if not item:
                        continue
                    symbol, interval = item["symbol"], item["interval"]
                    key = symbol, interval, item["period"], item.get("feed")
                    if key not in cache:
                        raw = monitoring.load_prices({**item, "feed": item.get("feed")})
                        bars = breakouts.completed_bars(raw, symbol, interval, now)
                        cache[key] = bars, signal_quality.assess(symbol, interval, bars, now, feed=item.get("feed"))
                    bars, quality = cache[key]
                    if quality.usable and item.get("rule_version") == signal_ledger.RULE_VERSION:
                        changes = record_changes(history, item, bars, pd.Timestamp.now(tz="UTC"))
                        updates.extend(changes)
                        if any(row["state"] == breakouts.ENTRY for row in changes):
                            confirmed.add(opportunity)
                        by_key = {signal_ledger.key(row): row for row in history}
                        for row in changes:
                            by_key.setdefault(signal_ledger.key(row), row)
                        history = next(iter(signal_review.published(by_key.values()).values()))
                    result = signal_review.evaluate(history, bars, fee, slippage)
                    table.append({"السهم": symbol, "القاعدة": breakouts.STRATEGIES.get(
                        item.get("strategy", breakouts.KEY), "قاعدة سابقة"),
                        "الفاصل": INTERVAL_LABELS.get(interval, interval),
                        "أول رصد بتوقيت الرياض": pd.Timestamp(history[0]["observed_at"]).tz_convert(
                            "Asia/Riyadh").strftime("%d/%m/%Y %H:%M"),
                        "المصدر": history[0]["origin"], **result,
                        "جودة البيانات": quality.status})
                signal_ledger.save(owner, updates)
                st.session_state.forward_review = signature, table, pd.Timestamp.now(tz="UTC"), len(confirmed)
        saved = st.session_state.get("forward_review")
        current = saved and saved[0] == signature
        observed_metric, confirmed_metric = st.columns(2)
        observed_metric.metric("فرص موثقة في العينة", len(groups))
        confirmed_metric.metric("فرص تأكّد دخولها", max(saved[3], len(confirmed)) if current else len(confirmed))
        if current:
            rows = saved[1]
            returns = [row["عائد بعد التكاليف %"] for row in rows if row["عائد بعد التكاليف %"] is not None]
            missed, completed, average = st.columns(3)
            missed.metric("افتتاح خارج نطاق الدخول",
                          sum(row["المحاكاة"] == signal_review.OUTSIDE_ENTRY_RANGE for row in rows))
            completed.metric("محاكاة اكتمل دخولها وخروجها", len(returns))
            average.metric("متوسط العائد بعد التكاليف", f"{sum(returns)/len(returns):+.2f}%" if returns else "—")
            st.dataframe(rows, hide_index=True, width="stretch")
            st.caption(f"المراجعة {saved[2].tz_convert('Asia/Riyadh'):%Y-%m-%d %H:%M} بتوقيت الرياض · "
                       f"الرسوم {fee:g}% والانزلاق {slippage:g}% لكل صفقة مكتملة. جميع النتائج افتراضية.")


def record_changes(history, item, bars, now):
    existing = [{"at": row["bar"], "kind": row["state"], "close": row["candle"]["Close"]}
                for row in history if row["state"] != breakouts.OPEN]
    updated, warning = breakouts.follow(item, bars, existing)
    return signal_ledger.observations(item, updated, bars, now) if not warning and updated != existing else []


def show_comparison(fee, slippage, horizon):
    with st.expander("قارن القاعدة الأساسية بشرط حجم إضافي"):
        market = st.radio("سوق مقارنة القاعدة", research.UNIVERSES, horizontal=True)
        symbol = st.selectbox("سهم مقارنة القاعدة", research.UNIVERSES[market])
        period = st.selectbox("نطاق مقارنة القاعدة", ("2y", "5y"))
        rule = st.selectbox("قاعدة المقارنة", breakouts.STRATEGIES,
                            format_func=breakouts.STRATEGIES.get)
        context = (symbol, period, rule, fee, slippage, horizon)
        st.caption("الاختباران يستخدمان الشموع اليومية نفسها وآخر 30% من السجل. النسخة الثانية تشترط "
                   "حجم إشارة أعلى من متوسط العشرين شمعة السابقة.")
        if st.button("قارن نتيجتي القاعدة"):
            with st.spinner("جارٍ المقارنة على السجل نفسه…"):
                now = pd.Timestamp.now(tz="UTC")
                frame = breakouts.completed_bars(get_history(symbol, period, "1d"), symbol, "1d", now)
                rows = []
                if len(frame) >= 200:
                    split = int(len(frame) * .70)
                    cutoff = frame.index[split]
                    for name, volume in (("القاعدة الأساسية", False), ("القاعدة مع شرط الحجم", True)):
                        _, result = run_backtest(frame, rule, horizon=horizon, fee_pct=fee, slippage_pct=slippage,
                                                 evaluate_from=cutoff, require_volume=volume)
                        qualified = research.entry_opportunities(frame, rule, split, require_volume=volume)
                        rows.append({"النسخة": name, "شموع طابقت القاعدة": qualified, "صفقات": result["trades"],
                                     "العائد بعد التكاليف %": result["net_return_pct"],
                                     "أقصى تراجع %": result["max_drawdown_pct"]})
                st.session_state.volume_comparison = context, rows
        result = st.session_state.get("volume_comparison")
        if result and result[0] == context:
            if result[1]:
                st.dataframe(result[1], hide_index=True, width="stretch")
            else:
                st.info("لم يتوفر سجل كافٍ لفترة المقارنة.")


def show_session(owner, symbols, title):
    with st.expander("استعد للجلسة"):
        if not symbols:
            st.info("احفظ أسهمًا في المراقبة لتظهر مستجداتها هنا.")
            return
        selected = st.multiselect("أسهم ملخص الجلسة", symbols, default=symbols[:5],
                                  max_selections=8, format_func=title)
        now = pd.Timestamp.now(tz="UTC")
        latest = {}
        for row in signal_ledger.recent(owner):
            if row["symbol"] in selected and row["opportunity"] not in latest:
                latest[row["opportunity"]] = row
        if latest:
            st.dataframe([{"السهم": row["symbol"], "الحالة": row["state"],
                           "آخر رصد بتوقيت الرياض": pd.Timestamp(row["observed_at"]).tz_convert("Asia/Riyadh").strftime("%Y-%m-%d %H:%M"),
                           "مستوى التأكيد": row["levels"]["trigger"], "المصدر": row["origin"]}
                          for row in list(latest.values())[:20]], hide_index=True, width="stretch")
        else:
            st.caption("لا توجد إشارات موثقة للأسهم المختارة بعد.")
        st.caption("الحالات من الأدلة المحفوظة، وقد تتغير بعد آخر رصد.")
        key = owner, tuple(selected)
        if st.button("اجلب الأحداث القادمة", disabled=not selected):
            with st.spinner("جارٍ قراءة تقويم الشركات…"):
                today = now.tz_convert("Asia/Riyadh").date().isoformat()
                rows = {}
                missing = []
                for symbol in selected:
                    calendar = company_events(symbol)
                    if calendar is None:
                        missing.append(symbol)
                    for row in research.calendar_rows(symbol, calendar, now):
                        if row["date"] >= today:
                            display = "السوق" if row["url"] else symbol
                            rows[display, row["date"], row["title"]] = row
                st.session_state.session_events = key, rows, missing, now
        saved = st.session_state.get("session_events")
        if saved and saved[0] == key:
            _, rows, missing, fetched = saved
            st.caption(f"آخر جلب للتقويم {fetched.tz_convert('Asia/Riyadh'):%Y-%m-%d %H:%M} بتوقيت الرياض.")
            if rows:
                st.dataframe([{"السهم": display, "التاريخ": day, "الحدث": event, "المصدر": row["source"]}
                              for (display, day, event), row in sorted(rows.items(), key=lambda x: x[0][1])],
                             hide_index=True, width="stretch")
            else:
                st.info("لا توجد مواعيد قادمة ضمن نطاق التقويم المتاح.")
            if missing:
                st.caption("تعذّر الحصول على تقويم: " + "، ".join(missing))


def show_risk(setups):
    with st.expander("خريطة مخاطر الفرص التي أتابعها"):
        by_symbol = {}
        for item, events in setups.values():
            if not events or events[-1]["kind"] not in breakouts.TERMINAL:
                by_symbol.setdefault(item["symbol"], (item, events))
        if not by_symbol:
            st.info("تابع فرصة من الماسح أو الشارت لتجربة تقدير المخاطر.")
            return
        selected = st.multiselect("خطط افتراضية لحساب المخاطر", list(by_symbol), max_selections=8)
        plans = []
        for symbol in selected:
            item, _ = by_symbol[symbol]
            entry, stop = item["levels"]["trigger"], item["levels"]["invalidation"]
            cols = st.columns(3)
            cols[0].caption(f"{symbol} · دخول {entry:g} · وقف {stop:g}")
            qty = cols[1].number_input(f"كمية {symbol}", min_value=0.0, step=1.0)
            group = cols[2].text_input(f"قطاع أو مجموعة {symbol}", max_chars=40)
            plans.append((symbol, group.strip(), qty, entry, stop))
        rows = signal_review.risk_rows(plans)
        if rows:
            frame = pd.DataFrame(rows)
            st.dataframe(frame, hide_index=True, width="stretch")
            total = frame.groupby(["السوق", "العملة", "المجموعة"], as_index=False)[
                ["قيمة المراكز", "الخسارة المقدّرة عند الوقف"]].sum()
            st.dataframe(total, hide_index=True, width="stretch")
        st.caption("التقدير يفترض التنفيذ عند الوقف المحدد. الفجوات والتكاليف قد تغيّر الخسارة، وتُعرض كل عملة على حدة.")


def show_scan_explanation(options, batch, label, scope, diagnose):
    with st.expander("لماذا لم يظهر السهم؟"):
        symbol = st.selectbox("ابحث عن سهم لتفسير النتيجة", options, format_func=label,
                              key="scanner_explanation_symbol", index=None)
        if not symbol:
            return
        st.caption("ضمن الدفعة الحالية." if symbol in batch else "خارج الدفعة الحالية. يمكن فحصه هنا منفردًا.")
        st.caption("يقارن الفحص الفردي أحدث الشموع بالإعدادات الحالية، ويحفظ النتيجة في هذه الجلسة.")
        if st.button("افحص هذا السهم وحده"):
            with st.spinner("جارٍ فحص السهم…"):
                st.session_state.scanner_explanation = (scope, symbol, diagnose(symbol))
        saved = st.session_state.get("scanner_explanation")
        if saved and saved[:2] == (scope, symbol):
            for reason in saved[2]:
                st.write(f"- {reason}")
