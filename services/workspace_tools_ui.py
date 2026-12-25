"""Streamlit screens for workspace tools and manual-trade notes."""

import os
from uuid import uuid4

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from services import breakouts, decision_tools, workspace_tools as tools
from services.charts import price_chart
from services.market_data import get_company_calendar, get_history_batch

BENCHMARKS = {
    "SAR": {"^TASI.SR": "مؤشر تاسي", "9412.SR": "صندوق البلاد للأسهم السعودية (9412)",
            "9401.SR": "صندوق يقين للبتروكيماويات (9401)"},
    "USD": {"^GSPC": "مؤشر S&P 500", "^IXIC": "مؤشر ناسداك المركب",
            "XLK": "صندوق قطاع التقنية XLK", "XLF": "صندوق القطاع المالي XLF",
            "XLE": "صندوق قطاع الطاقة XLE"},
}


def items(owner, kind):
    if owner:
        return tools.records(owner, kind)
    return st.session_state.setdefault(f"guest_workspace_{kind}", {})


def save(owner, kind, item):
    if owner:
        tools.save(owner, kind, item)
    else:
        items(owner, kind)[item["id"]] = item


def update(owner, kind, previous, item):
    if owner:
        return tools.replace(owner, kind, previous, item)
    items(owner, kind)[item["id"]] = item
    return True


def storage_caption(owner):
    if not owner:
        st.caption("الحفظ للضيف داخل جلسة المتصفح. سجّل الدخول عند توفره للحفظ في حسابك.")
    elif not os.getenv("NAMA_DATABASE_URL"):
        st.caption("الحفظ في حسابك على الخادم الحالي. قد تُفقد البيانات عند إعادة النشر.")


@st.cache_data(ttl=3600, show_spinner=False)
def company_events(symbol):
    return get_company_calendar(symbol)


def display_events(symbol, events):
    if events is None:
        st.warning("تعذّر جلب تقويم هذه الشركة من Yahoo Finance.")
    elif not events:
        st.info("لا توجد مواعيد في حقل التقويم لدى المصدر لهذا الرمز.")
    else:
        labels = [label for _, label in events]
        fig = go.Figure(go.Scatter(x=[date for date, _ in events], y=labels,
                                   mode="markers", marker={"size": 10, "color": "#E8B969"},
                                   hovertemplate="%{y}<br>%{x|%Y-%m-%d}<extra></extra>"))
        fig.update_layout(height=110 + 33 * len(set(labels)),
                          margin={"l": 4, "r": 18, "t": 4, "b": 28})
        fig.update_xaxes(type="date", tickformat="%d %b %Y")
        fig.update_yaxes(side="right", fixedrange=True, title=None)
        st.plotly_chart(fig, width="stretch", key=f"events-{symbol}", config={"displayModeBar": False})
        for date, title in events:
            st.text(f"{date} · {title}")
        st.caption("Yahoo Finance · مواعيد واردة من المزوّد وقد تتغير. راجع إعلان الشركة لتأكيد الموعد.")


def show_comparison(symbol, currency):
    with st.expander("مقارنة أداء السهم"):
        directory = BENCHMARKS[currency]
        benchmark = st.selectbox("المؤشر أو صندوق القطاع", directory, format_func=directory.get)
        period = st.selectbox("فترة مقارنة الأداء", ["1mo", "3mo", "1y"], index=1,
                              format_func={"1mo": "شهر", "3mo": "3 أشهر", "1y": "سنة"}.get)
        key = (symbol, benchmark, period)
        if st.button("قارن الأداء"):
            if symbol == benchmark:
                st.session_state.comparison_result = (key, pd.DataFrame())
            else:
                with st.spinner("جارٍ تحميل الإغلاقات اليومية..."):
                    frames, _ = get_history_batch([symbol, benchmark], period, "1d")
                    now = pd.Timestamp.now(tz="UTC")
                    stock, index = [breakouts.completed_bars(frames.get(ticker, pd.DataFrame()), ticker,
                                                            "1d", now) for ticker in (symbol, benchmark)]
                    result = tools.relative_performance(stock, index, symbol, directory[benchmark])
                    st.session_state.comparison_result = (key, result)
        saved = st.session_state.get("comparison_result")
        if not saved or saved[0] != key:
            return
        result = saved[1]
        if result.empty:
            st.info("لم نجد إغلاقين يوميين مشتركين للسهم والمرجع في هذه الفترة. اختر مرجعًا آخر أو فترة أطول.")
            return
        st.line_chart(result)
        a, b = st.columns(2)
        a.metric(symbol, f"{result.iloc[-1, 0] - 100:+.2f}%")
        b.metric(directory[benchmark], f"{result.iloc[-1, 1] - 100:+.2f}%")
        st.caption(f"Yahoo Finance · {result.index[0].date()} إلى {result.index[-1].date()} · أساس 100 في أول يوم مشترك.")


def level_form(owner, symbol, interval, period, frame, defaults, picked=None, *, suggested=None):
    key = f"level-price-{symbol}-{interval}"
    selected_on_chart = (isinstance(picked, dict) and picked.get("scope") == f"{symbol}:{interval}"
                         and picked.get("nonce") != st.session_state.get("last_picked_level"))
    if selected_on_chart:
        price = picked.get("price")
        if isinstance(price, (float, int)) and 0 < price < float("inf"):
            st.session_state[key] = round(price, 4)
        st.session_state.last_picked_level = picked["nonce"]
    mode_key = f"level-mode-{symbol}-{interval}"
    if suggested is not None:
        st.session_state[key] = round(suggested, 4)
        st.session_state[mode_key] = tools.ABOVE
    if key not in st.session_state:
        st.session_state[key] = round(float(frame["Close"].iloc[-1]), 4)
    with st.expander("تنبيه عند مستوى على الشارت", expanded=selected_on_chart or suggested is not None):
        storage_caption(owner)
        st.caption("في الشارت الخفيف اضغط «اختيار مستوى» ثم اضغط السعر على الرسم. يمكنك أيضًا كتابة السعر هنا.")
        with st.form(f"level-form-{symbol}-{interval}"):
            price = st.number_input("سعر المستوى", min_value=0.0, format="%.4f", key=key)
            mode = st.radio("متى يظهر التنبيه؟", tools.LEVEL_MODES, horizontal=True, key=mode_key)
            distance = st.number_input("نسبة الاقتراب من المستوى %", min_value=0.1,
                                       max_value=10.0, value=1.0, step=0.1)
            if st.form_submit_button("حفظ خط التنبيه"):
                if sum(not item["disabled"] and item["result"] is None for item in defaults.values()) >= 25:
                    st.warning("بلغت الحد الأقصى وهو 25 تنبيهًا نشطًا.")
                else:
                    item = tools.make_level(symbol, interval, period, price, mode, distance,
                                            pd.Timestamp.now(tz="UTC")) if price > 0 else None
                    if item is None:
                        st.warning("أدخل سعرًا أكبر من صفر.")
                    else:
                        save(owner, "level", item)
                        st.toast("حُفظ خط التنبيه. يظهر الفحص في تبويب التنبيهات.")
                        st.rerun()


def show_levels(owner, active):
    @st.fragment(run_every="60s" if active else None)
    def render():
        if not active:
            return
        st.subheader("تنبيهات المستويات المرسومة")
        saved = items(owner, "level")
        if not saved:
            st.caption("ارسم مستوى من تبويب الشارت لتتابعه هنا.")
            return
        st.caption("تُفحص شموع Yahoo Finance المكتملة أثناء عرض التبويب. يظهر تنبيه واحد لكل مستوى محفوظ.")
        st.button("حدّث تنبيهات المستويات")
        now = pd.Timestamp.now(tz="UTC")
        groups = {}
        for item in saved.values():
            if not item["disabled"] and item["result"] is None:
                groups.setdefault((item["period"], item["interval"]), set()).add(item["symbol"])
        frames = {}
        for (period, interval), symbols in groups.items():
            data, _ = get_history_batch(sorted(symbols), period, interval)
            for symbol in symbols:
                frames[symbol, period, interval] = breakouts.completed_bars(
                    data.get(symbol, pd.DataFrame()), symbol, interval, now)
        for previous in sorted(saved.values(), key=lambda item: item["at"], reverse=True):
            item = previous
            if not item["disabled"] and item["result"] is None:
                frame = frames[item["symbol"], item["period"], item["interval"]]
                result = tools.matching_bar(frame, item)
                if result:
                    updated = dict(item, result=result)
                    if update(owner, "level", item, updated):
                        item = updated
                elif frame.empty:
                    st.caption(f"{item['symbol']} · تعذّر التحقق من الشموع الحالية.")
            summary = "تحقق الشرط" if item["result"] else ("متوقف" if item["disabled"] else "قيد المتابعة")
            with st.expander(f"{item['symbol']} · {item['price']:,.4f} · {item['mode']} · {summary}"):
                st.caption(f"الفاصل {item['interval']}")
                if item["result"]:
                    st.success(f"الشمعة {item['result']['bar']} · إغلاق {item['result']['close']:,.4f}")
                if not item["disabled"] and item["result"] is None:
                    if st.button("إيقاف التنبيه", key=f"disable-{item['id']}"):
                        update(owner, "level", item, dict(item, disabled=True))
                        st.rerun(scope="app")

    render()


def show_journal(owner, symbol):
    with st.expander("مفكّرة الصفقات الخاصة", expanded=bool(st.session_state.get("journal_snapshot"))):
        storage_caption(owner)
        snapshot = st.session_state.get("journal_snapshot")
        ticker = snapshot["symbol"] if snapshot else symbol
        if snapshot:
            st.caption(f"لقطة الشارت مرفقة · {ticker} · {snapshot['interval']}")
        if ticker:
            with st.form("new_journal", clear_on_submit=True):
                st.text(f"رمز الصفقة {ticker}")
                reason = st.text_area("سبب الدخول والخطة", max_chars=1600)
                if st.form_submit_button("احفظ خطة الصفقة"):
                    if reason.strip():
                        item = dict(id=uuid4().hex, symbol=ticker, reason=reason.strip(),
                                    at=pd.Timestamp.now(tz="UTC").isoformat(), snapshot=snapshot,
                                    review=None)
                        save(owner, "journal", item)
                        st.session_state.pop("journal_snapshot", None)
                        st.rerun()
                    else:
                        st.warning("اكتب سبب الدخول والخطة.")
        saved = sorted(items(owner, "journal").values(), key=lambda item: item["at"], reverse=True)
        if not saved:
            st.caption("احفظ لقطة من الشارت لتوثيق الصفقة قبل الدخول.")
            return
        by_id = {item["id"]: item for item in saved}
        selected = st.selectbox("اختر صفقة للمراجعة", by_id,
                                format_func=lambda key: f"{by_id[key]['symbol']} · {by_id[key]['at'][:19]}")
        item = by_id[selected]
        st.text(item["reason"])
        if item["snapshot"]:
            shot = item["snapshot"]
            currency = "SAR" if item["symbol"].endswith(".SR") else "USD"
            st.caption(f"{shot['source']} · {shot['interval']} · لقطة آخر 60 شمعة عند الحفظ")
            st.plotly_chart(price_chart(tools.restore_snapshot(shot), [], currency),
                            width="stretch", key="journal-price-snapshot")
        if item["review"]:
            st.write(f"**النتيجة** {item['review']['outcome']} · **الالتزام بالخطة** {item['review']['discipline']}")
            st.text(item["review"]["notes"])
        else:
            with st.form(f"review-{selected}"):
                outcome = st.selectbox("نتيجة الصفقة", ["ربح", "خسارة", "تعادل", "لم أنفذها"])
                discipline = st.selectbox("هل التزمت بالخطة؟", ["نعم", "جزئيًا", "لا", "لا ينطبق"])
                mistakes = st.multiselect("أين اختلف التنفيذ عن الخطة؟", decision_tools.JOURNAL_ERRORS)
                notes = st.text_area("ماذا تعلمت؟", max_chars=1600)
                if st.form_submit_button("احفظ المراجعة"):
                    if update(owner, "journal", item,
                              dict(item, review={"outcome": outcome, "discipline": discipline,
                                                 "notes": notes.strip(), "mistakes": mistakes})):
                        st.rerun()
                    else:
                        st.warning("حُدّثت هذه المراجعة في جلسة أخرى.")
