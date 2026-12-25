import pandas as pd

from services import breakouts, portfolio, research, signal_ledger, signal_quality
from services.monitoring import storage


def candles(closes, index):
    return pd.DataFrame({"Open": closes, "High": [x + 1 for x in closes], "Low": [x - 2 for x in closes],
                         "Close": closes, "Volume": 100}, index=index)


def test_regular_session_quality_handles_holiday_market_difference_and_feed_age():
    at = pd.Timestamp("2026-12-25T16:00:00Z")
    saudi = candles([100], pd.DatetimeIndex(["2026-12-24"]))
    american = candles([100], pd.DatetimeIndex(["2026-12-24"]))
    assert signal_quality.assess("2222.SR", "1d", saudi, at).usable
    closed = signal_quality.assess("AAPL", "1d", american, at)
    assert closed.usable and not closed.market_open
    assert not signal_quality.assess("AAPL", "1d", american, at, stale=True).usable

    regular = pd.Timestamp("2026-12-23T16:00:00Z")
    bar = candles([100], pd.DatetimeIndex(["2026-12-23T15:40:00Z"]))
    assert signal_quality.assess("AAPL", "15m", bar, regular).usable
    before_open = signal_quality.assess("AAPL", "15m", bar, pd.Timestamp("2026-12-24T13:30:00Z"))
    assert not before_open.usable
    old = candles([100], pd.DatetimeIndex(["2026-12-23T14:30:00Z"]))
    assert not signal_quality.assess("AAPL", "15m", old, regular).usable


def test_review_arabic_query_refuses_unknown_parts_and_tests_filter_without_future_bar():
    rule, missed = research.read_filter("أبغى أسهماً سعودية قريبة من اختراق مقاومة وحجمها أعلى من المعتاد")
    assert not missed and rule.market == "السعودي" and rule.near and rule.volume
    rule, missed = research.read_filter(research.TEMPLATES["شروط الثلاثة على 15 دقيقة"])
    assert not missed and rule.interval == "15m" and rule.breakout and rule.trend and rule.volume
    _, missed = research.read_filter("اختراق مؤكد أو سعر أقل من 50")
    assert missed

    rule, _ = research.read_filter("اختراق مؤكد")
    frame = candles([100] * 69 + [105, 110], pd.bdate_range("2025-01-06", periods=71))
    now = pd.Timestamp("2026-12-24T23:00:00Z")
    rows = research.filter_history({"AAPL": frame}, ["AAPL", "MSFT"], rule, False, now)
    assert rows[0]["مطابقات الفلتر"] == 1
    assert rows[0]["متوسط تغيّر الإغلاق التالي %"] == 4.762
    assert rows[1]["الحالة"] == "بيانات غير كافية"


def test_ledger_keeps_first_observation_and_records_independent_exit(monkeypatch, tmp_path):
    monkeypatch.delenv("NAMA_DATABASE_URL", raising=False)
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "nama.db")
    frame = candles([100] * 20 + [102, 100], pd.bdate_range("2025-01-06", periods=22))
    setup = {**breakouts.make_setup(frame.iloc[:-1], "AAPL", "1y", "1d"),
             "rule_version": signal_ledger.RULE_VERSION}
    now = pd.Timestamp("2025-02-05T23:00:00Z")
    seed = signal_ledger.observations(setup, [], frame, now)
    signal_ledger.save("alice", seed)
    changed = signal_ledger.reassess(signal_ledger.recent("alice"), {"AAPL": frame}, "1d", now + pd.Timedelta(hours=1))
    signal_ledger.save("alice", changed)
    rows = {row["state"]: row for row in signal_ledger.recent("alice")}
    assert rows[breakouts.ENTRY]["observed_at"] == now.isoformat()
    assert rows[breakouts.EXIT]["candle"]["Close"] == 100
    assert rows[breakouts.EXIT]["observed_at"] > rows[breakouts.ENTRY]["observed_at"]
    assert not signal_ledger.recent("bob")
    with storage() as (db, marker):
        assert db.execute(f"SELECT COUNT(*) FROM signal_ledger WHERE owner={marker}", ("alice",)).fetchone()[0] == 2


def test_lab_separates_rule_matches_from_simulated_fills_and_reports_missing_symbol():
    frame = candles([100] * 65 + [103, 110, 100, 97, 101], pd.bdate_range("2025-01-06", periods=70))
    rows, fills = research.lab_rows({"AAPL": frame}, ["AAPL", "MSFT"], breakouts.KEY,
                                    .15, .10, 15, False, pd.Timestamp("2026-12-25T18:00Z"))
    assert rows[0]["شموع طابقت قاعدة الدخول"] >= 2
    assert rows[0]["صفقات المحاكاة"] == 0 and not fills
    assert rows[1]["الحالة"] == "بيانات غير كافية"


def test_calendar_distinguishes_fed_from_company_report():
    rows = research.calendar_rows("2222.SR", [("2027-01-05", "إعلان النتائج")],
                                  pd.Timestamp("2026-12-25T16:00Z"))
    events = {r["date"]: r for r in rows}
    assert events["2027-01-27"]["url"] == research.FOMC_URL
    assert events["2027-01-05"]["source"] == "Yahoo Finance"


def test_ui_reviews_arabic_filter_before_loading_lab(monkeypatch):
    from streamlit.testing.v1 import AppTest

    frame = candles([100] * 239 + [104, 110], pd.bdate_range("2025-01-06", periods=241))
    monkeypatch.setattr(research, "UNIVERSES", {"الأمريكي": ("AAPL",), "السعودي": ("2222.SR",)})
    test = AppTest.from_string("""
from services import research_ui
from services.market_data import get_history_batch
research_ui.show_lab(.15, .10, 15, load=get_history_batch)
""")
    from services import market_data
    monkeypatch.setattr(market_data, "get_history_batch", lambda symbols, *_: ({s: frame for s in symbols}, []))
    test.run()
    assert not test.exception
    test.text_input(key="filter-phrase-laboratory").set_value("اختراق مؤكد").run()
    next(w for w in test.checkbox if w.label == "طبّق الشروط المعروضة على الفحص").check().run()
    next(w for w in test.button if w.label == "اختبر الماسح تاريخيًا").click().run()
    assert not test.exception
    assert len(test.dataframe) == 2
    assert test.dataframe[1].value["مطابقات الفلتر"].iloc[0] == 1
