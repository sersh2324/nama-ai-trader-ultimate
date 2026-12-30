from pathlib import Path

import pandas as pd
import pytest

from services import breakouts
from services.backtest import run_backtest


def bars(closes, start="2025-01-01"):
    frame = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 97.0,
                          "Close": closes, "Volume": 1000},
                         index=pd.date_range(start, periods=len(closes)))
    frame["High"] = frame[["Close", "High"]].max(axis=1)
    frame["Low"] = frame[["Close", "Low"]].min(axis=1)
    return frame


@pytest.mark.parametrize("symbol", ["AAPL", "2222.SR"])
def test_wait_confirm_and_fail_before_stop(symbol):
    frame = bars([100] * 21 + [102, 101, 100, 108])
    item = breakouts.make_setup(frame.iloc[:21], symbol, "1y", "1d")
    assert item["state"] == breakouts.OPEN
    assert item["levels"]["trigger"] == 101
    events, warning = breakouts.follow(item, frame, [])
    assert not warning
    assert [e["kind"] for e in events] == [breakouts.ENTRY, breakouts.EXIT]
    assert events[-1]["close"] > item["levels"]["invalidation"]
    same_events, _ = breakouts.follow(item, frame, events)
    assert same_events == events
    initial = breakouts.make_setup(frame.iloc[:22], symbol, "1y", "1d")
    assert initial["state"] == breakouts.ENTRY
    assert initial["levels"]["trigger"] == 101


@pytest.mark.parametrize("later, state", [
    ([96, 102], breakouts.CANCEL),
    ([102, 96], breakouts.STOP),
    ([102, 110], breakouts.TARGET),
    ([100] * 20, breakouts.EXPIRED),
])
def test_other_outcomes(later, state):
    frame = bars([100] * 21 + later)
    item = breakouts.make_setup(frame.iloc[:21], "AAPL", "1y", "1d")
    events, _ = breakouts.follow(item, frame, [])
    assert events[-1]["kind"] == state


@pytest.mark.parametrize("symbol, day, before, after", [
    ("AAPL", "2026-11-27", "17:59", "18:00"),
    ("2222.SR", "2026-12-06", "12:19", "12:20"),
])
def test_excludes_day_bar_before_local_exchange_close(symbol, day, before, after):
    frame = bars([100], day)
    assert breakouts.completed_bars(frame, symbol, "1d", pd.Timestamp(f"{day}T{before}Z")).empty
    assert len(breakouts.completed_bars(frame, symbol, "1d", pd.Timestamp(f"{day}T{after}Z"))) == 1


@pytest.mark.parametrize("symbol, start, end, time", [
    ("AAPL", "2026-11-23", "2026-11-27", "18:00"),  # U.S. early close
    ("AAPL", "2026-01-19", "2026-01-23", "21:00"),  # First day is a holiday
    ("2222.SR", "2026-12-06", "2026-12-10", "12:20"),
])
def test_weekly_bar_ends_at_the_last_session_close(symbol, start, end, time):
    frame = bars([100], start)
    close = pd.Timestamp(f"{end}T{time}Z")
    assert breakouts.completed_bars(frame, symbol, "1wk", close - pd.Timedelta(seconds=1)).empty
    assert breakouts.completed_bars(frame, symbol, "1wk", close).equals(frame)


def test_preserves_recorded_event_when_anchor_is_unavailable():
    frame = bars([100] * 21 + [102])
    item = breakouts.make_setup(frame, "AAPL", "1y", "1d")
    previous = breakouts.initial_events(item)
    updated, warning = breakouts.follow(item, frame.iloc[:-1], previous)
    assert updated == previous and warning


def test_backtest_fills_exit_at_next_open_and_charges_costs():
    frame = bars([100] * 65 + [102, 102, 100, 98, 101])
    frame.iloc[66, frame.columns.get_loc("Open")] = 101.2
    frame.iloc[68, frame.columns.get_loc("Open")] = 98.0
    trades, stats = run_backtest(frame, breakouts.KEY, fee_pct=0.2, slippage_pct=0.1)
    assert stats["trades"] == 1
    trade = trades.iloc[0]
    assert trade["reason"] == breakouts.EXIT
    assert trade["entry_date"] == str(frame.index[66])
    assert trade["exit_date"] == str(frame.index[68])
    assert trade["exit"] == 98.0
    assert trade["return_pct"] == pytest.approx((98.0 / 101.2 - 1) * 100 - 0.3)


def test_app_opens_breakout_chart_and_compares_markets(monkeypatch, tmp_path):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from services import alpaca_data, market_data, portfolio, universe
    from services.chart_status import market_calendar

    frame = bars([100] * 65 + [102, 102, 100, 98, 101])
    frame.iloc[66, frame.columns.get_loc("Open")] = 101.2
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(universe, "discover_us", lambda: ({"AAPL": "Apple"}, []))
    monkeypatch.setattr(universe, "discover_sa", lambda: ({"2222.SR": "أرامكو"}, []))
    def history(symbol, *_):
        calendar = market_calendar("XSAU" if symbol.endswith(".SR") else "XNYS")
        now = pd.Timestamp.now(tz="UTC")
        session = calendar.date_to_session(pd.Timestamp(now.date()), direction="previous")
        if calendar.session_close(session) > now:
            session = calendar.previous_session(session)
        prices = frame.copy()
        prices.index = calendar.sessions_window(session, -len(prices))
        return prices

    monkeypatch.setattr(market_data, "get_history_batch",
                        lambda symbols, *_: ({s: history(s) for s in symbols}, []))
    monkeypatch.setattr(market_data, "get_history", history)
    monkeypatch.setattr(market_data, "get_fundamentals_news", lambda *_: ({}, []))
    monkeypatch.setattr(alpaca_data, "get_alpaca_history", lambda *_: (pd.DataFrame(), None))

    st.cache_data.clear()
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    click("🔎 بدء فحص الفرص")
    click("تابع الفرصة في التنبيهات")
    assert len(app.session_state["breakout_tracking"]) == 1
    click("فتح الفرصة في الشارت الرئيسي")
    assert app.session_state["chart_breakout"]["symbol"] == "AAPL"
    assert app.session_state["workspace_tab"] == "الشارت"
    assert any("مستويات فرصة اختراق المقاومة" in widget.value for widget in app.info)
    app.button(key="backtest_chart_opportunity").click().run()
    assert not app.exception
    assert app.session_state.workspace_tab == "المزيد"
    assert app.session_state.more_tab == "الاختبار التاريخي"
    assert app.selectbox(key="bt_sym").value == "AAPL"
    assert app.selectbox(key="bt_strategy").value == breakouts.KEY
    assert app.selectbox(key="bt_interval").value == "1d"
    click("إغلاق عرض الفرصة")
    strategy = next(widget for widget in app.selectbox if widget.label == "استراتيجية الاختبار")
    strategy.select(breakouts.KEY).run()
    comparison = next(widget for widget in app.checkbox if widget.label.startswith("مقارنة سجل"))
    comparison.check().run()
    click("تشغيل الاختبار التاريخي")
    rows = app.session_state["bt_comparison"][1]
    assert [r["السهم"] for r in rows] == ["2222.SR", "AAPL"]
    assert [r["عدد الصفقات"] for r in rows] == [1, 1]


def test_manual_exit_history_keeps_partial_and_full_rows_after_closing(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest

    from services import portfolio, position_alerts, position_alerts_ui

    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "exit-history.db")
    when = pd.Timestamp("2025-01-02T15:00:00Z")
    items = [position_alerts.make_position(symbol, "الأمريكي", 4, 100, 95, 110, 2, when)
             for symbol in ("AAPL", "MSFT")]
    monkeypatch.setattr(position_alerts, "positions", lambda _: items)
    monkeypatch.setattr(position_alerts_ui, "position_prices",
                        lambda _: (pd.DataFrame(), "مصدر اختبار"))
    monkeypatch.setattr(position_alerts, "exit_signal",
                        lambda item, *_: ("الهدف", 2, when, 110) if item["symbol"] == "AAPL"
                        else ("الوقف", 4, when, 94))
    app = AppTest.from_string("""
from services.position_alerts_ui import show_position_alerts
show_position_alerts("test-owner", edit=False, active=True)
""").run()
    assert not app.exception
    assert set(app.dataframe[0].value["الإشارة"]) == {"خروج جزئي", "خروج كامل"}
    items.clear()
    app.run()
    assert not app.exception
    assert len(app.dataframe[0].value) == 2
