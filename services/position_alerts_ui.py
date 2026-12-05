"""Portfolio forms and in-app alerts for manual positions."""

from datetime import datetime, timezone

import pandas as pd
import streamlit as st

from services import position_alerts, workspace_tools_ui as storage
from services.alpaca_data import get_alpaca_history
from services.market_data import get_history


@st.cache_data(ttl=60, show_spinner=False)
def position_prices(symbol):
    frame, feed = get_alpaca_history(symbol, "5d", "5m")
    if frame.empty:
        return get_history(symbol, "5d", "5m"), "Yahoo Finance · قد تتأخر"
    return frame, f"Alpaca · {feed.upper()}"


def show_position_alerts(owner, *, edit, active):
    if not active:
        return
    st.subheader("تنبيهات خروج المراكز اليدوية")
    guest = st.session_state.setdefault("guest_positions", {})
    if edit:
        st.caption("تابع مركز شراء سجلته يدويًا. قيّم الوقف والهدف على إغلاق شموع 5 دقائق بعد التسجيل.")
        if not owner:
            st.caption("المراكز التي تسجّلها كضيف تُحفظ في هذه الجلسة.")
        with st.expander("تسجيل مركز مفتوح للمتابعة"):
            with st.form("manual_exit_position"):
                market = st.selectbox("سوق المركز", ["الأمريكي", "السعودي"])
                symbol = st.text_input("رمز المركز")
                a, b = st.columns(2)
                qty = a.number_input("الكمية المفتوحة", min_value=0.0, format="%.4f", value=0.0)
                entry = b.number_input("سعر الدخول الفعلي", min_value=0.0, format="%.4f", value=0.0)
                stop = a.number_input("سعر الوقف", min_value=0.0, format="%.4f", value=0.0)
                target = b.number_input("سعر الهدف", min_value=0.0, format="%.4f", value=0.0)
                partial = st.number_input("كمية الخروج عند الهدف", min_value=0.0, format="%.4f", value=0.0)
                if st.form_submit_button("حفظ المركز للمتابعة"):
                    try:
                        item = position_alerts.make_position(symbol, market, qty, entry, stop,
                                                             target, partial, datetime.now(timezone.utc))
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        if owner:
                            position_alerts.save(owner, item)
                        else:
                            guest[item["id"]] = item
                        st.success("حُفظ المركز. تبدأ المتابعة من وقت التسجيل.")

    @st.fragment(run_every="1m")
    def render():
        items = position_alerts.positions(owner) if owner else [
            item for item in guest.values() if item["remaining"] > 0]
        history = (storage.items(owner, "manual_exit") if owner else
                   st.session_state.setdefault("manual_exit_history", {}).setdefault(owner, {}))
        if items:
            st.caption("تُراجع أحدث خمسة أيام من الأسعار أثناء عرض هذا التبويب. حدّث الكمية بعد التنفيذ اليدوي.")
        else:
            st.info("لا توجد مراكز مفتوحة للمتابعة. سجّل المركز في تبويب المحفظة.")
        for item in sorted(items, key=lambda entry: entry["opened_at"], reverse=True):
            remaining = item["remaining"]
            frame, source = position_prices(item["symbol"])
            signal = position_alerts.exit_signal(item, frame, datetime.now(timezone.utc))
            with st.expander(f"{item['symbol']} · المتبقي {remaining:g}", expanded=bool(signal)):
                st.caption(f"دخول {item['entry']:g} · وقف {item['stop']:g} · هدف {item['target']:g} · {source}")
                if signal:
                    reason, amount, closed_at, close = signal
                    scope = "كامل" if amount == remaining else "جزئي"
                    st.warning(f"تنبيه خروج {scope} · {amount:g} سهم · {reason} ({close:g})")
                    st.caption(f"وقت إغلاق شمعة الإشارة · {closed_at}")
                    key = f"{item['id']}:{closed_at.isoformat()}:{reason}"
                    if key not in history:
                        event = {"id": key, "السهم": item["symbol"], "الإشارة": f"خروج {scope}",
                                 "الكمية": amount, "وقت إغلاق الشمعة": closed_at.isoformat(),
                                 "الإغلاق": close, "السبب": reason}
                        if owner:
                            storage.save(owner, "manual_exit", event)
                        elif len(history) >= 200:
                            del history[next(iter(history))]
                        history[key] = event
                elif frame.empty:
                    st.info("تعذّر جلب أسعار هذا المركز.")
                else:
                    st.info("لا توجد إشارة خروج في الشموع المكتملة المتاحة بعد التسجيل.")
                if edit:
                    with st.form(f"manual_exit_{item['id']}", clear_on_submit=True):
                        sold = st.number_input("الكمية التي بعتها يدويًا", min_value=0.0,
                                               max_value=remaining, format="%.4f", value=0.0)
                        if st.form_submit_button("تحديث الكمية المتبقية"):
                            try:
                                if owner:
                                    changed = position_alerts.record_reduction(owner, item, sold)
                                else:
                                    item["remaining"] = position_alerts.next_remaining(item, sold)
                                    changed = True
                            except ValueError as exc:
                                st.error(str(exc))
                            else:
                                if changed:
                                    st.rerun()
                                st.warning("تغيّر المركز في جلسة أخرى. حدّث الصفحة قبل إعادة المحاولة.")

        if not edit and history:
            with st.expander("سجل تنبيهات خروج المراكز اليدوية"):
                storage.storage_caption(owner)
                table = pd.DataFrame(history.values()).drop(columns="id").sort_values(
                    "وقت إغلاق الشمعة", key=lambda values: pd.to_datetime(values, utc=True, format="ISO8601"),
                    ascending=False)
                st.dataframe(table, hide_index=True, width="stretch")

    render()
