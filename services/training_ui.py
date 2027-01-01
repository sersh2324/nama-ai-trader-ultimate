"""Guided first decision and the session's simulated portfolio."""

import pandas as pd
import streamlit as st

from services import breakouts, training, usage
from services.charts import price_chart


def _controls(account, symbol, currency, price, source, at, *, key, eligible=True, can_sell=None):
    held, _ = account["positions"].get(symbol, (0, 0))
    cash, holding = st.columns(2)
    cash.metric("الرصيد التدريبي", f"{account['cash']:,.2f} {currency}")
    holding.metric("الأسهم المملوكة تجريبيًا", held)
    with st.form(f"paper_form_{key}", border=False, enter_to_submit=False):
        quantity = st.number_input("الكمية التدريبية", min_value=1, max_value=100_000, step=1)
        buy, sell = st.columns(2)
        buying = buy.form_submit_button("شراء تدريبي", disabled=not eligible, width="stretch")
        selling = sell.form_submit_button("بيع تدريبي", disabled=not held or not (
            eligible if can_sell is None else can_sell), width="stretch")
    if buying or selling:
        try:
            return training.fill(account, symbol, "شراء" if buying else "بيع", int(quantity), price, source, at)
        except ValueError as exc:
            st.info(str(exc))
    return None


def start_first_opportunity(owner):
    if not st.session_state.get("training_started"):
        usage.record(owner, "demo_open")
        st.session_state.training_started = True
    st.session_state.training_visible = True


def show_first_opportunity(owner, *, from_home=False):
    panel = st.container(border=True, key="nama_training") if from_home else st.expander("جرّب أول فرصة")
    with panel:
        if from_home:
            with st.container(horizontal=True):
                st.subheader("جرّب أول فرصة")
                st.button("إخفاء المثال", on_click=st.session_state.__setitem__,
                          args=("training_visible", False))
        st.caption("مثال بأسعار تعليمية ثابتة يمكنك تجربته في أي وقت.")
        if not st.session_state.get("training_started"):
            if not st.button("ابدأ المثال التدريبي", type="primary"):
                return
            start_first_opportunity(owner)
        market = st.radio("سوق المثال", ("السعودي", "الأمريكي"), horizontal=True, key="training_market")
        currency = "SAR" if market == "السعودي" else "USD"
        symbol = "مثال سعودي" if market == "السعودي" else "مثال أمريكي"
        lessons = st.session_state.setdefault("first_opportunity_lessons", {})
        state = lessons.setdefault(market, {"end": training.FIRST_BAR, "account": training.new_account(), "waits": []})
        frame = training.example(market)
        visible = frame.iloc[:state["end"]]
        # Keep the original resistance and stop as the visible history advances.
        levels = breakouts.setup_levels(frame.iloc[:training.FIRST_BAR])
        close = visible["Close"].iloc[-1]
        final_bar = state["end"] == len(frame)
        st.plotly_chart(price_chart(visible, [], currency, levels=levels, title=symbol),
                        width="stretch", key=f"training_chart_{currency}")
        trigger, ceiling = levels["trigger"], levels["entry_ceiling"]
        st.write(f"**آخر إغلاق {close:.2f}** · المقاومة {trigger:.2f} · "
                 f"نطاق الدخول {trigger:.2f}–{ceiling:.2f} · الوقف {levels['invalidation']:.2f}")
        confirmed = trigger < close <= ceiling
        if confirmed:
            st.caption("إغلاق المثال داخل نطاق الدخول. اختر قرارك التدريبي ثم اكشف الشمعة التالية.")
        else:
            st.caption("الشراء متاح في المثال عندما يكون الإغلاق فوق المقاومة وداخل النطاق.")
        stamp = visible.index[-1].tz_convert("Asia/Riyadh").strftime("%H:%M")
        account = state["account"]
        held = account["positions"].get(symbol, (0, 0))[0]
        updated = _controls(account, symbol, currency, close, "بيانات تدريبية", stamp, key=f"demo_{currency}",
                            eligible=confirmed, can_sell=bool(held))
        if updated:
            state["account"] = updated
            usage.record(owner, "demo_decision")
            st.rerun()
        if st.button("انتظر واكشف الشمعة التالية", disabled=final_bar):
            state["waits"].append({"الشمعة": stamp, "الإغلاق": close})
            state["end"] += 1
            usage.record(owner, "demo_decision")
            st.rerun()
        if final_bar:
            st.caption("اكتمل المثال. تقدر تراجع القرارات أو تسجّل بيعًا تدريبيًا بالشمعة الأخيرة.")
            if from_home:
                next_scan, next_symbol = st.columns(2)
                next_scan.button("انتقل لفحص السوق", type="primary", on_click=st.session_state.__setitem__,
                                 args=("workspace_tab", "الفرص"))
                next_symbol.button("افتح شارت سهم واحفظه", on_click=st.session_state.__setitem__,
                                   args=("workspace_tab", "الشارت"))
        if account["fills"] or state["waits"]:
            with st.expander("مراجعة قرارات المثال"):
                st.metric("قيمة الحساب بسعر الشمعة المعروضة", f"{account['cash'] + held * close:,.2f} {currency}")
                if account["fills"]:
                    st.dataframe(account["fills"], hide_index=True, width="stretch")
                if state["waits"]:
                    st.caption("شموع اخترت الانتظار عندها")
                    st.dataframe(state["waits"], hide_index=True, width="stretch")


def show_paper(owner, symbol, currency, price, source, stamp, *, eligible):
    with st.expander("محفظة تدريب بسعر الشارت"):
        st.caption("محفظة افتراضية لهذه الجلسة. تُسجّل العملية يدويًا بسعر الشارت المعروض قبل التكاليف.")
        st.caption(f"{source} · آخر سعر {price:,.4f} {currency} · {stamp} بتوقيت الرياض")
        accounts = st.session_state.setdefault("paper_accounts", {})
        account = accounts.setdefault(currency, training.new_account())
        now = pd.Timestamp.now(tz="UTC")
        if st.button("ثبّت السعر للتدريب", disabled=not eligible):
            st.session_state.paper_quote = (symbol, price, source, stamp, now)
        frozen = st.session_state.get("paper_quote")
        valid = (eligible and frozen is not None and frozen[0] == symbol
                 and now - frozen[-1] <= pd.Timedelta(minutes=1))
        if valid:
            _, price, source, stamp, _ = frozen
            st.caption(f"السعر المثبت {price:,.4f} {currency} · صالح للتسجيل التدريبي لمدة دقيقة.")
        if not eligible:
            st.caption("يتاح تسجيل العملية عند توفر سعر صالح أثناء الجلسة الرئيسية.")
        updated = _controls(account, symbol, currency, price, source, stamp, key="chart", eligible=valid)
        if updated:
            accounts[currency] = updated
            usage.record(owner, "paper_trade")
            st.rerun()
        if account["positions"]:
            st.dataframe([{"السهم": ticker, "الكمية": qty, "متوسط التكلفة": round(cost / qty, 4)}
                          for ticker, (qty, cost) in account["positions"].items()],
                         hide_index=True, width="stretch")
        if account["fills"]:
            st.dataframe(account["fills"][:15], hide_index=True, width="stretch")
