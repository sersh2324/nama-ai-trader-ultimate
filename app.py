import json
import os
from datetime import datetime, timezone
from time import monotonic
import pandas as pd
import requests
import streamlit as st

from services.alpaca_data import alpaca_available, get_alpaca_history
from services.chart_analysis import (chart_scenario, last_chart_bar_closed, recent_chart_news,
                                     scenario_details, track_scenario)
from services.charts import price_chart
from services.chart_status import chart_status
from services import breakouts
from services.breakout_ui import (follow_action, show_card, show_chart_signal, show_event_log,
                                  show_spread, show_telegram_settings, tracked_opportunities)
from services import opportunity_flow as flow
from services import research_ui, scan_health, signal_ledger, signal_quality, signal_review_ui
from services import training_ui, usage, waiting_ui, workspace_growth_ui
from services.position_alerts_ui import show_position_alerts
from services.lightweight_chart import show_lightweight_chart
from services.live_prices import FEEDS, StockStream, merge_minutes
from services.opportunity_explanation import explain_opportunity
from services.opportunity_ui import show_opportunity
from services.indicators import add_indicators
from services.market_data import get_history, get_history_batch, get_fundamentals_news
from services.universe import discover
from services.scanner import analyze_symbol
from services.backtest import run_backtest
from services.risk_manager import position_size
from services.portfolio import (initialize, add_trade, get_trades, clear_trades,
                                add_alert, get_alerts, clear_alerts)
from services.symbols import SA, US, company_name
from strategies.rules import STRATEGIES
from services.news_engine import classify_headline
from services.workspace_ui import WORKSPACE_STYLE
from services import decision_tools, decision_ui, workspace_tools, workspace_tools_ui as workspace_tools_view
from services import monitoring
from services.monitoring_ui import account_owner, save_scenario, save_watch, show_saved_scenarios, watch_rows

VERSION = "1.20.0"
CHART_PROMPT = (
    "اشرح للمبتدئ بالعربية الاتجاه ومناطق الدعم والمقاومة والأخبار المعروضة إن وجدت. "
    "اعتمد حصراً على القيم الواردة. اذكر أن السيناريو مشروط بالإغلاق خارج النطاق. "
    "صف الخبر كمحفز محتمل، ولا تنسب إليه حركة السعر من دون دليل. لا تخترع أهدافاً أو أخباراً."
)
st.set_page_config(page_title="NAMA AI Trader", page_icon="📈", layout="wide",
                   initial_sidebar_state="collapsed")
initialize()
st.html(WORKSPACE_STYLE)
owner = account_owner()
usage.record(owner, "visit")

decision_frame = st.session_state.pop("open_decision_frame", None)
if decision_frame:
    st.session_state.chart_quick_interval = decision_frame
    st.query_params["chart_interval"] = decision_frame
    st.session_state.chart_historical = False
    st.session_state.chart_custom_period = False
    st.session_state.pop("chart_breakout", None)
opportunity_to_open = st.session_state.pop("open_breakout", None)
linked_id = st.query_params.get("opportunity")
if linked_id and owner:
    linked = workspace_tools.records(owner, "breakout").get(linked_id)
    if linked:
        stamp = st.query_params.get("event")
        item = linked["setup"]
        recorded = {event["at"] for event in flow.timeline(item, linked["events"])}
        opportunity_to_open = {**item, "focus_at": stamp if stamp in recorded else None}
    st.query_params.pop("opportunity", None)
    st.query_params.pop("event", None)
    if not linked:
        st.info("تعذّر فتح الفرصة المحفوظة لهذا الحساب.")
elif linked_id:
    st.info("سجّل الدخول بالحساب الذي حفظ الفرصة لعرض الرابط.")

preset = st.session_state.pop("open_opportunity_backtest", None)
if preset:
    st.session_state.workspace_tab = "المزيد"
    st.session_state.more_tab = "الاختبار التاريخي"
    st.session_state.market = "السعودي" if preset["symbol"].endswith(".SR") else "الأمريكي"
    st.session_state.bt_sym = preset["symbol"]
    st.session_state.bt_strategy = preset.get("strategy", breakouts.KEY)
    st.session_state.bt_interval = preset["interval"]
    st.session_state.bt_period = preset["period"]
    st.session_state.bt_compare = False
    st.session_state.bt_context = preset
if opportunity_to_open:
    st.session_state.chart_breakout = opportunity_to_open
    st.session_state.chart_historical = False
    st.session_state.chart_custom_period = False
restored_scan = st.session_state.pop("pending_scanner_settings", {})
st.session_state.update(restored_scan)
if st.session_state.pop("open_workspace_journal", False):
    st.session_state.workspace_tab = "متابعتي"
    st.session_state.follow_tab = "المحفظة"
requested_symbol = st.session_state.pop("open_watch_symbol", None)
watch_selection = (opportunity_to_open["symbol"] if opportunity_to_open else requested_symbol) if not preset else None
if watch_selection:
    st.session_state.workspace_tab = "الشارت"
    st.session_state.last_opened_watch_symbol = watch_selection
    st.session_state.market = "السعودي" if watch_selection.endswith(".SR") else "الأمريكي"

with st.container(key="nama_stock_picker"):
    market_column, directory_column = st.columns([2, 3], vertical_alignment="bottom")
market = market_column.radio("السوق", ["الأمريكي", "السعودي", "السوقان معًا"],
                            horizontal=True, key="market")
time_settings = st.sidebar.popover("إعدادات الفترة والفاصل للماسح والأدوات")
style = time_settings.selectbox("نمط التداول", ["مضاربة يومية", "سوينغ", "استثمار طويل الأجل"], index=1, key="scanner_style")
intervals, periods, period_default = {
    "مضاربة يومية": (["5m", "15m", "30m", "60m"], ["5d", "30d", "60d"], 1),
    "سوينغ": (["1h", "1d", "1wk"], ["6mo", "1y", "2y", "5y"], 2),
    "استثمار طويل الأجل": (["1d", "1wk", "1mo"], ["2y", "5y", "10y"], 1),
}[style]
interval_names = {
    "1m": "دقيقة واحدة", "5m": "5 دقائق", "15m": "15 دقيقة", "30m": "30 دقيقة", "60m": "ساعة",
    "1h": "ساعة", "1d": "يومي", "1wk": "أسبوعي", "1mo": "شهري",
}
interval = time_settings.selectbox("مدة الشمعة", intervals, index=1, format_func=interval_names.get,
                                   key="scanner_interval")
period = time_settings.selectbox("نطاق البيانات", periods, index=period_default, key="scanner_period")

with st.sidebar:
    st.header("إعدادات الماسح والاختبار")
    strategy_choice = st.selectbox("الاستراتيجية", ["auto"] + list(STRATEGIES),
        format_func=lambda x: "اختيار تلقائي" if x == "auto" else STRATEGIES[x], key="scanner_strategy")
    threshold = st.slider("حد جودة الإشارة", 50, 95, 70, 1, key="scanner_threshold")
    fee_pct = st.number_input("تكاليف الصفقة الإجمالية %", 0.0, 5.0, 0.15, 0.05)
    slippage_pct = st.number_input("الانزلاق السعري %", 0.0, 5.0, 0.10, 0.05)

@st.cache_resource
def stock_stream(feed):
    return StockStream(feed)


@st.cache_data(ttl=3600, show_spinner=False)
def load_universe(market_name):
    return discover(market_name)

with st.spinner('جارٍ تحميل دليل الأسهم...'):
    universe, discovery_warnings = load_universe(market)
def company_label(symbol):
    primary = universe.get(symbol, symbol)
    alias = company_name(symbol)
    if alias != symbol and alias != primary:
        if alias.startswith(primary + " — "):
            primary = alias
        else:
            primary = f"{primary} · {alias}"
    return f"{primary} ({symbol})"


options = sorted(universe)
popular = list(dict.fromkeys([*US, *SA]))
picker_options = [symbol for symbol in popular if symbol in universe]
picker_options.extend(symbol for symbol in options if symbol not in US and symbol not in SA)
with st.sidebar.expander("أسهم الماسح اليدوي وإضافة رموز"):
    selected = st.multiselect("أسهم الماسح اليدوي", picker_options,
                              format_func=company_label, max_selections=100)
    manual = st.text_input("إضافة رموز أخرى (افصل بينها بفاصلة)", "")
manual_symbols = []
for value in manual.split(','):
    symbol = value.strip().upper()
    if symbol.isascii() and symbol.isdigit() and len(symbol) in (4, 5) and market != "الأمريكي":
        symbol += ".SR"
    if symbol:
        manual_symbols.append(symbol)
symbols = list(dict.fromkeys(selected + manual_symbols))[:100]
saved_lookup = st.session_state.get("last_opened_watch_symbol")
if saved_lookup:
    saved_market = "السعودي" if saved_lookup.endswith(".SR") else "الأمريكي"
    if market not in (saved_market, "السوقان معًا"):
        saved_lookup = None
analysis_options = list(dict.fromkeys(picker_options + manual_symbols + (
    [saved_lookup] if saved_lookup else []
)))
if watch_selection:
    st.session_state.detail_sym = watch_selection
detail_symbol = directory_column.selectbox("بحث باسم الشركة أو الرمز", analysis_options,
                             format_func=company_label, key="detail_sym",
                             placeholder="ابحث عن سهم")
if discovery_warnings:
    with st.expander("حالة دليل الأسهم"):
        for warning in discovery_warnings:
            st.warning(warning)


legacy_tabs = {"الشارت والتحليل": "الشارت", "اكتشاف الفرص": "الفرص",
               "المراقبة": "متابعتي", "المحفظة": "متابعتي", "التنبيهات": "متابعتي",
               "لوحة السوق": "المزيد", "الاختبار التاريخي": "المزيد",
               "خطة الصفقة": "المزيد", "الأخبار والأساسيات": "المزيد"}
previous_tab = st.session_state.get("workspace_tab")
if previous_tab in legacy_tabs:
    next_tab = legacy_tabs[previous_tab]
    st.session_state.workspace_tab = next_tab
    if next_tab in ("متابعتي", "المزيد"):
        st.session_state["follow_tab" if next_tab == "متابعتي" else "more_tab"] = previous_tab

with st.container(key="nama_navigation"):
    home_tab, chart_tab, scanner_tab, follow_tab, more_tab = st.tabs(
        ["الرئيسية", "الشارت", "الفرص", "متابعتي", "المزيد"],
        key="workspace_tab", on_change="rerun",
    )
with follow_tab, st.container(key="nama_follow_navigation"):
    watch_tab, alerts_tab, portfolio_tab = st.tabs(
        ["المراقبة", "التنبيهات", "المحفظة"], key="follow_tab", on_change="rerun",
    )
with more_tab, st.container(key="nama_more_navigation"):
    market_tab, backtest_tab, plan_tab, news_tab = st.tabs(
        ["لوحة السوق", "الاختبار التاريخي", "خطة الصفقة", "الأخبار والأساسيات"],
        key="more_tab", on_change="rerun",
    )

watch = watch_rows(owner)
with home_tab:
    with st.container(key="nama_home_hero"):
        st.title("حلّل فرص السوق السعودي والأمريكي")
        st.write("ابدأ بمثال تدريبي، أو افتح الشارت لتحليل سهم من اختيارك.")
        if detail_symbol:
            st.write(f"**السهم المختار** · {company_label(detail_symbol)}")
        st.button("جرّب أول فرصة", type="primary", on_click=training_ui.start_first_opportunity, args=(owner,))
        with st.container(horizontal=True, gap="small", key="nama_home_actions"):
            st.button("افتح شارت السهم", disabled=not detail_symbol,
                      on_click=st.session_state.__setitem__, args=("workspace_tab", "الشارت"))
            st.button("اكتشف الفرص", on_click=st.session_state.__setitem__,
                      args=("workspace_tab", "الفرص"))
    if home_tab.open:
        if st.session_state.get("training_visible"):
            training_ui.show_first_opportunity(owner, from_home=True)
        signal_review_ui.show_updates(owner, watch, company_label)
    with st.container(horizontal=True, gap="medium", key="nama_home_links"):
        with st.container(border=True):
            st.subheader("متابعتي")
            st.write("أسهمك المحفوظة والتنبيهات وسجل الصفقات اليدوية.")
            st.button("افتح المتابعة", on_click=st.session_state.__setitem__,
                      args=("workspace_tab", "متابعتي"))
        with st.container(border=True):
            st.subheader("أدوات التحليل")
            st.write("لوحة السوق والاختبار التاريخي وخطة الصفقة.")
            st.button("افتح الأدوات", on_click=st.session_state.__setitem__,
                      args=("workspace_tab", "المزيد"))


with market_tab:
    st.subheader("لوحة السوق")
    st.write(f"السوق: **{market}** | نمط التداول: **{style}** | الإطار: **{interval}**")
    st.info("مصادر البيانات المجانية قد تكون متأخرة أو محدودة. لا تُعامل الأسعار على أنها لحظية ما لم يؤكد مزود البيانات ذلك.")
    market_metrics = st.columns(3)
    market_metrics[0].metric("الرموز المتاحة", f"{len(options):,}")
    market_metrics[1].metric("أسهم الماسح اليدوي", len(symbols))
    market_metrics[2].metric("السهم المختار", detail_symbol or "—")
    if (market_tab.open and more_tab.open):
        workspace_growth_ui.show_data_health(discovery_warnings)
        scan_health.show_saudi_sample()
        decision_ui.show_market_summary()
        decision_ui.show_grid(owner, list(dict.fromkeys([*popular, *analysis_options])), company_label)
        usage.show_admin(owner)

with scanner_tab:
    st.subheader('فرص السوق')
    st.caption('اختر طريقة الفحص واضغط «بدء فحص الفرص». تظهر النتائج أدناه.')
    st.info(f'السوق: {market} | الشركات المتاحة: {len(options)} | الإطار الزمني: {interval}')
    scan_mode = st.radio('طريقة الفحص', ['تلقائي — دون اختيار أسهم', 'يدوي — الأسهم المختارة'], horizontal=True, key='scan_mode')
    auto_scan = scan_mode.startswith('تلقائي')
    if auto_scan:
        scan_limit = st.select_slider('عدد الأسهم في دورة الفحص', options=[25,50,100,250,500,1000], value=25, key='scan_limit')
        scan_offset = st.number_input('بداية الدفعة — لفحص بقية الأسهم', min_value=0,
                                      max_value=max(0,len(options)-1), value=0, step=25, key=f"scan_offset-{market}")
        scan_symbols = options[int(scan_offset):int(scan_offset)+int(scan_limit)]
    else:
        scan_symbols = symbols
        st.caption(f'عدد الرموز المختارة يدويًا: {len(symbols)}. غيّرها من «أسهم الماسح اليدوي» في القائمة الجانبية.')
    st.write(f'**عدد الرموز التي سيحاول الماسح فحصها: {len(scan_symbols)}**')
    if not scan_symbols:
        st.error('لا توجد رموز للفحص. تحقق من تحميل دليل الشركات، أو أضف رمزًا يدويًا ثم اختر الوضع اليدوي.')
    if auto_scan and discovery_warnings:
        st.warning('قد تكون القائمة محدودة بسبب تعذر بعض مصادر دليل الشركات. راجع حالة دليل الأسهم أعلاه.')
    scan_settings = dict(scanner_style=style, scanner_interval=interval, scanner_period=period,
                         scanner_strategy=strategy_choice, scanner_threshold=threshold)
    filters = decision_ui.scanner_filter(owner, market, scan_settings)
    text_filter = research_ui.review_filter(market, interval)
    scan_key = (market, style, interval, period, strategy_choice, threshold, tuple(scan_symbols), text_filter, filters)

    def diagnose_symbol(symbol):
        now = pd.Timestamp.now(tz="UTC")
        frame = breakouts.completed_bars(get_history(symbol, period, interval), symbol, interval, now)
        quality = signal_quality.assess(symbol, interval, frame, now)
        if not quality.usable:
            return [quality.status]
        candidate = analyze_symbol(symbol, frame, style, strategy_choice)
        if not candidate:
            return ["لا تتوفر شموع كافية لتقييم قواعد الماسح لهذا الرمز والفاصل."]
        if text_filter:
            daily = frame if interval == "1d" else (
                get_history(symbol, "6mo", "1d") if text_filter.trend else pd.DataFrame())
            problem = research_ui.filter_exclusions(text_filter, frame, daily, symbol, now)
            if problem:
                return problem
        reasons = decision_ui.filter_exclusions(frame, candidate["score"], filters)
        if reasons:
            return reasons
        matches = [name for name, setup in (
            (breakouts.LABEL, breakouts.make_setup(frame, symbol, period, interval)),
            (breakouts.RETEST_LABEL, breakouts.make_retest(frame, symbol, period, interval)),
        ) if setup]
        if matches:
            return ["طابق " + " و".join(matches) + " على آخر شمعة مكتملة."]
        if candidate["score"] < threshold:
            return [f"الدرجة {candidate['score']} أقل من حد المرشحات ({threshold})، ولم تظهر فرصة اختراق أو إعادة اختبار."]
        return [f"طابق شروط المرشح التحليلي بدرجة {candidate['score']}، ولم تظهر فرصة اختراق أو إعادة اختبار."]

    if scanner_tab.open:
        workspace_growth_ui.show_rules(owner)
        signal_review_ui.show_scan_explanation(list(dict.fromkeys([*picker_options, *scan_symbols])),
                                               scan_symbols, company_label, (scan_key, filters), diagnose_symbol)

    def run_scan(batch_symbols, *, retry=False):
        rows, errors, snapshots, usable, evidence, health = [], [], {}, {}, [], {}
        stages = dict.fromkeys(batch_symbols, "missing")
        received = set()
        if retry:
            _, previous, old_errors, _, old_frames, old_health = st.session_state.scan_output
            retried = set(batch_symbols)
            rows = [row for row in previous if row["symbol"] not in retried]
            errors = [message for message in old_errors if message.split(":", 1)[0] not in retried]
            snapshots = {symbol: frame for symbol, frame in old_frames.items() if symbol not in retried}
            health = dict(old_health)
            stages = {**st.session_state.scan_diagnostics[1], **stages}
            received = st.session_state.scan_diagnostics[2] - retried
        usage.record(owner, "scanner")
        st.session_state.scan_started_at = scan_started = pd.Timestamp.now(tz="UTC")
        bar = st.progress(0)
        progress_text = st.empty()
        for start in range(0, len(batch_symbols), 15):
            batch = batch_symbols[start:start+15]
            done = min(start + len(batch), len(batch_symbols))
            progress_text.caption(f"جارٍ فحص {done} من {len(batch_symbols)} رمزًا")
            histories,batch_errors=get_history_batch(batch,period,interval)
            errors.extend(batch_errors)
            daily = histories if interval == "1d" else {}
            if text_filter and text_filter.trend and interval != "1d":
                daily, daily_errors = get_history_batch(batch, "6mo", "1d")
                errors.extend(daily_errors)
            batch_observed_at = pd.Timestamp.now(tz="UTC")
            for sym in batch:
                try:
                    raw = histories.get(sym, pd.DataFrame())
                    if not raw.empty:
                        received.add(sym)
                    closed = breakouts.completed_bars(raw, sym, interval, scan_started)
                    quality = signal_quality.assess(sym, interval, closed, scan_started)
                    health[sym] = quality.status
                    stages[sym] = scan_health.stage_for(closed, quality, has_history=not raw.empty)
                    if not quality.usable:
                        continue
                    usable[sym] = closed
                    if text_filter and text_filter.trend:
                        daily_raw = daily.get(sym, pd.DataFrame())
                        daily_frame = breakouts.completed_bars(daily_raw, sym, "1d", scan_started)
                        daily_quality = signal_quality.assess(sym, "1d", daily_frame, scan_started)
                        if not daily_quality.usable:
                            stages[sym] = scan_health.stage_for(daily_frame, daily_quality, has_history=not daily_raw.empty)
                            health[sym] = f"فلتر الاتجاه اليومي · {daily_quality.status}"
                            continue
                    if text_filter and not research_ui.shows_match(
                            text_filter, closed, daily.get(sym, pd.DataFrame()), sym, scan_started):
                        continue
                    result = analyze_symbol(sym, closed, style, strategy_choice)
                    if result:
                        snapshots[sym] = result.pop('frame').tail(80).copy()
                        result['company']=universe.get(sym,company_name(sym))
                        rows.append(result)
                        if decision_ui.filter_matches(closed, result["score"], filters):
                            for find in (breakouts.make_setup, breakouts.make_retest):
                                item = find(closed, sym, period, interval)
                                if item:
                                    stages[sym] = "match"
                                    item["rule_version"] = signal_ledger.RULE_VERSION
                                    evidence.extend(signal_ledger.observations(item, [], closed, batch_observed_at))
                            if result["score"] >= threshold and result["signal"] != "لا توجد إشارة":
                                stages[sym] = "match"
                        if result['score'] >= threshold:
                            add_alert(sym,result['score'],result['signal'],result['strategy'],'؛ '.join(result['reasons']))
                    elif sym in histories:
                        stages[sym] = "error"
                        health[sym] = "سجل الأسعار أقصر من الفترة اللازمة للتحليل."
                        errors.append(f'{sym}: insufficient history')
                except Exception as exc:
                    stages[sym] = "error"
                    health[sym] = "تعذّر تقييم الرمز أثناء الفحص."
                    errors.append(f'{sym}: {str(exc)[:120]}')
            bar.progress(done / len(batch_symbols))
        bar.empty()
        progress_text.empty()
        rows.sort(key=lambda r:r['score'],reverse=True)
        st.session_state.scan_output = (scan_key, rows, errors, pd.Timestamp.now(tz='Asia/Riyadh').strftime('%Y-%m-%d %H:%M'), snapshots, health)
        st.session_state.scan_diagnostics = scan_key, stages, received
        scanned_at = pd.Timestamp.now(tz="UTC")
        workspace_growth_ui.record_scan(stages, interval, scanned_at)
        evidence.extend(signal_ledger.reassess(signal_ledger.recent(owner), usable, interval, scanned_at))
        signal_ledger.save(owner, evidence)
        markets_scanned = decision_ui.MARKETS if market == "السوقان معًا" else (market,)
        decision_ui.register_scan(snapshots, interval, period, st.session_state.scan_started_at,
                                  scan_symbols, markets_scanned)

    if st.button('🔎 بدء فحص الفرص', type='primary', disabled=not scan_symbols):
        run_scan(scan_symbols)
    scan_output = st.session_state.get("scan_output")
    scan_completed = scan_output is not None and len(scan_output) == 6 and scan_output[0] == scan_key
    results = []
    if scan_completed:
        _, results, errors, scan_time, snapshots, health = scan_output
        st.caption(f"آخر فحص {scan_time} بتوقيت الرياض · Yahoo Finance")
        diagnostics = st.session_state.get("scan_diagnostics")
        if diagnostics and diagnostics[0] == scan_key:
            stages = diagnostics[1]
            scan_health.show_summary(stages, health, diagnostics[2])
            failed = [symbol for symbol in scan_symbols if stages[symbol] not in scan_health.READY]
            if failed and st.button(f"إعادة فحص المتعذّر ({len(failed)})"):
                run_scan(failed, retry=True)
                st.rerun()
        elif health:
            with st.expander("حالة البيانات حسب السوق"):
                st.dataframe([{"السوق": "السعودي" if sym.endswith(".SR") else "الأمريكي",
                               "الرمز": sym, "البيانات": status} for sym, status in health.items()],
                             hide_index=True, width="stretch")
        if errors:
            with st.expander(f'ملاحظات الفحص ({len(errors)})'):
                st.write('\n'.join(errors[:200]))
    if results:
        now = st.session_state.get("scan_started_at", pd.Timestamp.now(tz="UTC"))
        complete = {symbol: breakouts.completed_bars(snapshot, symbol, interval, now)
                    for symbol, snapshot in snapshots.items()}
        checked_at = pd.Timestamp.now(tz="UTC")
        current_symbols = {symbol for symbol, frame in complete.items()
                           if signal_quality.assess(symbol, interval, frame, checked_at).usable}
        if len(current_symbols) < len(complete):
            st.info("تقادم سعر بعض نتائج الفحص السابق. أعد الفحص لإظهار الفرص التي تتوفر لها شموع حديثة.")
        eligible = [row for row in results if row["symbol"] in current_symbols
                    and decision_ui.filter_matches(complete[row["symbol"]], row["score"], filters)]
        tracked = tracked_opportunities(owner)
        entries = {}
        for row in eligible:
            symbol = row["symbol"]
            frame = complete[symbol]
            for rule, find in ((breakouts.KEY, breakouts.make_setup), (breakouts.RETEST, breakouts.make_retest)):
                item = find(frame, symbol, period, interval)
                if item:
                    item["rule_version"] = signal_ledger.RULE_VERSION
                    key = flow.tracking_key(item)
                    entries[rule, symbol, item["anchor"]] = (
                        flow.current_state(item, tracked.get(key, (None, []))[1]), item, row, frame)
            if row["score"] >= threshold and row["signal"] != "لا توجد إشارة":
                entries["scanner", symbol, ""] = ("مرشح تحليلي", None, row, snapshots[symbol])
        scanned = current_symbols
        for item, events in tracked.values():
            symbol = item["symbol"]
            if symbol in scanned and item["interval"] == interval and not item.get("feed"):
                rule = item.get("strategy", breakouts.KEY)
                entries[rule, symbol, item["anchor"]] = (
                    flow.current_state(item, events), item, None, complete[symbol])

        if entries:
            st.subheader("نتائج الفرص")
            state_filter = st.selectbox("حالة الفرصة", ["الكل", breakouts.ENTRY, breakouts.OPEN,
                                       breakouts.CANCEL, breakouts.EXIT, breakouts.STOP,
                                       breakouts.TARGET, breakouts.EXPIRED, "مرشح تحليلي"])
            rule_filter = st.selectbox("نوع الفرصة", ["الكل", *breakouts.STRATEGIES.values(), "المرشح التحليلي"])
            rank = {breakouts.ENTRY: 0, breakouts.OPEN: 1, "مرشح تحليلي": 2}
            filtered = sorted(
                (key for key, (state, _, _, _) in entries.items()
                 if state_filter in ("الكل", state)
                 and rule_filter in ("الكل", breakouts.STRATEGIES.get(key[0], "المرشح التحليلي"))),
                key=lambda key: (rank.get(entries[key][0], 3), key[1], key[0], key[2]),
            )
            if filtered:
                chosen = st.selectbox(
                    "اختر فرصة لعرض تفاصيلها", filtered,
                    format_func=lambda key: f"{company_label(key[1])} · {entries[key][0]} · "
                    f"{breakouts.STRATEGIES.get(key[0], 'المرشح التحليلي')}",
                )
                state, item, row, frame = entries[chosen]
                if item:
                    st.caption(f"آخر شمعة مكتملة في الفحص · {frame.index[-1]}" if not frame.empty else
                               "لا توجد شمعة مكتملة جديدة في هذه الدفعة.")
                    show_card(item, frame, owner)
                else:
                    st.caption("مرشح من قواعد الماسح؛ راجع بطاقة السهم لمعرفة شرط التأكيد.")
                    show_opportunity(row, frame, period, interval)
                    st.button("اختبر هذه الفرصة", key="backtest_analytical_candidate",
                              on_click=st.session_state.__setitem__, args=("open_opportunity_backtest", {
                                  "symbol": row["symbol"], "strategy": row["strategy_key"],
                                  "period": period, "interval": interval, "anchor": str(frame.index[-1]),
                              }))
                with st.expander("مقارنة الفرص"):
                    st.dataframe([
                        {"السهم": key[1], "الحالة": entries[key][0],
                         "الطريقة": breakouts.STRATEGIES.get(key[0], "المرشح التحليلي"),
                         "سبب الظهور": flow.explain_state(entries[key][1], entries[key][0])
                         if entries[key][1] else "؛ ".join(entries[key][2]["reasons"]),
                         "آخر شمعة": str(entries[key][3].index[-1]) if not entries[key][3].empty else "—"}
                        for key in filtered
                    ], hide_index=True, width="stretch")
            else:
                st.info("لا توجد نتائج لهذه الحالة والطريقة. اختر «الكل» لعرض كل الفرص المتاحة.")
        else:
            st.info("اكتمل الفحص دون فرص تحقق الشروط أو حد التقييم الحالي.")
        with st.expander("كل نتائج الفحص"):
            table = pd.DataFrame([{k: v for k, v in r.items() if k not in ("reasons", "strategy_key")}
                                  for r in results])
            st.dataframe(table, width="stretch", hide_index=True)
            st.download_button("تنزيل النتائج CSV", table.to_csv(index=False).encode("utf-8-sig"),
                               "nama_scan_results.csv", "text/csv")

    elif not scan_completed:
        st.info("لم يتم الفحص بعد.")

    if scanner_tab.open:
        decision_ui.show_today(tracked_opportunities(owner))


def remember_chart_option(widget, parameter):
    st.query_params[parameter] = st.session_state[widget]


with chart_tab:
    if not detail_symbol:
        st.info("اختر السوق ثم ابحث عن السهم لعرض الشارت.")
    else:
        st.subheader(company_label(detail_symbol))
        simple = st.toggle("عرض مبسّط للجوال", key="chart_simple")
        selected_breakout = st.session_state.get("chart_breakout")
        breakout = (selected_breakout if selected_breakout and
                    selected_breakout["symbol"] == detail_symbol else None)
        if breakout:
            method = ("إعادة اختبار المقاومة" if breakout.get("strategy") == breakouts.RETEST
                      else "اختراق المقاومة")
            setup_source = f"Alpaca · {breakout['feed'].upper()}" if breakout.get("feed") else "Yahoo Finance"
            st.info(f"مستويات فرصة {method} · {breakout['interval']} · {setup_source}")
            st.button("إغلاق عرض الفرصة", on_click=lambda: st.session_state.pop("chart_breakout", None))
        quick_periods = {"1m": "7d", "5m": "30d", "15m": "30d", "1h": "60d", "1d": "2y", "1wk": "5y"}
        quick_labels = {"1m": "1 د", "5m": "5 د", "15m": "15 د", "1h": "ساعة", "1d": "يوم", "1wk": "أسبوع"}
        saved_interval = st.session_state.setdefault(
            "initial_chart_interval", st.query_params.get("chart_interval", "1d"))
        quick_interval = st.radio("فاصل الشارت", list(quick_periods), horizontal=True,
                                  index=list(quick_periods).index(saved_interval) if saved_interval in quick_periods else 4,
                                  format_func=quick_labels.get, key="chart_quick_interval", disabled=bool(breakout),
                                  on_change=remember_chart_option, args=("chart_quick_interval", "chart_interval"))
        chart_period, chart_interval = quick_periods[quick_interval], quick_interval
        if breakout:
            chart_period, chart_interval = breakout["period"], breakout["interval"]
        supports_alpaca = alpaca_available(detail_symbol)
        can_refresh_live = not breakout and supports_alpaca
        with st.container(horizontal=True, gap="small"):
            controls = st.popover("المؤشرات والرسم")
            history_controls = st.popover("الفترة والتاريخ")
        custom_period = history_controls.checkbox("استخدم إعدادات الفترة المتقدمة", disabled=bool(breakout),
                                                  key="chart_custom_period")
        if custom_period:
            chart_period, chart_interval = period, interval
        ema = controls.checkbox("المتوسطات EMA", value=False, key="chart_ema")
        bands = controls.checkbox("نطاقات بولينجر", key="chart_bands")
        panel = controls.selectbox("مؤشر إضافي", [None, "RSI", "MACD"],
                                      format_func=lambda value: value or "بدون")
        chart_type = controls.selectbox("نوع الشارت", ["شموع", "خط", "أعمدة سعرية"])
        fit_levels = controls.checkbox("ضم جميع مستويات السيناريو إلى مقياس السعر")
        live = (controls.checkbox("تحديث كل 30 ثانية", value=True, key="chart_live")
                if can_refresh_live else controls.checkbox("متابعة الأسعار كل دقيقتين", value=False))
        show_calendar = history_controls.checkbox("تقويم الأحداث على الشارت")
        historical = history_controls.toggle("اختيار تاريخ البداية والنهاية", key="chart_historical", disabled=bool(breakout))
        expected_feed = os.getenv("NAMA_ALPACA_FEED", "iex").strip().lower()
        stream_supported = can_refresh_live and chart_interval == "1m" and expected_feed in FEEDS
        stream_enabled = stream_supported and not historical and chart_tab.open
        if stream_enabled:
            stream_enabled = st.toggle("بث شمعة الدقيقة", value=True,
                                       help="تُعرض الصفقات الواردة من Alpaca نحو مرة في الثانية.")
        poll_interval = "1s" if stream_enabled else (
            ("30s" if can_refresh_live else "120s") if live and not historical and chart_tab.open else None
        )
        overlays = []
        if ema:
            overlays.extend([("EMA20", "#e7ae55"), ("EMA50", "#6299ed"), ("EMA200", "#ac84ee")])
        if bands:
            overlays.extend([("BB_Upper", "#8e9caf"), ("BB_Lower", "#8e9caf")])

        saved_levels = workspace_tools_view.items(owner, "level")
        events = workspace_tools_view.company_events(detail_symbol) if show_calendar and chart_tab.open else None

        @st.fragment(run_every=poll_interval)
        def show_stock_chart():
            detail_key = (detail_symbol, chart_period, chart_interval, bool(breakout), breakout.get("feed") if breakout else None)
            refresh = st.session_state.pop("chart_refresh_requested", False)
            analyze = st.session_state.pop("chart_analysis_requested", False)
            detail = st.session_state.get("detail")
            fetched_at = st.session_state.get("chart_fetched_at", 0)
            poll_due = poll_interval and monotonic() - fetched_at >= (29 if can_refresh_live else 119)
            if refresh or not detail or detail[0] != detail_key or poll_due:
                with st.spinner("جارٍ جلب أسعار السهم..."):
                    alpaca_status = None
                    if breakout and breakout.get("feed"):
                        feed = breakout["feed"]
                        raw = monitoring.load_prices(breakout)
                    else:
                        raw, feed = ((pd.DataFrame(), None) if breakout else
                                     get_alpaca_history(detail_symbol, chart_period, chart_interval))
                        alpaca_status = raw.attrs.get("alpaca_status")
                        if raw.empty:
                            raw = get_history(detail_symbol, chart_period, chart_interval)
                    stale = raw.empty and detail and detail[0] == detail_key and not detail[1].empty
                    if not stale:
                        detail = (detail_key, add_indicators(raw), feed)
                        st.session_state.detail = detail
                        st.session_state.chart_received_at = datetime.now(timezone.utc)
                    st.session_state.chart_stale = bool(stale)
                    st.session_state.chart_fetched_at = monotonic()
                    st.session_state.chart_alpaca_status = alpaca_status

            _, frame, feed = detail
            alpaca_status = st.session_state.get("chart_alpaca_status")
            if frame.empty:
                if chart_tab.open and not historical:
                    workspace_growth_ui.record_chart(
                        detail_symbol, "Alpaca ثم Yahoo Finance" if can_refresh_live else "Yahoo Finance",
                        alpaca_status or "لم تتوفر أسعار", None, None, pd.Timestamp.now(tz="UTC"))
                st.info("لم تتوفر أسعار لهذا الرمز والفاصل. جرّب فاصلًا آخر أو حدّث البيانات.")
                if alpaca_status:
                    st.caption(alpaca_status)
                st.button("تحديث الأسعار", on_click=st.session_state.__setitem__,
                          args=("chart_refresh_requested", True))
                return

            currency = "SAR" if detail_symbol.endswith(".SR") else "USD"
            source = f"Alpaca · {feed.upper()}" if feed else "Yahoo Finance · قد تتأخر البيانات"
            analysis_frame = frame
            display_frame = frame
            stream_revision = None
            live_caption = None
            status, latest_trade = None, None
            if not historical and chart_interval == "1m":
                if stream_enabled and feed == expected_feed:
                    status, records, latest_trade = stock_stream(feed).read(detail_symbol)
                    now = pd.Timestamp.now(tz="UTC")
                    if records:
                        render_key = (detail_key, st.session_state.chart_fetched_at,
                                      now.floor("min"), records)
                        cached = st.session_state.get("live_chart_frame")
                        if cached and cached[0] == render_key:
                            display_frame = cached[1]
                        else:
                            display_frame = add_indicators(merge_minutes(frame, records, now))
                            st.session_state.live_chart_frame = (render_key, display_frame)
                    forming = any(start == now.floor("min") and not official
                                  for start, *_, official in records)
                    freshness = "بانتظار صفقة جديدة"
                    if latest_trade is not None:
                        trade_label = latest_trade.tz_convert("America/New_York").strftime("%m-%d %H:%M:%S")
                        freshness = f"آخر صفقة {trade_label} بتوقيت نيويورك"
                        if now - latest_trade > pd.Timedelta(seconds=90):
                            freshness += " · لم تصل صفقة حديثة"
                    phase = "شمعة قيد التكوّن" if forming else "تبدأ الشمعة التالية عند وصول أول صفقة"
                    coverage = "بورصة IEX فقط" if feed == "iex" else "تغذية SIP"
                    live_caption = f"بث الدقيقة · {status} · {coverage} · {freshness} · {phase}"
                    stream_revision = str(display_frame.index[-1])
                elif not stream_supported:
                    live_caption = "البث اللحظي غير متاح لهذا السهم. يظهر آخر سجل متاح من مصدر السعر."
                elif stream_enabled:
                    connection, _, _ = stock_stream(expected_feed).read(detail_symbol)
                    live_caption = (f"اتصال بث الدقيقة · {connection} · "
                                    "تظهر تحديثات البث عند توفر سجل مطابق لتغذية Alpaca.")
            date_range = None
            if historical:
                dates = frame.index.date
                date_range = st.date_input(
                    "نطاق تاريخ الشارت ضمن البيانات المحمّلة", (dates[0], dates[-1]),
                    min_value=dates[0], max_value=dates[-1], key=f"chart_dates_{detail_key}",
                )
                if len(date_range) != 2:
                    st.info("اختر تاريخ البداية والنهاية.")
                    return
                analysis_frame = frame.loc[dates <= date_range[1]]
                display_frame = frame.loc[(dates >= date_range[0]) & (dates <= date_range[1])]
                if display_frame.empty:
                    st.info("لا توجد شموع ضمن هذا النطاق.")
                    return
            focused = breakout.get("focus_at") if breakout else None
            if focused:
                window = flow.chart_window(display_frame, focused)
                if window.empty:
                    st.warning("شمعة الحدث خارج السجل المتاح من المزوّد.")
                else:
                    display_frame = window
                    st.caption(f"عرض شمعة من سجل القرار · {focused}")
                if st.button("العودة إلى عرض الفرصة"):
                    st.session_state.chart_breakout = {**breakout, "focus_at": None}
                    st.rerun(scope="app")
            last = display_frame.iloc[-1]
            previous = display_frame["Close"].iloc[-2] if len(display_frame) > 1 else None
            change = f"{(last['Close'] / previous - 1):+.2%}" if previous else None
            now = pd.Timestamp.now(tz="UTC")
            market_zone = "Asia/Riyadh" if currency == "SAR" else "America/New_York"
            bar_start = pd.Timestamp(analysis_frame.index[-1])
            shown_start = pd.Timestamp(display_frame.index[-1])
            if bar_start.tz is None:
                bar_start = bar_start.tz_localize(market_zone)
            if shown_start.tz is None:
                shown_start = shown_start.tz_localize(market_zone)
            quality = chart_status(currency, now, historical=historical,
                                   stale=st.session_state.chart_stale, feed=feed,
                                   connection=status, last_trade=latest_trade)
            received_at = st.session_state.get("chart_received_at")
            received_label = (pd.Timestamp(received_at).tz_convert("Asia/Riyadh").strftime("%Y-%m-%d %H:%M:%S")
                              if received_at else "غير مسجل")
            shown_at = shown_start.tz_convert("Asia/Riyadh").strftime("%Y-%m-%d %H:%M")
            completed = breakouts.completed_bars(analysis_frame, detail_symbol, chart_interval, now)
            data_quality = signal_quality.assess(detail_symbol, chart_interval, completed, now, feed=feed,
                                                 stale=st.session_state.chart_stale,
                                                 live_trade=quality == "لحظي · صفقة حديثة")
            if chart_tab.open and not historical and not focused:
                workspace_growth_ui.record_chart(detail_symbol, source, live_caption or quality,
                                                 received_at, shown_start, now)
            with st.container(border=True, key="price_data_card"):
                price, data = st.columns([1, 2], vertical_alignment="center")
                price.metric("إغلاق آخر شمعة معروضة" if historical or focused else "آخر سعر داخل الشمعة",
                             f"{last['Close']:,.2f} {currency}", change,
                             help="التغيّر مقارنة بإغلاق الشمعة السابقة على نفس الفاصل.")
                data.write(f"**{quality}**")
                data.caption(f"{source} · الفاصل {interval_names[chart_interval]} · بداية الشمعة {shown_at} بتوقيت الرياض")
                if not historical and not focused and not data_quality.usable:
                    data.caption(data_quality.status)
                if live_caption and stream_supported:
                    data.caption(live_caption)
                with st.expander("تفاصيل مصدر السعر"):
                    st.caption(f"آخر جلب ناجح {received_label} بتوقيت الرياض")
                    if alpaca_status:
                        st.caption(alpaca_status)
                    if live_caption and not stream_supported:
                        st.caption(live_caption)
                    if chart_interval.endswith("m") and not historical and not focused:
                        age = max(0, int((now - shown_start).total_seconds() // 60))
                        st.caption(f"مضى {age} دقيقة منذ بداية الشمعة المعروضة.")
            analysis_key = (detail_key, feed, date_range)
            last_closed = (len(completed) == len(analysis_frame) if chart_interval in breakouts.CALENDAR_INTERVALS
                           else last_chart_bar_closed(bar_start, chart_interval, now))
            setup_for_chart = breakout
            signal_events = []
            if not breakout:
                with st.container(horizontal=True, gap="small", key="chart_rule_controls"):
                    method = st.selectbox("طريقة تحليل الشارت", list(breakouts.STRATEGIES),
                                          format_func=breakouts.STRATEGIES.get, key="chart_rule")
                    run_rules = st.button("حلّل الشارت", type="primary", disabled=not historical and not data_quality.usable)
                signal_key = (analysis_key, method)
                rule_result = st.session_state.get("chart_rule_result")
                if run_rules:
                    closed = breakouts.completed_bars(analysis_frame, detail_symbol, chart_interval, now)
                    find_setup = breakouts.make_retest if method == breakouts.RETEST else breakouts.make_setup
                    setup_for_chart = find_setup(closed, detail_symbol, chart_period, chart_interval)
                    if setup_for_chart:
                        setup_for_chart["feed"] = feed
                        setup_for_chart["rule_version"] = signal_ledger.RULE_VERSION
                        if not historical:
                            signal_ledger.save(owner, signal_ledger.observations(setup_for_chart, [], closed, now))
                    st.session_state.chart_rule_result = (signal_key, setup_for_chart)
                elif rule_result and rule_result[0] == signal_key:
                    setup_for_chart = rule_result[1]
                rule_result = st.session_state.get("chart_rule_result")
                if rule_result and rule_result[0] == signal_key and setup_for_chart is None:
                    st.info("لا توجد فرصة مطابقة على آخر شمعة مكتملة وفق القاعدة المختارة.")
                    closed = breakouts.completed_bars(analysis_frame, detail_symbol, chart_interval, now)
                    reference = breakouts.setup_levels(closed)
                    if reference and method == breakouts.KEY and not historical:
                        st.caption(f"راقب إغلاق شمعة فوق {reference['trigger']:,.4f}.")
                        st.button("تابع مستوى التأكيد", key="watch_rule_level", on_click=st.session_state.__setitem__,
                                  args=("chart_rule_level", (detail_symbol, chart_interval, reference["trigger"])))
                    elif method == breakouts.RETEST:
                        st.caption("يلزم اختراق سابق ثم عودة إلى المقاومة وإغلاق فوقها داخل نطاق الدخول.")
                    st.button("ابحث عن فرص أخرى", on_click=st.session_state.__setitem__,
                              args=("workspace_tab", "الفرص"))
            if setup_for_chart:
                closed = breakouts.completed_bars(analysis_frame, detail_symbol, chart_interval, now)
                signal_events = breakouts.initial_events(setup_for_chart)
                warning = data_quality.status if not data_quality.usable and not historical and not focused else None
                if warning is None:
                    signal_events, warning = breakouts.follow(setup_for_chart, closed, signal_events)
                quote = (float(last["Close"]), source, shown_at) if (
                    not historical and not focused and data_quality.usable) else None
                show_chart_signal(setup_for_chart, signal_events, warning, quote=quote)
                state = flow.current_state(setup_for_chart, signal_events)
                if not historical and not focused and state in (breakouts.OPEN, breakouts.ENTRY):
                    quote_feed = (feed or expected_feed) if supports_alpaca else None
                    show_spread(setup_for_chart, quote_feed, data_quality.market_open)
                    if data_quality.usable:
                        waiting_ui.capture(owner, setup_for_chart, state, location="chart")
                if st.button("اختبر هذه الفرصة", key="backtest_chart_opportunity"):
                    st.session_state.open_opportunity_backtest = setup_for_chart
                    st.rerun(scope="app")
                if not historical and data_quality.usable:
                    follow_action(setup_for_chart, owner, key_prefix="chart", events=signal_events)
            chart_mount = st.container()
            if analyze:
                scenario = chart_scenario(analysis_frame, last_bar_closed=last_closed)
                if scenario is None:
                    st.info("يلزم 50 شمعة سابقة على الأقل ونطاق سعري صالح لرسم السيناريو.")
                    st.session_state.pop("chart_analysis", None)
                else:
                    _, articles = get_fundamentals_news(detail_symbol)
                    cutoff = datetime.now(timezone.utc)
                    if historical:
                        cutoff = min(bar_start, cutoff)
                    scenario = scenario_details(scenario, analysis_frame, recent_chart_news(articles, cutoff))
                    facts = dict(scenario, symbol=detail_symbol, interval=chart_interval, currency=currency)
                    try:
                        with st.spinner("جارٍ شرح الاتجاه والمستويات..."):
                            explanation = explain_opportunity(json.dumps(facts, ensure_ascii=False),
                                                              prompt=CHART_PROMPT)
                    except (requests.RequestException, KeyError, TypeError, IndexError, ValueError):
                        explanation = None
                    st.session_state.chart_analysis = (analysis_key, scenario, explanation)

            saved = st.session_state.get("chart_analysis")
            scenario, explanation = saved[1:] if saved and saved[0] == analysis_key else (None, None)
            zones = scenario["zones"] if scenario else None
            direction = None
            tracking = None
            chart_levels = []
            if scenario:
                preferred = "هبوط" if scenario["trend"] == "هابط" else "صعود"
                direction_key = f"setup_{analysis_key}"
                direction = st.session_state.get(direction_key, preferred)
                setup = scenario["setups"][direction]
                tracking = track_scenario(scenario, direction, analysis_frame, last_bar_closed=last_closed)
                chart_levels = [("التأكيد", setup["trigger"], "#F4D28B"),
                                ("الإلغاء", setup["invalidation"], "#FF8E9D")]
                chart_levels.extend((f"الهدف {index}", target, "#64E4B5")
                                    for index, target in enumerate(setup["targets"], 1))
            if setup_for_chart:
                chart_levels = [(label, setup_for_chart["levels"][key], color)
                                for key, label, color in breakouts.COLORS]
            chart_levels.extend(
                (item["mode"], item["price"], "#76B2FF") for item in saved_levels.values()
                if item["symbol"] == detail_symbol and item["interval"] == chart_interval
                and not item["disabled"] and item["result"] is None
            )
            if simple:
                summary = scenario
                if summary is None:
                    base_summary = chart_scenario(analysis_frame, last_bar_closed=last_closed)
                    if base_summary:
                        summary = scenario_details(base_summary, analysis_frame, [])
                with st.container(border=True):
                    st.markdown("**ملخّص السهم**")
                    st.write(f"الاتجاه {summary['trend']}" if summary else "الشموع المكتملة لا تكفي لتحديد الاتجاه.")
                    summary_direction = direction
                    if summary and summary_direction is None:
                        summary_direction = "هبوط" if summary["trend"] == "هابط" else "صعود"
                    setup_for_summary = setup_for_chart["levels"] if setup_for_chart else (
                        summary["setups"][summary_direction] if summary else None)
                    if setup_for_summary and not setup_for_chart:
                        down = not setup_for_chart and summary_direction == "هبوط"
                        st.write(f"ننتظر إغلاقًا {'تحت' if down else 'فوق'} {setup_for_summary['trigger']:,.4f}.")
                        st.write(f"تُلغى الفكرة بإغلاق {'فوق' if down else 'تحت'} {setup_for_summary['invalidation']:,.4f}.")
            with st.container(horizontal=True, gap="small"):
                chart_tools = st.popover("أدوات الشارت")
                if st.button("إعادة ضبط الشارت"):
                    st.session_state.chart_view_revision = st.session_state.get("chart_view_revision", 0) + 1
            viewport_bars = chart_tools.selectbox("الشموع في العرض", [30, 60, 120], index=1,
                                                 disabled=historical,
                                                 help="يُضبط نطاق السعر على هذه الشموع عند فتح العرض أو إعادة ضبطه.")
            chart_tool = chart_tools.selectbox("أداة الشارت", ["تحريك", "تكبير منطقة", "رسم خط"],
                                               key="workspace_chart_tool")
            interaction = {"تحريك": "pan", "تكبير منطقة": "zoom", "رسم خط": "drawline"}[chart_tool]
            if stream_enabled:
                follow_latest = chart_tools.checkbox("متابعة آخر شمعة تلقائيًا", value=True)
            else:
                follow_latest = False
            view_key = (analysis_key, viewport_bars, fit_levels, chart_type, panel, tuple(overlays),
                        simple, focused, stream_revision if follow_latest else None,
                        st.session_state.get("chart_view_revision", 0))
            engines = ["الحالي (Plotly)", "الخفيف (TradingView)"]
            saved_engine = st.session_state.setdefault(
                "initial_chart_engine", st.query_params.get("chart_engine", engines[0]))
            engine = chart_tools.radio("عارض الشارت", engines,
                                      index=engines.index(saved_engine) if saved_engine in engines else 0,
                                      key="workspace_chart_engine", on_change=remember_chart_option,
                                      args=("workspace_chart_engine", "chart_engine"))
            lightweight = (simple or (engine == "الخفيف (TradingView)" and chart_type == "شموع"
                                      and interaction == "pan" and not fit_levels))
            picked = None
            if lightweight:
                component_view = (analysis_key, viewport_bars, panel, overlays, chart_levels, events,
                                  simple, focused, st.session_state.get("chart_view_revision", 0))
                with chart_mount:
                    picked = show_lightweight_chart(
                        display_frame, market_zone=market_zone, currency=currency,
                        overlays=overlays, levels=chart_levels, panel=panel, events=events or (),
                        signal_events=signal_events,
                        title=f"شارت {detail_symbol} · {interval_names[chart_interval]}",
                        view_key=str(component_view), viewport_bars=viewport_bars,
                        follow_latest=follow_latest and not focused, full_range=historical or bool(focused),
                        level_scope=None if historical or focused else f"{detail_symbol}:{chart_interval}",
                    )
            else:
                if engine == "الخفيف (TradingView)":
                    st.caption("يُعرض الشارت الحالي لدعم أداة الرسم أو نوع الرسم أو ضبط المقياس المختار.")
                figure = price_chart(display_frame, overlays, currency, zones=zones, panel=panel,
                                     view_key=str(view_key), chart_type=chart_type,
                                     scenario_levels=chart_levels, full_range=historical or bool(focused),
                                     workspace_interval=chart_interval, viewport_bars=viewport_bars,
                                     fit_levels=fit_levels, interaction=interaction)
                for day, _ in events or ():
                    calendar_index = display_frame.index
                    local = calendar_index.tz_convert(market_zone) if calendar_index.tz else calendar_index
                    stamps = calendar_index[local.strftime("%Y-%m-%d") == day]
                    if len(stamps):
                        figure.add_vline(x=stamps[0], line_dash="dot", line_color="#E8B969", row=1, col=1)
                for record in signal_events:
                    stamp = pd.Timestamp(record["at"])
                    if stamp in display_frame.index:
                        _, _, color = breakouts.marker_style(record["kind"])
                        figure.add_annotation(x=stamp, y=record["close"], text=record["kind"],
                                              showarrow=True, arrowcolor=color, font=dict(color=color),
                                              bgcolor="#101922", row=1, col=1)
                chart_mount.plotly_chart(figure, width="stretch", theme=None, config={
                    "displaylogo": False, "scrollZoom": True, "doubleClick": "reset",
                    "modeBarButtonsToAdd": ["eraseshape"],
                }, key="price_chart")
            if st.session_state.chart_stale:
                st.warning("تعذّر تحديث السعر. تظهر آخر بيانات متاحة.")
            elif not historical and (pd.Timestamp.now(tz=market_zone).date() - bar_start.date()).days > 1:
                st.caption("آخر شمعة من جلسة سابقة. راجع تاريخها قبل متابعة السيناريو.")
            if can_refresh_live and not feed:
                st.info("تعذّرت بيانات Alpaca لهذا السهم أو الفاصل. الشارت يعرض المصدر البديل.")

            rule_level = st.session_state.pop("chart_rule_level", None)
            suggested = rule_level[2] if rule_level and rule_level[:2] == (detail_symbol, chart_interval) else None
            if not historical and not focused:
                workspace_tools_view.level_form(owner, detail_symbol, chart_interval, chart_period,
                                                display_frame, saved_levels, picked, suggested=suggested)
            if st.button("احفظ لقطة في مفكّرة الصفقات"):
                st.session_state.journal_snapshot = workspace_tools.chart_snapshot(
                    display_frame, detail_symbol, chart_interval, source)
                st.session_state.open_workspace_journal = True
                st.rerun()
            with st.container(horizontal=True, gap="small", key="chart_actions"):
                analyze_action, refresh_action, watch_action = (st.container(), st.container(), st.container())
            analyze_action.button("اشرح المستويات بالذكاء الاصطناعي", width="stretch",
                                  on_click=st.session_state.__setitem__,
                                  args=("chart_analysis_requested", True))
            refresh_action.button("تحديث الأسعار", width="stretch",
                                  on_click=st.session_state.__setitem__,
                                  args=("chart_refresh_requested", True))
            if watch_action.button("حفظ للمراقبة", width="stretch"):
                save_watch(owner, detail_symbol, "السعودي" if currency == "SAR" else "الأمريكي")
            if chart_tab.open and not historical and not focused:
                training_ui.show_paper(owner, detail_symbol, currency, float(last["Close"]), source, shown_at,
                                       eligible=data_quality.usable and data_quality.market_open)
            if scenario:
                with st.container(border=True, key="scenario_card"):
                    bias = {"صاعد": "صعود محتمل", "هابط": "هبوط محتمل",
                            "عرضي أو غير محسوم": "محايد"}[scenario["trend"]]
                    st.subheader(bias)
                    st.selectbox("السيناريو على الشارت", ["صعود", "هبوط"],
                                 index=int(preferred == "هبوط"), key=direction_key)
                    trigger_side, invalidation_side = ("فوق", "تحت") if direction == "صعود" else ("تحت", "فوق")
                    confirmation, cancellation = st.columns(2)
                    confirmation.metric("مستوى التأكيد", f"{setup['trigger']:,.2f}")
                    cancellation.metric("مستوى الإلغاء", f"{setup['invalidation']:,.2f}")
                    st.caption(f"إغلاق شمعة {trigger_side} مستوى التأكيد أو {invalidation_side} مستوى الإلغاء.")
                    st.write(scenario["reason"])
                    if not historical and st.button("حفظ السيناريو للمتابعة"):
                        saved_item = monitoring.snapshot(detail_symbol, chart_period, chart_interval,
                                                         feed, direction, scenario)
                        save_scenario(owner, saved_item)
                    if scenario["volume_ratio"] is not None:
                        st.caption(f"حجم الشمعة المرجعية ÷ متوسط 20 شمعة سابقة · {scenario['volume_ratio']:.2f}")
                    st.write(f"**{direction} · {tracking['state']}** · {tracking['reason']}")
                    if tracking["at"]:
                        st.caption(f"بداية شمعة تغيّر الحالة · {tracking['at']}")
                    for index, target in enumerate(tracking["targets"], 1):
                        status = (f"تحقق خلال الشمعة التي بدأت {target['reached_at']}"
                                  if target["reached_at"] else "لم يُرصد تحققه")
                        st.write(f"الهدف {index} · {target['price']:,.2f} {currency} · {status}")
                    st.caption("المتابعة لمدة 20 شمعة مكتملة. الأهداف تُرصد باللمس بعد شمعة التأكيد. "
                               "للشمعة التي تلغي السيناريو أولوية عند غموض ترتيب الحركة.")
                    if scenario["news"]:
                        with st.expander("الأخبار والعوامل المحتملة"):
                            for article in scenario["news"]:
                                st.text(f"{article['title']} · {article['tone']}")
                                st.caption(f"{article['source']} · {article['published']}")
                                url = article["url"]
                                if isinstance(url, str) and url.startswith(("https://", "http://")):
                                    st.link_button("فتح الخبر", url)
                    else:
                        st.caption("لا تتوفر أخبار مؤرخة من مزود السهم خلال الأيام السبعة السابقة لوقت التحليل.")
                    support, resistance = zones["support"], zones["resistance"]
                    st.write(f"**الدعم** {support[0]:,.2f}–{support[1]:,.2f}  ·  "
                             f"**المقاومة** {resistance[0]:,.2f}–{resistance[1]:,.2f}")
                    st.write(f"إغلاق فوق **{resistance[1]:,.2f}** يدعم سيناريو الصعود. "
                             f"إغلاق تحت **{support[0]:,.2f}** يدعم سيناريو الهبوط.")
                    st.caption(f"المستويات محسوبة حتى {scenario['as_of']}. اضغط زر التحليل لإعادة حسابها.")
                    if explanation:
                        st.write(explanation)
                    else:
                        st.caption("الشرح بالذكاء الاصطناعي غير متاح الآن. المستويات أعلاه محسوبة من الشموع.")
            match = next((row for row in results if row["symbol"] == detail_symbol), None)
            if match and data_quality.usable:
                with st.expander("إشارة الماسح وخطة الصفقة"):
                    levels = st.columns(4)
                    levels[0].metric("إشارة الماسح", match["signal"])
                    levels[1].metric("دخول مرجعي", f"{match['entry']:,.2f}")
                    levels[2].metric("وقف الخسارة", f"{match['stop']:,.2f}")
                    levels[3].metric("الهدف", f"{match['target']:,.2f}")
            decision_ui.show_volume(breakouts.completed_bars(
                display_frame.tail(201), detail_symbol, chart_interval, pd.Timestamp.now(tz="UTC")))
            reason = (breakouts.STRATEGIES[breakout.get("strategy", breakouts.KEY)] if breakout
                      else scenario["reason"] if scenario else None)
            decision_ui.show_analysis_export(display_frame, detail_symbol, chart_interval, currency,
                                             source, chart_levels, reason)
            if show_calendar and chart_tab.open:
                research_ui.show_context(detail_symbol, events, analysis_frame, currency, chart_interval, now,
                                         setup_for_chart)
            with st.expander("آخر 15 شمعة والمؤشرات"):
                st.dataframe(display_frame.tail(15), width="stretch")

        show_stock_chart()
        if show_calendar and chart_tab.open:
            with st.expander("تقويم الشركة · Yahoo Finance", expanded=True):
                workspace_tools_view.display_events(detail_symbol, events)
        if chart_tab.open:
            chart_currency = "SAR" if detail_symbol.endswith(".SR") else "USD"
            decision_ui.show_decision(detail_symbol, breakout, chart_currency)
            decision_ui.show_replay(detail_symbol, chart_currency)
        workspace_tools_view.show_comparison(detail_symbol, "SAR" if detail_symbol.endswith(".SR") else "USD")

tool_options = list(dict.fromkeys(([detail_symbol] if detail_symbol else []) + analysis_options))

with plan_tab:
    st.subheader("خطة الصفقة وإدارة المخاطر")
    st.caption("القيم الافتراضية من إعدادات الماسح وإدارة المخاطر. مستويات سيناريو الاختراق تظهر في بطاقة الفرصة.")
    result_symbols = [r["symbol"] for r in results]
    sym = st.selectbox("السهم", list(dict.fromkeys(([detail_symbol] if detail_symbol else []) + result_symbols + analysis_options)), format_func=company_label, key="plan_sym")
    found = next((r for r in results if r["symbol"] == sym), None)
    p0 = found["price"] if found else 100.0
    e0 = found["entry"] if found else p0
    s0 = found["stop"] if found else p0 * .95
    t0 = found["target"] if found else p0 * 1.10
    plan_key = (sym, e0, s0, t0)
    a,b,c = st.columns(3)
    capital = a.number_input("رأس المال", min_value=0.0, value=10000.0, step=500.0)
    risk_pct = a.number_input("المخاطرة %", min_value=.1, max_value=5.0, value=1.0, step=.1)
    entry = b.number_input("سعر الدخول", min_value=.0001, value=max(float(e0),.0001), format="%.4f", key=f"entry-{plan_key}")
    stop = b.number_input("وقف الخسارة", min_value=.0001, value=max(float(s0),.0001), format="%.4f", key=f"stop-{plan_key}")
    target = c.number_input("الهدف", min_value=.0001, value=max(float(t0),.0001), format="%.4f", key=f"target-{plan_key}")
    allocation = c.number_input("حد التخصيص %", 1.0, 100.0, 20.0)
    plan = position_size(capital, risk_pct, entry, stop, allocation)
    if plan["valid"]:
        m = st.columns(4)
        m[0].metric("الكمية التقديرية", f"{plan['quantity']:,}")
        m[1].metric("قيمة الصفقة", f"{plan['notional']:,.2f}")
        m[2].metric("الخسارة المخططة", f"{plan['risk_amount']:,.2f}")
        m[3].metric("الربح عند الهدف", f"{plan['quantity']*max(0,target-entry):,.2f}")
        st.metric("العائد إلى المخاطرة", f"{(target-entry)/(entry-stop):.2f}" if target > entry else "الهدف أقل من الدخول")
    else:
        st.warning("تحقق من أن الدخول أعلى من وقف الخسارة.")

with portfolio_tab:
    if (portfolio_tab.open and follow_tab.open):
        workspace_tools_view.show_journal(owner, detail_symbol)
        decision_ui.show_journal_summary(workspace_tools_view.items(owner, "journal").values())
    show_position_alerts(owner, edit=True, active=(portfolio_tab.open and follow_tab.open))
    st.subheader("المحفظة وسجل الصفقات")
    with st.form("add_trade_form", clear_on_submit=True):
        c1,c2,c3 = st.columns(3)
        mkt = c1.selectbox("السوق", ["الأمريكي","السعودي"])
        trade_symbol = c1.text_input("رمز السهم").strip().upper()
        side = c2.selectbox("نوع العملية", ["شراء","بيع","توزيعات","رسوم"])
        qty = c2.number_input("الكمية", min_value=0.0, value=0.0)
        price = c3.number_input("السعر", min_value=0.0, value=0.0)
        fees = c3.number_input("الرسوم", min_value=0.0, value=0.0)
        notes = st.text_input("ملاحظات")
        submitted = st.form_submit_button("حفظ العملية")
        if submitted:
            if trade_symbol and qty >= 0 and price >= 0:
                add_trade(mkt, trade_symbol, side, qty, price, fees, notes)
                st.success("تم حفظ العملية في قاعدة البيانات المحلية.")
            else:
                st.error("أدخل رمزاً صحيحاً.")
    trades = get_trades()
    if not trades.empty:
        st.dataframe(trades, width="stretch", hide_index=True)
        st.download_button("تنزيل سجل المحفظة CSV", trades.to_csv(index=False).encode("utf-8-sig"),
                           "nama_portfolio.csv", "text/csv")
        if st.button("مسح سجل الصفقات"):
            clear_trades()
            st.rerun()
    else:
        st.info("لا توجد صفقات مسجلة حتى الآن.")
    st.caption("قاعدة SQLite محلية. في Streamlit Cloud قد لا تكون الملفات المحلية دائمة عند إعادة نشر التطبيق؛ احتفظ بنسخة CSV أو اربط قاعدة بيانات خارجية لاحقاً.")

with backtest_tab:
    st.subheader("الاختبار التاريخي")
    context = st.session_state.get("bt_context")
    context_market = "السعودي" if context and context["symbol"].endswith(".SR") else "الأمريكي"
    extra = [context["symbol"]] if context and market in (context_market, "السوقان معًا") else []
    bt_options = list(dict.fromkeys([*tool_options, *extra]))
    bt_sym = st.selectbox("رمز الاختبار", bt_options, format_func=company_label, key="bt_sym")
    bt_strategy = st.selectbox("استراتيجية الاختبار", [*STRATEGIES, *breakouts.STRATEGIES],
                               format_func=lambda x: STRATEGIES.get(x) or breakouts.STRATEGIES[x],
                               key="bt_strategy")
    extra_interval = [context["interval"]] if context else []
    bt_interval = st.selectbox("فاصل الاختبار", list(dict.fromkeys(["1d", "1wk", *extra_interval])),
                               key="bt_interval")
    periods_for_bt = (["1d", "5d", "7d"] if bt_interval == "1m" else
                      ["5d", "30d", "60d"] if bt_interval in ("5m", "15m", "30m") else
                      ["30d", "60d", "1y", "2y"] if bt_interval in ("1h", "60m") else ["1y", "2y", "5y"])
    if context and context["interval"] == bt_interval:
        periods_for_bt = list(dict.fromkeys([*periods_for_bt, context["period"]]))
    bt_period = st.selectbox("فترة الاختبار", periods_for_bt, index=2, key="bt_period")
    if context and bt_sym == context["symbol"]:
        st.caption(f"الاختبار مُعبّأ من فرصة {context['symbol']} المرجعية في {context['anchor']}. "
                   "تطبّق المحاكاة القاعدة على كامل السجل المحدد من Yahoo Finance.")
    horizon = st.slider("أقصى مدة احتفاظ بالشموع", 2, 60, 15)
    bt_threshold = st.slider("حد الإشارة للاختبار", 50, 95, 70, disabled=bt_strategy in breakouts.STRATEGIES)
    holdout = st.checkbox("قيّم الاستراتيجية على آخر 30% من السجل",
                          help="تُستخدم الشموع الأقدم لتهيئة المؤشرات. يبدأ احتساب الصفقات بعد حد الفصل.")
    compare_markets = st.checkbox("مقارنة سجل سهم سعودي وسهم أمريكي",
                                  disabled=bt_strategy not in breakouts.STRATEGIES, key="bt_compare")
    bt_comparison = compare_markets and bt_strategy in breakouts.STRATEGIES
    market_symbols = []
    if bt_comparison:
        market_columns = st.columns(2)
        markets = [("السعودي", SA, "2222.SR"), ("الأمريكي", US, "AAPL")]
        for column, (name, directory, default) in zip(market_columns, markets):
            choices = list(dict.fromkeys([default, *directory]))
            market_symbols.append((name, column.selectbox(f"سهم السوق {name}", choices,
                                                           format_func=company_label)))
    bt_key = (tuple(market_symbols), bt_sym, bt_strategy, bt_period, bt_interval, horizon, bt_threshold, fee_pct, slippage_pct, holdout)
    if st.button("تشغيل الاختبار التاريخي", disabled=bt_sym is None and not bt_comparison):
        st.session_state.pop("bt_output", None)
        st.session_state.pop("bt_comparison", None)
        st.session_state.pop("stress_output", None)
        st.session_state.pop("bt_candle_shown", None)
        st.session_state.backtest_snapshots = {}
        with st.spinner("جارٍ تحميل البيانات وتشغيل الاختبار..."):
            if bt_comparison:
                comparison = []
                for name, symbol in market_symbols:
                    history = decision_ui.backtest_bars(symbol, bt_period, bt_interval, load=get_history)
                    first = history.index[int(len(history) * 0.70)] if holdout and len(history) >= 86 else None
                    summary = {"السوق": name, "السهم": symbol, "الشموع المتاحة": len(history),
                               "نطاق البيانات": decision_ui.backtest_range(history)}
                    if len(history) >= 61 and (not holdout or first is not None):
                        _, result = run_backtest(history, bt_strategy, bt_threshold, horizon,
                                                 fee_pct, slippage_pct, evaluate_from=first)
                        summary.update({"الحالة": "اكتمل",
                                        "عدد الصفقات": result["trades"],
                                        "صافي العائد %": result["net_return_pct"],
                                        "الشراء والاحتفاظ %": result.get("buy_hold_pct"),
                                        "أقصى تراجع %": result["max_drawdown_pct"]})
                    else:
                        summary["الحالة"] = "بيانات غير كافية"
                    comparison.append(summary)
                st.session_state["bt_comparison"] = (bt_key, comparison)
            else:
                raw = decision_ui.backtest_bars(bt_sym, bt_period, bt_interval, load=get_history)
                cutoff = raw.index[int(len(raw) * 0.70)] if holdout and len(raw) >= 86 else None
                if len(raw) < 61 or (holdout and cutoff is None):
                    st.session_state.bt_output = (bt_key, None, None)
                else:
                    trades, stats = run_backtest(raw, bt_strategy, bt_threshold, horizon, fee_pct,
                                                 slippage_pct, evaluate_from=cutoff)
                    stats.update({"start_date": str(cutoff or raw.index[0]), "end_date": str(raw.index[-1])})
                    st.session_state.bt_output = (bt_key, trades, stats)
    comparison_output = st.session_state.get("bt_comparison")
    if bt_comparison and comparison_output and comparison_output[0] == bt_key:
        st.dataframe(comparison_output[1], hide_index=True, width="stretch")
        st.caption("المصدر: Yahoo Finance. يعيد زر تشغيل الاختبار جلب الشموع لكلا السهمين.")
    if not bt_comparison and st.session_state.get("bt_output") and st.session_state.bt_output[0] == bt_key:
        _, trades, stats = st.session_state.bt_output
        if trades is None:
            st.warning("البيانات غير كافية. جرّب فترة أطول أو فاصلًا أقصر.")
        else:
            cols = st.columns(3)
            cols[0].metric("عدد الصفقات", stats["trades"])
            cols[1].metric("نسبة الفوز", f"{stats['win_rate_pct']}%")
            cols[2].metric("صافي العائد", f"{stats['net_return_pct']}%")
            cols = st.columns(3)
            cols[0].metric("أقصى تراجع", f"{stats['max_drawdown_pct']}%")
            cols[1].metric("Profit Factor", str(stats["profit_factor"]))
            cols[2].metric("Expectancy", f"{stats['expectancy_pct']}%")
            st.caption(f"Yahoo Finance · نطاق البيانات {stats['start_date']} إلى {stats['end_date']} · "
                       f"الرسوم {fee_pct:.2f}% والانزلاق {slippage_pct:.2f}% لكل صفقة مكتملة.")
            if "buy_hold_pct" in stats:
                with st.container(border=True, key="nama_benchmark"):
                    baseline, difference = st.columns(2)
                    baseline.metric("شراء السهم والاحتفاظ", f"{stats['buy_hold_pct']:+.2f}%")
                    difference.metric("فرق عائد الاستراتيجية", f"{stats['net_return_pct'] - stats['buy_hold_pct']:+.2f} نقطة")
                    st.caption(f"من أول افتتاح مؤهل للمحاكاة {stats['buy_hold_start']} حتى آخر إغلاق. خُصمت تكاليف صفقة واحدة.")
            if not trades.empty:
                equity = (1 + trades["return_pct"] / 100).cumprod().mul(100)
                st.line_chart(pd.Series([100, *equity.tolist()], name="قيمة المحاكاة من أساس 100"))
                st.dataframe(trades, width="stretch", hide_index=True)
                st.download_button("تنزيل صفقات الاختبار CSV", trades.to_csv(index=False).encode("utf-8-sig"),
                                   "nama_backtest.csv", "text/csv")
                frozen = st.session_state.get("backtest_snapshots", {}).get((bt_sym, bt_period, bt_interval))
                if frozen is not None and backtest_tab.open and more_tab.open:
                    decision_ui.show_backtest_candle(trades, frozen, bt_sym)
            else:
                st.warning("لم ينتج عن هذه الإعدادات أي صفقات.")
    if bt_strategy in breakouts.STRATEGIES:
        st.caption("تدخل المحاكاة عند الافتتاح التالي إذا بقي السعر ضمن منطقة الدخول. "
                   "الوقف والهدف وفشل الاختراق تُفحص عند الإغلاق وتُنفّذ في المحاكاة عند الافتتاح التالي. "
                   f"التكاليف لكل صفقة مكتملة: رسوم {fee_pct:.2f}% وانزلاق {slippage_pct:.2f}%.")
    else:
        st.caption("الإشارة بعد إغلاق الشمعة والدخول في افتتاح الشمعة التالية. عند لمس الوقف والهدف في الشمعة نفسها يُفترض الوقف أولاً.")
    st.caption("الاختبار لا يضمن الأداء المستقبلي.")
    if (backtest_tab.open and more_tab.open):
        stress_markets = (market_symbols if bt_comparison else
                          [(decision_tools.market_name(bt_sym), bt_sym)] if bt_sym else [])
        if not bt_comparison and st.checkbox("اختبر التحمّل على سهم من كل سوق"):
            stress_markets = []
            for name, directory, default in (("السعودي", SA, "2222.SR"), ("الأمريكي", US, "AAPL")):
                choices = list(dict.fromkeys([default, *directory]))
                symbol = st.selectbox(f"سهم اختبار التحمل {name}", choices, format_func=company_label)
                stress_markets.append((name, symbol))
        decision_ui.show_stress(stress_markets, bt_strategy, bt_threshold, bt_period, bt_interval, horizon,
                                fee_pct, slippage_pct, holdout)
        decision_ui.show_rule_performance(fee_pct, slippage_pct, horizon)
        research_ui.show_lab(fee_pct, slippage_pct, horizon, load=get_history_batch)
        signal_review_ui.show_comparison(fee_pct, slippage_pct, horizon)

with news_tab:
    st.subheader("الأخبار والبيانات الأساسية")
    news_sym = st.selectbox("السهم", tool_options, format_func=company_label, key="news_sym")
    if st.button("تحميل الأخبار والأساسيات", disabled=news_sym is None):
        info, news = get_fundamentals_news(news_sym)
        st.session_state.news_data = (news_sym, info, news)
    if st.session_state.get("news_data") and st.session_state.news_data[0] == news_sym:
        _, info, news = st.session_state.news_data
        metrics = [
            ("القيمة السوقية", info.get("marketCap")), ("مكرر الربحية", info.get("trailingPE")),
            ("مكرر الربحية المتوقع", info.get("forwardPE")), ("نمو الإيرادات", info.get("revenueGrowth")),
            ("هامش الربح", info.get("profitMargins")), ("عائد التوزيعات", info.get("dividendYield"))
        ]
        cols = st.columns(3)
        for col,(label,val) in zip(cols,metrics):
            if isinstance(val,(int,float)) and label in ("نمو الإيرادات","هامش الربح","عائد التوزيعات"):
                val = f"{val*100:.2f}%"
            elif isinstance(val,(int,float)):
                val = f"{val:,.2f}"
            col.metric(label, str(val) if val is not None else "غير متاح")
        if news:
            for item in news:
                sentiment = classify_headline(item["title"])
                st.markdown(f"- [{item['title']}]({item['url']}) — {item['source']} — {sentiment}" if item["url"] else f"- {item['title']} — {item['source']} — {sentiment}")
        else:
            st.info("لم تتوفر أخبار لهذا الرمز من المصدر المجاني.")
        st.caption("تصنيف العناوين بالكلمات المفتاحية استدلال أولي وليس نموذج فهم لغوي أو توصية.")

with alerts_tab:
    workspace_tools_view.show_levels(owner, (alerts_tab.open and follow_tab.open))
    show_event_log((alerts_tab.open and follow_tab.open), owner)
    if alerts_tab.open and follow_tab.open:
        show_telegram_settings(owner)
        signal_ledger.show(owner)
        signal_review_ui.show_performance(owner, fee_pct, slippage_pct)
    show_position_alerts(owner, edit=False, active=(alerts_tab.open and follow_tab.open))
    st.subheader("التنبيهات")
    alerts = get_alerts()
    if not alerts.empty:
        st.dataframe(alerts, width="stretch", hide_index=True)
        st.download_button("تنزيل التنبيهات CSV", alerts.to_csv(index=False).encode("utf-8-sig"),
                           "nama_alerts.csv", "text/csv")
        if st.button("مسح التنبيهات"):
            clear_alerts()
            st.rerun()
    else:
        st.info("لا توجد تنبيهات بعد.")

with watch_tab:
    if watch_tab.open and follow_tab.open:
        signal_review_ui.show_attention(owner, watch, company_label)
    st.subheader("قائمة المراقبة")
    if not watch:
        st.info("احفظ سهمًا من شاشة الشارت ليظهر هنا.")
    else:
        saved_symbol = st.selectbox("الأسهم المحفوظة", [row[0] for row in watch], format_func=company_label)
        st.button("فتح السهم في الشارت", on_click=st.session_state.__setitem__,
                  args=("open_watch_symbol", saved_symbol))
        st.dataframe([{"الرمز": symbol, "السوق": market_name, "تاريخ الإضافة": added_at}
                      for symbol, market_name, added_at in watch], hide_index=True, width="stretch")
    show_saved_scenarios(owner, active=(watch_tab.open and follow_tab.open))
    if watch_tab.open and follow_tab.open:
        waiting_ui.show_journal(owner, company_label)
        signal_review_ui.show_session(owner, list(dict.fromkeys(row[0] for row in watch)), company_label)
        workspace_growth_ui.show_session_review(owner, company_label)
        signal_review_ui.show_risk(tracked_opportunities(owner))

st.divider()
st.caption(f"NAMA AI Trader · {VERSION} — نظام تحليلي تعليمي. بيانات مجانية قد تكون متأخرة أو غير مكتملة. ليست توصية مالية أو ضماناً للربح. التداول الحقيقي الآلي غير مفعل.")
