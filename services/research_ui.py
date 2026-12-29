"""Market research workflows that reuse the app's prices and simulation rules."""

from contextlib import nullcontext

import pandas as pd
import streamlit as st

from services import breakouts, research, signal_quality
from services.charts import price_chart


def review_filter(market, interval, *, scope="scanner"):
    container = st.expander("اكتب شروط الفرص بالعربية") if scope == "scanner" else nullcontext()
    with container:
        if scope != "scanner":
            st.markdown("**اكتب شروط الفلتر اليومي بالعربية**")
        example = st.selectbox("أمثلة جاهزة", ["اكتب سؤالك", *research.TEMPLATES], key=f"filter-examples-{scope}")
        custom = example == "اكتب سؤالك"
        question = st.text_input("وصف الفرص التي تبحث عنها", placeholder="قريب من المقاومة وحجم أعلى من المعتاد",
                                 max_chars=250, disabled=not custom, key=f"filter-phrase-{scope}")
        phrase = question if custom else research.TEMPLATES[example]
        parsed, missed = research.read_filter(phrase)
        requirements = research.requirements(parsed)
        blocked = (not requirements or bool(missed)
                   or (parsed.market is not None and parsed.market != market)
                   or (parsed.interval is not None and parsed.interval != interval)
                   or (parsed.near and parsed.breakout))
        if missed and phrase:
            st.warning("شروط تحتاج صياغة أوضح: " + "، ".join(missed))
        if parsed.market and parsed.market != market:
            st.info(f"اختر {parsed.market} من رأس الصفحة لتطبيق هذا الطلب.")
        if parsed.interval and parsed.interval != interval:
            st.info(f"اضبط فاصل الماسح على {parsed.interval} ثم راجع الشروط مجددًا.")
        if parsed.near and parsed.breakout:
            st.info("اختر قرب الاختراق أو اختراقًا مؤكدًا؛ الحالتان متعارضتان على الشمعة نفسها.")
        for requirement in requirements:
            st.write(f"- {requirement}")
        st.caption("يتعرّف المساعد على عبارات محددة. تظهر الشروط قبل تطبيقها.")
        agreed = st.checkbox("طبّق الشروط المعروضة على الفحص", key=f"scan_text_{scope}_{parsed}_{market}_{interval}",
                             disabled=blocked)
        return parsed if agreed and not blocked else None


def filter_exclusions(rule, frame, daily, symbol, now):
    if rule.trend and not signal_quality.assess(
            symbol, "1d", breakouts.completed_bars(daily, symbol, "1d", now), now).usable:
        return ["لا تتوفر شموع يومية مكتملة وحديثة للتحقق من الاتجاه."]
    if rule.trend:
        daily = breakouts.completed_bars(daily, symbol, "1d", now)
    return [label for name, enabled, label in (
        ("near", rule.near, "لم يطابق شرط القرب من المقاومة."),
        ("breakout", rule.breakout, "لم تغلق الشمعة فوق مقاومة الشموع العشرين السابقة."),
        ("volume", rule.volume, "لم يتجاوز الحجم متوسط الشموع العشرين السابقة، أو تعذرت بيانات الحجم."),
        ("trend", rule.trend, "لم يطابق ترتيب الإغلاق والمتوسطات شرط الاتجاه اليومي الصاعد."),
    ) if enabled and not research.matches(
        research.Filter(None, name == "near", name == "breakout", name == "volume", name == "trend", None),
        frame, daily)]


def shows_match(rule, frame, daily, symbol, now):
    return not filter_exclusions(rule, frame, daily, symbol, now)


def show_lab(fee, slippage, horizon, *, load):
    with st.expander("مختبر الماسح حسب السوق"):
        market = st.radio("سوق المختبر", research.UNIVERSES, horizontal=True)
        symbols = research.UNIVERSES[market]
        rule = st.selectbox("قاعدة المختبر", breakouts.STRATEGIES, format_func=breakouts.STRATEGIES.get)
        years = st.selectbox("السجل اليومي في المختبر", ("2y", "5y"))
        holdout = st.checkbox("اختبر آخر 30% فقط", value=True)
        st.caption("عينة ثابتة من ثمانية أسهم لهذا السوق · Yahoo Finance · شموع يومية مكتملة.")
        st.caption("صفقة محاكاة تتطلب افتتاحًا داخل النطاق. يزيد سيناريو التحمّل الرسوم 0.15 نقطة "
                   "والانزلاق 0.25 نقطة ويؤخّر الدخول شمعة واحدة. النتائج مستقلة لكل سهم.")
        text_filter = review_filter(market, "1d", scope="laboratory")
        key = (market, rule, years, holdout, fee, slippage, horizon, text_filter)
        if st.button("اختبر الماسح تاريخيًا"):
            with st.spinner("جارٍ اختبار السوق المحدد…"):
                prices, errors = load(symbols, years, "1d")
                rows, fills = research.lab_rows(prices, symbols, rule, fee, slippage, horizon, holdout,
                                                pd.Timestamp.now(tz="UTC"))
                custom = research.filter_history(prices, symbols, text_filter, holdout, pd.Timestamp.now(tz="UTC")) if text_filter else []
                st.session_state.market_lab = key, rows, fills, errors, custom
        saved = st.session_state.get("market_lab")
        if not saved or saved[0] != key:
            return
        _, rows, fills, errors, custom = saved
        st.dataframe(rows, hide_index=True, width="stretch")
        if errors:
            st.caption("تعذّر جلب بعض الرموز. يظهر نقص البيانات في الجدول.")
        if custom:
            st.markdown("**اختبار الفلتر المكتوب بالعربية**")
            st.caption("يعرض عدد مرات المطابقة وتغيّر الإغلاق التالي لكل سهم. هذه القراءة منفصلة عن محاكاة الصفقات.")
            st.dataframe(custom, hide_index=True, width="stretch")
        if fills:
            symbol = st.selectbox("افتح صفقات المحاكاة لسهم", list(dict.fromkeys(row["symbol"] for row in fills)))
            trades = [{"شمعة الإشارة": row["signal_date"], "وقت الدخول": row["entry_date"],
                       "وقت الخروج": row["exit_date"], "سعر الدخول": row["entry"], "سعر الخروج": row["exit"],
                       "العائد %": row["return_pct"], "سبب الخروج": row["reason"]} for row in fills
                      if row["symbol"] == symbol]
            st.dataframe(trades, hide_index=True, width="stretch")
            st.download_button("نزّل صفقات العينة", pd.DataFrame(fills).to_csv(index=False).encode("utf-8-sig"),
                               "nama-market-lab.csv", "text/csv")


def show_context(symbol, company, chart_frame, currency, interval, now, context=None):
    with st.expander("أحداث السهم والسوق بتوقيت الرياض"):
        if context:
            st.caption(f"السياق المعروض لفرصة {symbol} · {context['anchor']}")
        rows = research.calendar_rows(symbol, company, now)
        if not rows:
            st.info("لا توجد مواعيد متاحة حول الفترة الحالية.")
            return
        st.dataframe([{"التاريخ": r["date"], "الحدث": r["title"], "المصدر": r["source"],
                       "ملاحظة": r["note"]} for r in rows], hide_index=True, width="stretch")
        if any(r["url"] for r in rows):
            st.markdown(f"[تقويم الاجتماعات الرسمي]({research.FOMC_URL})")
        if interval in ("1wk", "1mo") or chart_frame.empty:
            return
        selected = st.selectbox("اختر حدثًا لمراجعة الشموع المحيطة", range(len(rows)),
                                format_func=lambda index: f"{rows[index]['date']} · {rows[index]['title']}")
        if st.button("اعرض الشموع قبل الحدث وبعده"):
            st.session_state.event_chart = (symbol, interval, rows[selected]["date"])
        if st.session_state.get("event_chart") != (symbol, interval, rows[selected]["date"]):
            return
        date = pd.Timestamp(rows[selected]["date"]).date()
        zone = signal_quality.zone_for(symbol) if interval == "1d" else "Asia/Riyadh"
        index = chart_frame.index
        session_days = (index.tz_localize(signal_quality.zone_for(symbol)) if index.tz is None else index)
        days = session_days.tz_convert(zone).date
        center = [i for i, day in enumerate(days) if day == date]
        if not center:
            st.info("لا توجد شموع لهذا التاريخ في نطاق الشارت الحالي. جرّب نطاقًا أطول.")
            return
        window = chart_frame.iloc[max(0, center[0] - 10):center[-1] + 11]
        if st.button("ابدأ تدريبًا تاريخيًا قبل الحدث"):
            st.session_state.replay_event = symbol, date
            st.rerun(scope="app")
        st.plotly_chart(price_chart(window, [], currency), key="research-event-window", width="stretch")
        st.caption("تُعرض الشموع المحيطة بتاريخ الحدث. التوقيت داخل اليوم يحتاج بيان المصدر.")
