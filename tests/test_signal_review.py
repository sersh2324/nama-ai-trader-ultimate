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


def test_home_updates_open_the_saved_candle_and_keep_later_observations(monkeypatch):
    from streamlit.testing.v1 import AppTest

    frame = daily_prices([100] * 20 + [102, 100])
    item = breakouts.make_setup(frame.iloc[:-1], "AAPL", "1y", "1d")
    now = pd.Timestamp.now(tz="UTC")
    records = signal_ledger.observations(item, [], frame, now - pd.Timedelta(minutes=4))
    unrelated = breakouts.make_setup(frame.iloc[:-1], "MSFT", "1y", "1d")
    records += signal_ledger.observations(unrelated, [], frame, now - pd.Timedelta(minutes=3))
    monkeypatch.setattr(signal_ledger, "recent", lambda *_: records)

    app = AppTest.from_string("""
import streamlit as st
from services.signal_review_ui import show_updates
show_updates(None, [("AAPL", "الأمريكي", "")], str)
""").run()

    def click(label):
        next(button for button in app.button if button.label == label).click().run()
        assert not app.exception

    choices = app.selectbox(key="home_signal_update")
    assert len(choices.options) == 1 and "AAPL" in choices.options[0]
    assert any("الوقف" in item.value for item in app.markdown)
    click("افتح شمعة المستجد على الشارت")
    assert app.session_state["open_breakout"]["focus_at"] == item["anchor"]
    click("تمت مراجعة المستجدات")
    assert any("لا توجد مستجدات" in item.value for item in app.caption)
    assert app.session_state["guest_workspace_signal_updates"]["last_review"]["observed_at"] == records[0]["observed_at"]

    exit_event = breakouts.event(breakouts.EXIT, frame.index[-1], 100)
    records.extend(signal_ledger.observations(item, [exit_event], frame, now - pd.Timedelta(minutes=2)))
    app.run()
    assert not app.exception
    assert breakouts.EXIT in app.selectbox(key="home_signal_update").options[0]


def test_attention_opens_the_reviewed_wait_candle_and_skips_unfollowed_signals(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from services import signal_review_ui

    frame = daily_prices([100] * 20 + [102, 100])
    watched = breakouts.make_setup(frame.iloc[:-1], "AAPL", "1y", "1d")
    unrelated = breakouts.make_setup(frame.iloc[:-1], "MSFT", "1y", "1d")
    now = pd.Timestamp.now(tz="UTC")
    event = breakouts.event(breakouts.CANCEL, frame.index[-1], 100)
    signals = signal_ledger.observations(unrelated, [event], frame, now - pd.Timedelta(minutes=1))
    signals += signal_ledger.observations(watched, [event], frame, now - pd.Timedelta(minutes=2))
    monkeypatch.setattr(signal_ledger, "recent", lambda *_: signals)
    monkeypatch.setattr(signal_review_ui.workspace, "items", lambda *_: {
        "one": {"setup": watched, "outcome": event, "reviewed_at": now.isoformat()}
    })
    app = AppTest.from_string('''
from services.signal_review_ui import show_attention
show_attention(None, [("AAPL", "الأمريكي", "")], str)
''').run()

    assert any("نتيجة انتظار" in element.value for element in app.markdown)
    assert all("MSFT" not in element.value for element in app.markdown)
    assert len(app.button) == 1
    app.button[0].click().run()
    assert not app.exception
    assert app.session_state["open_breakout"]["focus_at"] == event["at"]


def test_performance_filters_the_observed_sample_and_reports_missed_entries(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from services import monitoring

    frame = daily_prices([100] * 20 + [102, 100])
    now = pd.Timestamp.now(tz="UTC")
    daily = breakouts.make_setup(frame.iloc[:-1], "AAPL", "1y", "1d")
    hourly = {**daily, "interval": "1h"}
    saved = (signal_ledger.observations(daily, [], frame, now) +
             signal_ledger.observations(hourly, [], frame, now))
    monkeypatch.setattr(signal_ledger, "recent", lambda *_: saved)
    monkeypatch.setattr(monitoring, "load_prices", lambda _: frame)
    monkeypatch.setattr(signal_review, "evaluate", lambda *args: {
        "المحاكاة": signal_review.OUTSIDE_ENTRY_RANGE, "عائد بعد التكاليف %": None,
    })

    app = AppTest.from_string("""
from services.signal_review_ui import show_performance
show_performance(None, 0.15, 0.1)
""").run()
    next(radio for radio in app.radio if radio.label == "سوق متابعة الأداء").set_value("الأمريكي").run()
    assert next(metric for metric in app.metric if metric.label == "فرص موثقة في العينة").value == "2"
    next(select for select in app.selectbox if select.label == "فاصل الإشارة").select("1d").run()
    next(button for button in app.button if button.label == "راجع نتائج الإشارات").click().run()
    assert not app.exception
    assert app.dataframe[0].value["الفاصل"].tolist() == ["يومي"]
    assert next(metric for metric in app.metric if metric.label == "افتتاح خارج نطاق الدخول").value == "1"


def test_home_refresh_adds_new_confirmation_from_the_watch_source(monkeypatch):
    from streamlit.testing.v1 import AppTest
    from services import breakout_ui, signal_quality

    frame = daily_prices([100] * 21 + [102])
    item = breakouts.make_setup(frame.iloc[:-1], "AAPL", "1y", "1d")
    calls = []

    def history(symbols, *_):
        calls.append(symbols)
        return {"AAPL": frame}, []

    monkeypatch.setattr(breakout_ui, "_test_setup", item, raising=False)
    monkeypatch.setattr(breakout_ui, "get_history_batch", history)
    monkeypatch.setattr(signal_quality, "assess", lambda *args, **kwargs: signal_quality.Quality("متاح", True))
    app = AppTest.from_string("""
import streamlit as st
from services.breakout_ui import _test_setup, tracking_key
from services.signal_review_ui import show_updates
st.session_state.setdefault("breakout_tracking", {tracking_key(_test_setup): (_test_setup, [])})
show_updates(None, [], str)
""").run()
    assert any("لا توجد مستجدات" in item.value for item in app.caption)
    next(button for button in app.button if button.label == "تحقّق من الفرص المتابَعة").click().run()
    assert not app.exception
    assert calls == [["AAPL"]]
    assert breakouts.ENTRY in app.selectbox(key="home_signal_update").options[0]
