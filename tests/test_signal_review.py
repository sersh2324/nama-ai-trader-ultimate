import pandas as pd

from services import breakouts, signal_ledger, signal_review
from services.backtest import run_backtest
from services.chart_status import market_calendar


def daily_prices(values, markets="XNYS"):
    dates = market_calendar(markets).sessions_window(pd.Timestamp("2025-01-06"), len(values))
    frame = pd.DataFrame({"Open": 100.0, "High": 101.0, "Low": 97.0, "Close": values, "Volume": 100.0},
                         index=dates)
    frame["High"] = frame[["High", "Close"]].max(axis=1)
    return frame


def test_forward_result_uses_observed_signal_and_distinguishes_late_confirmation():
    frame = daily_prices([100] * 20 + [102, 100, 99])
    frame.iloc[-2, frame.columns.get_loc("Open")] = 101.3
    frame.iloc[-1, frame.columns.get_loc("Open")] = 98.5
    item = breakouts.make_setup(frame.iloc[:-2], "AAPL", "1y", "1d")
    entry = signal_ledger.observations(item, [], frame, signal_review.opening_time(frame.index[-2], item) - pd.Timedelta(hours=1))
    exit_bar = signal_ledger.observations(item, [breakouts.event(breakouts.EXIT, frame.index[-2], 100)],
                                          frame, signal_review.opening_time(frame.index[-1], item) - pd.Timedelta(hours=1))
    result = signal_review.evaluate(entry + exit_bar, frame, .15, .10)
    assert result["المحاكاة"] == breakouts.EXIT
    assert result["عائد بعد التكاليف %"] < -2.7
    entry[0]["observed_at"] = (signal_review.opening_time(frame.index[-2], item) + pd.Timedelta(minutes=1)).isoformat()
    result = signal_review.evaluate(entry + exit_bar, frame, .15, .10)
    assert result["عائد بعد التكاليف %"] is None
    assert "تأخر تسجيل" in result["المحاكاة"]


def test_volume_variant_excludes_equal_volume_and_keeps_valid_breakout():
    frame = daily_prices([100] * 65 + [102, 100, 99, 100])
    frame.iloc[66, frame.columns.get_loc("Open")] = 101.3
    _, original = run_backtest(frame, breakouts.KEY)
    _, variant = run_backtest(frame, breakouts.KEY, require_volume=True)
    assert original["trades"] == 1 and variant["trades"] == 0
    frame.iloc[65, frame.columns.get_loc("Volume")] = 110.0
    _, higher_volume = run_backtest(frame, breakouts.KEY, require_volume=True)
    assert higher_volume["trades"] == 1


def test_risk_keeps_currencies_separate_and_omits_invalid_quantities():
    rows = signal_review.risk_rows([("AAPL", "تقنية", 5, 10, 9), ("2222.SR", "طاقة", 10, 20, 18),
                                   ("1120.SR", "", 0, 12, 10)])
    assert [row["العملة"] for row in rows] == ["USD", "SAR"]
    assert [row["الخسارة المقدّرة عند الوقف"] for row in rows] == [5, 20]


def test_single_symbol_explanation_reports_outside_batch_and_reuses_result():
    from streamlit.testing.v1 import AppTest

    app = AppTest.from_string("""
from services.signal_review_ui import show_scan_explanation
show_scan_explanation(["AAPL", "MSFT"], ["AAPL"], str, "scope",
                      lambda symbol: [f"الحجم أقل من الشرط في {symbol}"])
""").run()
    app.selectbox(key="scanner_explanation_symbol").select("MSFT").run()
    assert any("خارج الدفعة الحالية" in item.value for item in app.caption)
    next(w for w in app.button if w.label == "افحص هذا السهم وحده").click().run()
    assert any("الحجم أقل من الشرط في MSFT" in item.value for item in app.markdown)
    assert not app.exception
