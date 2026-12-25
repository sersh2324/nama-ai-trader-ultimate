from pathlib import Path

import pandas as pd
import pytest

from services import market_data, portfolio, workspace_tools as tools


def price_frame():
    prices = pd.Series([100.0, 102.0, 104.0], index=pd.date_range("2025-01-05", periods=3))
    return pd.DataFrame(dict(Open=prices, High=prices + 1, Low=prices - 1,
                             Close=prices, Volume=100))


@pytest.mark.parametrize("mode, level, expected", [
    (tools.TOUCH, 101.0, "2025-01-06"), (tools.APPROACH, 103.0, "2025-01-06"),
    (tools.ABOVE, 102.0, "2025-01-07"), (tools.BELOW, 103.0, "2025-01-06"),
])
def test_alert_ignores_bars_before_registration(mode, level, expected):
    item = tools.make_level("2222.SR", "1d", "2y", level, mode, 1.0,
                            pd.Timestamp("2025-01-05T14:30:00+03:00"))
    result = tools.matching_bar(price_frame(), item)
    assert result["bar"].startswith(expected)


def test_storage_separates_owners_and_rejects_stale_updates(monkeypatch, tmp_path):
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "workspace.db")
    monkeypatch.delenv("NAMA_DATABASE_URL", raising=False)
    original = {"id": "A", "snapshot": tools.chart_snapshot(price_frame(), "AAPL", "1d", "Test"),
                "review": None}
    tools.save("one", "journal", original)
    assert tools.records("two", "journal") == {}
    assert tools.records("one", "level") == {}
    retrieved = tools.records("one", "journal")["A"]
    assert tools.restore_snapshot(retrieved["snapshot"])["Close"].tolist() == [100, 102, 104]
    done = dict(original, review="ربح")
    assert tools.replace("one", "journal", original, done)
    assert not tools.replace("one", "journal", original, dict(original, review="خسارة"))
    assert tools.records("one", "journal")["A"]["review"] == "ربح"


def test_comparison_rebases_on_first_shared_day():
    stock, benchmark = price_frame(), price_frame().iloc[1:].copy()
    benchmark["Close"] = [50, 55]
    plotted = tools.relative_performance(stock, benchmark, "S", "B")
    assert plotted.index[0] == stock.index[1]
    assert plotted.iloc[0].tolist() == [100, 100]
    assert plotted.iloc[-1]["B"] == pytest.approx(110)


def test_calendar_supplies_multiple_possible_earnings_dates(monkeypatch):
    from datetime import date
    from types import SimpleNamespace

    monkeypatch.setattr(market_data.yf, "Ticker", lambda _: SimpleNamespace(calendar={
        "Earnings Date": [date(2026, 12, 10), date(2026, 12, 11)], "Dividend Date": None}))
    assert market_data.get_company_calendar("AAPL") == [
        ("2026-12-10", "إعلان النتائج"), ("2026-12-11", "إعلان النتائج")]


def test_mobile_chart_saves_level_and_journal_snapshot(monkeypatch, tmp_path):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    from services import alpaca_data, universe

    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "workspace.db")
    monkeypatch.setattr(universe, "discover_us", lambda: ({"AAPL": "Apple"}, []))
    monkeypatch.setattr(market_data, "get_history", lambda *_: price_frame())
    monkeypatch.setattr(alpaca_data, "get_alpaca_history", lambda *_: (pd.DataFrame(), None))
    st.cache_data.clear()
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    app.toggle(key="chart_simple").set_value(True).run()
    assert not app.exception
    assert any("ملخّص السهم" in element.value for element in app.markdown)
    click("حفظ خط التنبيه")
    assert len(app.session_state["guest_workspace_level"]) == 1
    click("احفظ لقطة في مفكّرة الصفقات")
    assert app.session_state.workspace_tab == "متابعتي"
    assert app.session_state.follow_tab == "المحفظة"
    next(box for box in app.text_area if box.label == "سبب الدخول والخطة").set_value("خطة الاختبار")
    click("احفظ خطة الصفقة")
    note = next(iter(app.session_state["guest_workspace_journal"].values()))
    assert note["reason"] == "خطة الاختبار"
    assert len(tools.restore_snapshot(note["snapshot"])) == 3
