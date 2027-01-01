from pathlib import Path

import pandas as pd
import pytest

from services import breakouts, decision_tools as tools, decision_ui, portfolio, workspace_tools
from services.backtest import run_backtest
from services.breakout_ui import tracked_opportunities, tracking_payload


def price_bars(closes, start="2025-01-06"):
    frame = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 97.0,
                          "Close": closes, "Volume": 1000.0},
                         index=pd.bdate_range(start, periods=len(closes)))
    frame["High"] = frame[["Close", "High"]].max(axis=1)
    frame["Low"] = frame[["Close", "Low"]].min(axis=1)
    return frame


def test_review_opens_signal_candle_from_frozen_history():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_string("""
import pandas as pd
from services.decision_ui import show_backtest_candle
index = pd.date_range("2025-01-06", periods=3)
bars = pd.DataFrame({"Open": [100, 102, 103], "High": [103, 103, 105],
                     "Low": [99, 101, 102], "Close": [102, 103, 104], "Volume": [500, 600, 500]},
                    index=index)
trades = pd.DataFrame([{"signal_date": str(index[0]), "signal_reason": "اختبار الإشارة",
                        "entry_date": str(index[1]), "exit_trigger_date": str(index[1]),
                        "exit_date": str(index[2]), "entry": 102, "exit": 103,
                        "reason": "تحقق الهدف", "return_pct": 0.98}])
show_backtest_candle(trades, bars, "AAPL")
""").run()
    next(button for button in app.button if button.label == "اعرض شمعة صفقة المحاكاة").click().run()
    assert not app.exception
    assert any("2025-01-06" in item.value and "اختبار الإشارة" in item.value for item in app.caption)
    assert len(app.get("plotly_chart")) == 1


def test_closed_bar_selection_never_includes_prices_after_cutoff():
    frame = price_bars([100, 101, 102, 103])
    completed = breakouts.completed_bars(frame, "AAPL", "1d",
                                         pd.Timestamp("2025-01-07T18:00:00Z"))
    assert completed["Close"].tolist() == [100]


def test_backtest_inputs_freeze_only_closed_bars(monkeypatch):
    from streamlit.testing.v1 import AppTest

    history = price_bars([100, 101, 102])
    history.index = pd.to_datetime(["2025-01-06", "2025-01-07", "2099-01-01"])
    monkeypatch.setattr(decision_ui, "get_history", lambda *_: history)
    app = AppTest.from_string("""
import streamlit as st
from services.decision_ui import backtest_bars

st.write(backtest_bars("AAPL", "1y", "1d")["Close"].tolist())
""").run()
    assert not app.exception
    assert app.json[0].value == "[100, 101]"


@pytest.mark.parametrize("symbol", ["AAPL", "2222.SR"])
def test_retest_requires_closed_recovery_and_invalidates_after_failure(symbol):
    frame = price_bars([100] * 65 + [102, 101.7, 101.6, 100])
    frame.loc[frame.index[66], "Low"] = 100.8
    item = breakouts.make_retest(frame.iloc[:67], symbol, "1y", "1d")
    assert item["strategy"] == breakouts.RETEST
    assert item["levels"]["trigger"] == 101
    assert breakouts.make_retest(frame.iloc[:68], symbol, "1y", "1d") is None
    failed = frame.copy()
    failed.loc[failed.index[66], "Close"] = 100
    assert breakouts.make_retest(failed.iloc[:68], symbol, "1y", "1d") is None


def test_backtest_retest_and_delayed_breakout_use_different_entry_candles():
    frame = price_bars([100] * 65 + [102, 101.8, 101.7, 100, 98, 100])
    frame.loc[frame.index[[66, 67]], "Open"] = 101.5
    frame.loc[frame.index[66], "Low"] = 100.9
    normal, _ = run_backtest(frame, breakouts.KEY)
    delayed, _ = run_backtest(frame, breakouts.KEY, entry_delay=1)
    retest, _ = run_backtest(frame, breakouts.RETEST)
    assert normal.iloc[0]["entry_date"] == str(frame.index[66])
    assert delayed.iloc[0]["entry_date"] == str(frame.index[67])
    assert retest.iloc[0]["signal_date"] == str(frame.index[66])
    assert retest.iloc[0]["reason"] == breakouts.EXIT
    frame.loc[frame.index[66], "Close"] = 100
    _, result = run_backtest(frame, breakouts.KEY, entry_delay=1)
    assert result["trades"] == 0


def test_chart_checklist_and_profile():
    frame = price_bars([100] * 25 + [102])
    frame.loc[frame.index[-1], "Volume"] = 2300
    levels = breakouts.setup_levels(frame.iloc[:-1])
    assert tools.decision_checks(levels, breakouts.ENTRY, 101.5, 10, 50) == (True, True, True)
    assert tools.decision_checks(levels, breakouts.OPEN, 103, 10, 10) == (False, False, False)
    profile = tools.volume_profile(frame, 8)
    assert profile["الحجم"].sum() == pytest.approx(frame["Volume"].sum())
    assert tools.volume_ratio(frame) == pytest.approx(2.3)
    assert decision_ui.filter_matches(frame, 80, (75, 2, 1))
    assert not decision_ui.filter_matches(frame, 80, (75, 3, 1))


@pytest.mark.parametrize(("symbol", "days", "now"), [
    ("AAPL", ["2025-01-06", "2025-01-07"], "2025-01-07T21:15:00Z"),
    ("2222.SR", ["2025-01-05", "2025-01-06"], "2025-01-06T12:20:00Z"),
])
def test_market_breadth_rejects_old_quotes(symbol, days, now):
    frame = price_bars([100, 103])
    frame.index = pd.to_datetime(days)
    assert tools.latest_session_close_move(frame, symbol, pd.Timestamp(now)) == pytest.approx(3)
    assert tools.latest_session_close_move(frame, symbol, pd.Timestamp(now) + pd.Timedelta(days=1)) is None


def test_sector_activity_calculates_each_market_share_and_keeps_missing_volume_visible():
    cols = ["السوق", "القطاع", "التغير %", "تقدير قيمة التداول"]
    rows = pd.DataFrame([
        ("السعودي", "طاقة", 2, 600), ("السعودي", "طاقة", -1, None),
        ("السعودي", "تقنية", 1, 400), ("الأمريكي", "طاقة", 1, 1200),
    ], columns=cols).to_dict("records")
    result = tools.sector_activity(rows).set_index(["السوق", "القطاع"])
    saudi_energy = result.loc[("السعودي", "طاقة")]
    assert saudi_energy["عدد الأسهم"] == 2 and saudi_energy["أسهم لها حجم"] == 1
    assert saudi_energy["حصة التداول في العينة %"] == 60
    assert result.loc[("الأمريكي", "طاقة"), "حصة التداول في العينة %"] == 100


def test_tracking_reopens_from_private_store_and_journal_accepts_old_reviews(monkeypatch, tmp_path):
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "tools.db")
    frame = price_bars([100] * 22)
    item = breakouts.make_setup(frame, "2222.SR", "2y", "1d")
    payload = tracking_payload(item, [])
    workspace_tools.save("user-one", "breakout", payload)
    assert tracked_opportunities("user-two") == {}
    assert next(iter(tracked_opportunities("user-one").values()))[0] == item
    summary = tools.journal_summary([
        {"review": {"outcome": "خسارة", "discipline": "جزئيًا", "mistakes": ["دخول قبل التأكيد"]}},
        {"review": {"outcome": "ربح", "discipline": "نعم"}},
        {"review": {"outcome": "لم أنفذها", "discipline": "لا ينطبق"}},
        {"review": None},
    ])
    assert summary["executed"] == 2
    assert summary["mistakes"]["دخول قبل التأكيد"] == 1


def test_decision_replay_and_export_through_streamlit(monkeypatch, tmp_path):
    import streamlit as st
    from streamlit.testing.v1 import AppTest
    from services import alpaca_data, market_data, universe

    frame = price_bars([100] * 65 + [102, 101.7, 100, 99, 100])
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "workspace.db")
    monkeypatch.setattr(market_data, "get_history", lambda *_: frame)
    monkeypatch.setattr(decision_ui, "get_history", lambda *_: frame)
    monkeypatch.setattr(alpaca_data, "get_alpaca_history", lambda *_: (pd.DataFrame(), None))
    monkeypatch.setattr(universe, "discover_us", lambda: ({"AAPL": "Apple"}, []))
    st.cache_data.clear()
    app = AppTest.from_file(Path(__file__).resolve().parents[1] / "app.py").run()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    next(button for button in app.button if button.label == "افتح شارت السهم").click().run()
    click("حدّث خريطة القرار")
    assert any(metric.label == "ساعة" and metric.value for metric in app.metric)
    click("عرض ٥ دقائق")
    assert app.radio(key="chart_quick_interval").value == "5m"
    next(box for box in app.checkbox if box.label == "جهّز لقطة للمشاركة").check().run()
    assert not app.exception
    click("حمّل سجل إعادة التشغيل")
    assert any("شمعة 1 من" in item.value for item in app.caption)
    click("الشمعة التالية")
    assert any("شمعة 2 من" in item.value for item in app.caption)
    click("إعادة من البداية")
    next(toggle for toggle in app.toggle if toggle.label == "درّبني على تأكيد الاختراق").set_value(True).run()
    answer = next(radio for radio in app.radio if radio.label.startswith("كيف ستتغيّر الحالة"))
    from services.breakouts import ENTRY
    answer.set_value(ENTRY).run()
    click("اكشف الشمعة وصحّح إجابتي")
    assert any("الحالة:" in item.value for item in app.markdown)
    assert any("شمعة 2 من" in item.value for item in app.caption)
    event_date = frame.index[-1].date()
    app.session_state.replay_event = ("AAPL", event_date)
    app.run()
    assert not app.exception
    assert app.selectbox(key="replay_interval").value == "1d"
    assert app.selectbox(key="replay-date-AAPL-1d").value == frame.index[-2].date()
    assert any(toggle.value for toggle in app.toggle if toggle.label == "درّبني على تأكيد الاختراق")


def test_saved_filters_today_grid_and_two_market_stress(monkeypatch, tmp_path):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    frame = price_bars([100] * 65 + [102, 101.8, 101.7, 100, 98, 101.2])
    frame.loc[frame.index[[66, 67]], "Open"] = 101.5
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "extended.db")
    monkeypatch.setattr(decision_ui, "get_history", lambda *_: frame)
    st.cache_data.clear()

    app = AppTest.from_string("""
from services import decision_ui
from services.breakouts import KEY
import pandas as pd
import streamlit as st

decision_ui.scanner_filter(None, "الأمريكي", {"scanner_style": "سوينغ"})
if "market_scan_samples" not in st.session_state:
    frame = decision_ui.get_history("AAPL", "1y", "1d")
    decision_ui.register_scan({"AAPL": frame}, "1d", "1y", pd.Timestamp.now(tz="UTC"),
                              ["AAPL"], ["الأمريكي"])
decision_ui.show_today({})
decision_ui.show_grid(None, ["AAPL", "2222.SR"], str)
decision_ui.show_stress([("الأمريكي", "AAPL"), ("السعودي", "2222.SR")],
                        KEY, 70, "1y", "1d", 15, 0.15, 0.10, False)
""").run()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    next(widget for widget in app.text_input if widget.label == "اسم الفلتر").set_value("اختباري")
    app.number_input(key="scan-filter-الأمريكي-volume").set_value(2.0).run()
    click("احفظ إعدادات الفلتر")
    assert next(iter(app.session_state["guest_workspace_scanner_filter"].values()))["volume"] == 2
    assert any(item.label == "افتح فرصة اليوم على الشارت" for item in app.button)

    next(widget for widget in app.selectbox if widget.label == "عدد الشارتات").select(2).run()
    app.selectbox(key="workspace-grid-symbol-1").select("2222.SR")
    click("احفظ واعرض اللوحة")
    assert app.session_state["guest_workspace_grid"]["layout"]["slots"][1][0] == "2222.SR"
    click("اختبر أثر التكاليف وتأخر الدخول")
    results = app.session_state.stress_output[1]
    assert len(results) == 10
    assert {row["السوق"] for row in results} == {"الأمريكي", "السعودي"}


def test_stress_reuses_history_from_the_primary_backtest(monkeypatch):
    from streamlit.testing.v1 import AppTest

    baseline = price_bars([100] * 65 + [102, 101.8, 101.7, 100, 98, 100])
    baseline.loc[baseline.index[66], "Open"] = 101.5
    calls = []

    def history(symbol, *_):
        calls.append(symbol)
        return baseline if calls.count(symbol) == 1 else baseline.iloc[:65]

    monkeypatch.setattr(decision_ui, "get_history", history)
    app = AppTest.from_string("""
import streamlit as st
from services import breakouts, decision_ui
from services.backtest import run_backtest

symbols = [("الأمريكي", "AAPL"), ("السعودي", "2222.SR")]
if st.button("Run comparison"):
    st.session_state["comparison"] = {
        symbol: run_backtest(decision_ui.backtest_bars(symbol, "1y", "1d"),
                             breakouts.KEY, 70, 15, 0.15, 0.10)[1]
        for _, symbol in symbols
    }
decision_ui.show_stress(symbols, breakouts.KEY, 70, "1y", "1d", 15, 0.15, 0.10, False)
""").run()
    app.button[0].click().run()
    app.button[1].click().run()
    assert not app.exception
    assert calls == ["AAPL", "2222.SR"]
    for row in app.session_state.stress_output[1]:
        if row["السيناريو"] == "الأساس":
            expected = app.session_state.comparison[row["السهم"]]
            assert row["عدد الصفقات"] == expected["trades"] == 1
            assert row["صافي العائد %"] == expected["net_return_pct"]
