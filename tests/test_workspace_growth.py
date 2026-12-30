from datetime import date

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from services import breakouts, portfolio, training, usage, workspace_growth_ui


def test_first_opportunity_reveals_bars_one_at_a_time_and_records_trades():
    app = AppTest.from_string("""
from services.training_ui import show_first_opportunity
show_first_opportunity(None)
""").run()

    def button(label):
        return next(widget for widget in app.button if widget.label == label)

    button("ابدأ المثال التدريبي").click().run()
    assert not app.exception
    assert button("شراء تدريبي").disabled
    button("انتظر واكشف الشمعة التالية").click().run()
    assert not app.exception
    assert not button("شراء تدريبي").disabled
    button("شراء تدريبي").click().run()
    state = app.session_state["first_opportunity_lessons"]["السعودي"]
    assert state["end"] == training.FIRST_BAR + 1
    assert len(state["waits"]) == 1
    assert state["account"]["positions"]["مثال سعودي"][0] == 1
    for _ in range(2):
        button("انتظر واكشف الشمعة التالية").click().run()
    assert button("شراء تدريبي").disabled
    assert not button("بيع تدريبي").disabled
    button("بيع تدريبي").click().run()
    account = app.session_state["first_opportunity_lessons"]["السعودي"]["account"]
    assert not app.exception
    assert account["positions"] == {}
    assert account["fills"][0]["النتيجة المحققة"] > 0


def test_chart_training_executes_at_the_locked_quote_only():
    app = AppTest.from_string("""
import streamlit as st
from services.training_ui import show_paper
show_paper(None, "AAPL", "USD", st.session_state.get("quote", 100.0), "IEX", "09:35", eligible=True)
""").run()

    def button(label):
        return next(widget for widget in app.button if widget.label == label)

    assert button("شراء تدريبي").disabled
    button("ثبّت السعر للتدريب").click().run()
    app.session_state["quote"] = 103.0
    button("شراء تدريبي").click().run()
    assert not app.exception
    account = app.session_state["paper_accounts"]["USD"]
    assert account["cash"] == 9_900.0
    assert account["fills"][0]["السعر"] == 100.0
    with pytest.raises(ValueError, match="أكبر من الأسهم"):
        training.fill(account, "AAPL", "بيع", 2, 100.0, "IEX", "09:35")


def test_session_review_observations_respect_market_and_early_close():
    opened, closed = workspace_growth_ui.session_bounds("الأمريكي", date(2026, 11, 27))
    assert closed == pd.Timestamp("2026-11-27T18:00:00Z")
    matching = {"market": "XNYS", "observed_at": "2026-11-27T17:59:00Z"}
    late = {**matching, "observed_at": "2026-11-27T18:01:00Z"}
    abroad = {**matching, "market": "XSAU"}
    assert workspace_growth_ui.observations_in_session([late, matching, abroad], "الأمريكي", opened, closed) == [matching]
    assert workspace_growth_ui.session_bounds("الأمريكي", date(2026, 11, 26)) is None


def test_usage_counts_unique_actors_and_repeat_authenticated_followers(monkeypatch, tmp_path):
    monkeypatch.delenv("NAMA_DATABASE_URL", raising=False)
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "usage.db")
    day, next_day = date(2026, 12, 28), date(2026, 12, 29)
    usage.save_event(day, "account", "signal_follow", signed_in=True)
    usage.save_event(day, "account", "signal_follow", signed_in=True)
    usage.save_event(next_day, "account", "signal_follow", signed_in=True)
    usage.save_event(day, "guest", "signal_follow", signed_in=False)
    usage.save_event(next_day, "guest", "signal_follow", signed_in=False)
    counts, repeats = usage.summary(day)
    assert counts["signal_follow"] == 2 and repeats == 1
    assert usage.summary(next_day)[1] == 0
    with pytest.raises(ValueError):
        usage.save_event(day, "account", "profile", signed_in=True)


def test_rule_guide_shows_a_working_example_for_each_rule():
    app = AppTest.from_string("""
from services.workspace_growth_ui import show_rules
show_rules(None)
""").run()
    app.toggle(key="rule_show_example").set_value(True).run()
    assert not app.exception
    assert len(app.get("plotly_chart")) == 1
    app.selectbox[0].select(breakouts.RETEST).run()
    assert not app.exception
    assert len(app.get("plotly_chart")) == 1
    assert any("تأكد الشرط" in item.value for item in app.markdown)
    next(r for r in app.radio if r.label == "حالة المثال").set_value("غياب التأكيد").run()
    assert not app.exception
    assert any("بقي إغلاق الشمعة" in item.value for item in app.markdown)
