"""Session review, documented rules, and observed market data status."""

import pandas as pd
import streamlit as st

from services import breakouts, signal_ledger, training, usage
from services.chart_status import equity_session_close, market_calendar
from services.charts import price_chart

MARKETS = {"السعودي": ("XSAU", "Asia/Riyadh"), "الأمريكي": ("XNYS", "America/New_York")}


def riyadh_time(value):
    return pd.Timestamp(value).tz_convert("Asia/Riyadh").strftime("%d/%m/%Y %H:%M") if value else "غير مسجّل"


def session_bounds(market, day):
    calendar = market_calendar(MARKETS[market][0])
    session = pd.Timestamp(day)
    if not calendar.is_session(session):
        return None
    return calendar.session_open(session), equity_session_close(calendar, session)


def observations_in_session(records, market, opened, closed):
    code, _ = MARKETS[market]
    selected = [row for row in records if row["market"] == code
                and opened <= pd.Timestamp(row["observed_at"]) <= closed]
    return sorted(selected, key=lambda row: pd.Timestamp(row["observed_at"]), reverse=True)


def show_session_review(owner, company_label):
    with st.expander("وش فاتني خلال الجلسة؟"):
        records = signal_ledger.recent(owner)
        if not records:
            st.caption("افحص الفرص أو حلّل سهمًا ليظهر سجل الإشارات هنا.")
            return
        market = st.radio("سوق مراجعة الجلسة", list(MARKETS), horizontal=True)
        now = pd.Timestamp.now(tz="UTC")
        calendar = market_calendar(MARKETS[market][0])
        day = now.tz_convert(MARKETS[market][1]).date()
        try:
            recent = calendar.date_to_session(pd.Timestamp(day), direction="previous")
            if calendar.session_open(recent) > now:
                recent = calendar.previous_session(recent)
        except ValueError:
            st.info("تقويم جلسات هذا السوق غير متاح لهذا التاريخ.")
            return
        chosen_day = st.date_input("تاريخ الجلسة بتوقيت السوق", recent.date(), max_value=day,
                                   key=f"missed_day_{market}")
        try:
            bounds = session_bounds(market, chosen_day)
        except ValueError:
            bounds = None
        if bounds is None:
            st.info("اختر يوم تداول من تقويم هذا السوق.")
            return
        opened, closed = bounds
        st.caption(f"الفترة بتوقيت الرياض · {riyadh_time(opened)} إلى {riyadh_time(closed)}. "
                   "يعرض السجل ما رصده نماء داخل الجلسة من أحدث 200 ملاحظة محفوظة.")
        key = market, chosen_day
        if st.button("اعرض ما رُصد في الجلسة"):
            st.session_state.missed_session = key
            usage.record(owner, "session_review")
        if st.session_state.get("missed_session") != key:
            return
        rows = observations_in_session(records, market, opened, min(closed, now))
        if not rows:
            st.info("لم تُرصد إشارات محفوظة في هذه الجلسة.")
            return
        confirmed = [row for row in rows if row["state"] == breakouts.ENTRY]
        outside = [row for row in confirmed if row["candle"]["Close"] is not None
                   and row["candle"]["Close"] > row["levels"]["entry_ceiling"]]
        first, second, last = st.columns(3)
        first.metric("فرص مرصودة", len({row["opportunity"] for row in rows}))
        second.metric("فرص تأكدت", len({row["opportunity"] for row in confirmed}))
        last.metric("إغلاق فوق نطاق الدخول", len({row["opportunity"] for row in outside}))
        st.dataframe([{"السهم": row["symbol"], "الحالة": row["state"],
                       "القاعدة": breakouts.STRATEGIES.get(row["rule"], row["rule"]),
                       "وقت الرصد": riyadh_time(row["observed_at"]), "المصدر": row["origin"]}
                      for row in rows], hide_index=True, width="stretch")
        openable = [row for row in rows if row.get("setup")]
        if openable:
            choice = st.selectbox("شمعة لعرضها", range(len(openable)),
                                  format_func=lambda i: f"{company_label(openable[i]['symbol'])} · "
                                  f"{openable[i]['state']} · {riyadh_time(openable[i]['observed_at'])}")
            row = openable[choice]
            st.button("افتح شمعة الجلسة على الشارت", on_click=st.session_state.__setitem__,
                      args=("open_breakout", {**row["setup"], "focus_at": row["bar"]}))


def show_rules(owner):
    with st.expander("دليل قواعد الماسح"):
        rule = st.selectbox("القاعدة التي تريد فهمها", breakouts.STRATEGIES,
                            format_func=breakouts.STRATEGIES.get)
        st.caption(f"إصدار القاعدة الحالي {signal_ledger.RULE_VERSION} · القراءة على الشموع المكتملة")
        if rule == breakouts.KEY:
            st.write("المقاومة أعلى سعر في آخر 20 شمعة قبل الاختراق. تتأكد الفرصة بإغلاق شمعة فوقها.")
        else:
            st.write("بعد الاختراق، ننتظر أول عودة خلال خمس شموع. تلمس الشمعة المقاومة السابقة "
                     "ثم تغلق فوقها وداخل نطاق الدخول من دون لمس الوقف.")
        st.write("الوقف عند أدنى سعر في آخر خمس شموع قبل الاختراق. "
                 "بعد التأكيد قد يظهر خروج بإغلاق تحت المقاومة، أو عند الوقف أو الهدف.")
        if st.toggle("اعرض مثال القاعدة على الشارت", key="rule_show_example"):
            outcome = st.radio("حالة المثال", ("تأكيد الشرط", "غياب التأكيد"), horizontal=True)
            frame = training.example("الأمريكي").iloc[:22 if rule == breakouts.KEY else 23].copy()
            levels = breakouts.setup_levels(frame.iloc[:21])
            if rule == breakouts.RETEST:
                frame.loc[frame.index[-1], "Low"] = levels["trigger"]
            if outcome == "غياب التأكيد":
                frame.loc[frame.index[-1], "Close"] = levels["trigger"]
            prepare = breakouts.make_setup if rule == breakouts.KEY else breakouts.make_retest
            item = prepare(frame, "مثال تعليمي", "5d", "5m")
            confirmed = item is not None and item["state"] == breakouts.ENTRY
            st.write("تأكد الشرط في الشمعة الأخيرة." if confirmed else "بقي إغلاق الشمعة الأخيرة عند المقاومة.")
            st.plotly_chart(price_chart(frame, [], "USD", levels=levels, title="مثال تعليمي"),
                            width="stretch", key="rule_example")
            st.caption("بيانات مصطنعة لشرح الشروط. أُضيف دليل القواعد في إصدار نماء 1.19.0.")
        versions = {}
        for row in signal_ledger.recent(owner):
            if row["rule"] == rule:
                entry = versions.setdefault((row["rule_version"], row["market"]),
                                            {"observed": set(), "confirmed": set(), "first": row["observed_at"]})
                entry["observed"].add(row["opportunity"])
                if pd.Timestamp(row["observed_at"]) < pd.Timestamp(entry["first"]):
                    entry["first"] = row["observed_at"]
                if row["state"] == breakouts.ENTRY:
                    entry["confirmed"].add(row["opportunity"])
        if versions:
            st.dataframe([{"إصدار القاعدة": revision, "السوق": "السعودي" if market == "XSAU" else "الأمريكي",
                           "أول رصد بتوقيت الرياض": riyadh_time(entry["first"]),
                           "فرص مرصودة": len(entry["observed"]), "فرص تأكدت": len(entry["confirmed"])}
                          for (revision, market), entry in sorted(versions.items(), reverse=True)],
                         hide_index=True, width="stretch")
            st.caption("الأعداد من سجل الرصد المتاح لحسابك.")
        else:
            st.caption("ستظهر الإصدارات المستخدمة في سجل حسابك بعد رصد فرص بهذه القاعدة.")


def record_scan(stages, interval, now):
    scans = st.session_state.setdefault("market_data_scans", {})
    for market, (code, _) in MARKETS.items():
        market_stages = [stage for symbol, stage in stages.items()
                         if symbol.endswith(".SR") == (code == "XSAU")]
        if market_stages:
            scans[market] = {"at": now, "interval": interval, "stages": market_stages}


def record_chart(symbol, source, status, received_at, candle, attempted_at):
    charts = st.session_state.setdefault("market_data_charts", {})
    market = "السعودي" if symbol.endswith(".SR") else "الأمريكي"
    charts[market] = {"symbol": symbol, "source": source, "status": status, "received_at": received_at,
                      "candle": candle, "attempted_at": attempted_at}


def show_data_health(discovery_warnings):
    with st.expander("مركز حالة بيانات السوقين"):
        scans = st.session_state.get("market_data_scans", {})
        charts = st.session_state.get("market_data_charts", {})
        for market in MARKETS:
            st.markdown(f"**السوق {market}**")
            scan = scans.get(market)
            if scan:
                stages = scan["stages"]
                st.caption(f"آخر دفعة Yahoo Finance · {scan['interval']} · {riyadh_time(scan['at'])} بتوقيت الرياض")
                st.write(f"فُحص {len(stages)} رمزًا · طابق الشروط {stages.count('match')} · "
                         f"بيانات صالحة بلا تطابق {stages.count('no_match')} · "
                         f"بيانات ناقصة أو قديمة {stages.count('no_data')} · "
                         f"تعذّر تقييمها {stages.count('error')}")
            else:
                st.caption("لم تُفحص دفعة من هذا السوق في الجلسة الحالية.")
            chart = charts.get(market)
            if chart:
                st.caption(f"آخر شارت مفحوص · {chart['symbol']} · {chart['source']} · {chart['status']} · "
                           f"وقت الفحص {riyadh_time(chart['attempted_at'])}")
                st.caption(f"آخر جلب ناجح {riyadh_time(chart['received_at'])} · "
                           f"بداية الشمعة {riyadh_time(chart['candle'])} بتوقيت الرياض")
            else:
                st.caption("افتح شارتًا من هذا السوق لرصد المصدر وحالة الاتصال.")
        for warning in discovery_warnings:
            st.caption(f"دليل الأسهم · {warning}")
        st.caption("الحالة من عمليات الفحص داخل جلستك وتخص الرموز المختبرة.")
