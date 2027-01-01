"""Explain scanner coverage and let the operator probe a stable Saudi sample."""

from collections import Counter

import pandas as pd
import streamlit as st

from services import breakouts, signal_quality
from services.market_data import get_history_batch

STAGES = {
    "match": "طابق الشروط",
    "no_match": "فُحص ولم يطابق",
    "missing": "تاريخ غير متاح من المزوّد",
    "incomplete": "لا توجد شموع مكتملة",
    "stale": "أحدث شمعة متقادمة",
    "unusable": "تعذّر التحقّق من الشموع",
    "error": "تعذّر التقييم",
}
READY = {"match", "no_match"}
SAUDI_SAMPLE = {
    "2222.SR": "تاسي", "1120.SR": "تاسي", "2010.SR": "تاسي",
    "9560.SR": "نمو", "9576.SR": "نمو", "9596.SR": "نمو",
}


def stage_for(closed, quality, *, has_history):
    if quality.usable:
        return "no_match"
    if closed.empty:
        return "incomplete" if has_history else "missing"
    return "stale" if quality.status.startswith("الشموع متقادمة") else "unusable"


def summary(stages):
    counts = Counter(stages)
    return " · ".join(f"{label} ({counts[stage]})" for stage, label in STAGES.items() if counts[stage])


def show_summary(stages, health, received):
    counts = Counter(stages.values())
    available = sum(counts[stage] for stage in READY)
    with st.container(border=True, key="nama_scan_summary"):
        a, b, c = st.columns(3)
        a.metric("الرموز المطلوبة", len(stages))
        b.metric("السجلات الصالحة للفحص", available)
        c.metric("الرموز المطابقة", counts["match"])
        st.caption(f"وصل سجل سعري لـ {len(received)} من {len(stages)} رمزًا.")
        exceptions = summary(stage for stage in stages.values() if stage != "match")
        if exceptions:
            st.caption(exceptions)
        if available == 0:
            st.warning("تعذّر تقييم هذه الدفعة من البيانات المتاحة.")
        elif counts["match"] == 0:
            st.info("السجلات الصالحة للفحص لم تطابق إعدادات الفرص الحالية.")
        with st.expander("تفاصيل أسباب الاستبعاد"):
            st.dataframe([{"الرمز": symbol, "الحالة": STAGES[stage], "التفاصيل": health.get(symbol, "")}
                          for symbol, stage in stages.items()], hide_index=True, width="stretch")


def sample_rows(histories, now):
    rows = []
    for symbol, market in SAUDI_SAMPLE.items():
        raw = histories.get(symbol, pd.DataFrame())
        closed = breakouts.completed_bars(raw, symbol, "1d", now)
        quality = signal_quality.assess(symbol, "1d", closed, now)
        rows.append({"السوق": market, "الرمز": symbol, "الشموع المستلمة": len(raw),
                     "آخر جلسة مكتملة": str(closed.index[-1].date()) if not closed.empty else "—",
                     "الحالة": quality.status})
    return rows


def show_saudi_sample():
    with st.expander("فحص عينة ثابتة من تاسي ونمو"):
        if st.button("افحص عينة تاسي ونمو الآن"):
            with st.spinner("جارٍ مقارنة آخر شمعة يومية مع تقويم السوق…"):
                histories, _ = get_history_batch(list(SAUDI_SAMPLE), "1mo", "1d")
                now = pd.Timestamp.now(tz="UTC")
                st.session_state.saudi_sample = now, sample_rows(histories, now)
        saved = st.session_state.get("saudi_sample")
        if saved:
            checked, rows = saved
            st.caption(f"Yahoo Finance · {checked.tz_convert('Asia/Riyadh'):%d/%m/%Y %H:%M} بتوقيت الرياض")
            st.dataframe(rows, hide_index=True, width="stretch")
