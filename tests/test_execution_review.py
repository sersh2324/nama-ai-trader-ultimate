import pandas as pd
from streamlit.testing.v1 import AppTest

from services import alpaca_data, breakout_ui, breakouts, training, waiting_ui


def test_quote_requests_the_same_feed_and_rejects_crossed_or_stale_prices(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "test-key")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "test-secret")
    now = pd.Timestamp("2026-11-27T16:00:00Z")
    row = {"bp": 101, "ap": 101.25, "t": now.isoformat()}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"quotes": {"AAPL": row}}

    def request(url, *, params, **kwargs):
        assert url.endswith("/stocks/quotes/latest")
        assert params == {"symbols": "AAPL", "feed": "iex"}
        return Response()

    monkeypatch.setattr(alpaca_data.requests, "get", request)
    quote = alpaca_data.get_latest_quote("AAPL", "iex")
    assert quote is not None and quote.bid == 101 and quote.ask == 101.25
    assert quote.is_current(now + pd.Timedelta(seconds=60))
    assert not quote.is_current(now + pd.Timedelta(seconds=61))
    assert not quote.is_current(now - pd.Timedelta(seconds=1))
    row["bp"] = 102
    assert alpaca_data.get_latest_quote("AAPL", "iex") is None
    assert alpaca_data.get_latest_quote("2222.SR", "iex") is None
    assert alpaca_data.get_latest_quote("AAPL", "delayed_sip") is None


def test_spread_assesses_entry_using_ask_and_hides_stale_quotes(monkeypatch):
    now = pd.Timestamp.now(tz="UTC")
    sampled = alpaca_data.StockQuote(101, 102.2, now)
    monkeypatch.setattr(breakout_ui, "_quote", lambda *_: sampled)
    app = AppTest.from_string("""
from services.breakout_ui import show_spread
show_spread({"symbol": "AAPL", "levels": {
    "trigger": 101, "entry_ceiling": 102, "invalidation": 97, "objective": 109,
}}, "iex", True)
""").run()
    app.button[0].click().run()
    assert not app.exception
    assert any("تجاوز منطقة الدخول" in item.value for item in app.markdown)
    sampled = alpaca_data.StockQuote(101, 101.2, now - pd.Timedelta(minutes=2))
    app.button[0].click().run()
    assert not app.exception
    assert any("أكثر من دقيقة" in item.value for item in app.info)
    assert not any("أفضل طلب شراء" in item.value for item in app.markdown)


def test_wait_review_excludes_bars_already_under_way_at_decision_time():
    frame = training.example("الأمريكي")
    item = breakouts.make_setup(frame.iloc[:21], "AAPL", "5d", "5m")
    assert item["state"] == breakouts.OPEN
    completed_at = frame.index[-1] + pd.Timedelta(minutes=5)
    record = {"setup": item, "saved_at": (frame.index[20] + pd.Timedelta(minutes=1)).isoformat()}
    assert waiting_ui.review_wait(record, frame, completed_at).event["kind"] == breakouts.TARGET
    record["saved_at"] = (frame.index[-1] + pd.Timedelta(minutes=1)).isoformat()
    result = waiting_ui.review_wait(record, frame, completed_at)
    assert result.event is None and "قبل تسجيل" in result.message


def test_wait_reason_is_saved_from_the_card_and_can_be_reviewed(monkeypatch):
    frame = training.example("الأمريكي")
    item = breakouts.make_setup(frame.iloc[:21], "AAPL", "5d", "5m")
    monkeypatch.setattr(waiting_ui, "_test_item", item, raising=False)
    monkeypatch.setattr(waiting_ui.monitoring, "load_prices", lambda _: frame)
    app = AppTest.from_string("""
from services.waiting_ui import _test_item, capture, show_journal
capture(None, _test_item, _test_item["state"], location="test")
show_journal(None, str)
""").run()
    app.selectbox[0].select("السعر غير مناسب")
    next(b for b in app.button if b.label == "احفظ قرار الانتظار").click().run()
    assert not app.exception
    key = f"guest_workspace_{waiting_ui.KIND}"
    record = next(iter(app.session_state[key].values()))
    assert record["reason"] == "السعر غير مناسب"
    app.session_state[key] = {record["id"]: {**record, "saved_at": frame.index[20].isoformat()}}
    next(b for b in app.button if b.label == "راجع ما حدث بعد قرار الانتظار").click().run()
    assert not app.exception
    assert any(b.label == "افتح شمعة النتيجة" for b in app.button)
    assert app.session_state[key][record["id"]]["outcome"]["kind"] == breakouts.TARGET
