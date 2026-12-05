import pandas as pd
import pytest

from services import portfolio, position_alerts
from services.chart_status import chart_status


def position(market="السعودي"):
    symbol = "2222" if market == "السعودي" else "AAPL"
    return position_alerts.make_position(symbol, market, 10, 100, 90, 110, 4,
                                         pd.Timestamp("2026-12-06 08:00", tz="UTC"))


def price_frame():
    return pd.DataFrame({"Close": [80, 100, 111, 89]},
                        index=pd.date_range("2026-12-06 07:55", periods=4, freq="5min", tz="UTC"))


def test_exit_uses_closed_post_registration_bars_and_remaining_quantity():
    item = position()
    assert item["symbol"] == "2222.SR"
    now = pd.Timestamp("2026-12-06 08:07", tz="UTC")
    assert position_alerts.exit_signal(item, price_frame(), now) is None
    now += pd.Timedelta(minutes=3)
    reason, quantity, closed_at, _ = position_alerts.exit_signal(item, price_frame(), now)
    assert reason == "إغلاق عند الهدف أو فوقه"
    assert quantity == 4 and closed_at == now
    item["remaining"] = position_alerts.next_remaining(item, 4)
    assert position_alerts.exit_signal(item, price_frame(), now) is None
    reason, quantity, *_ = position_alerts.exit_signal(item, price_frame(), now + pd.Timedelta(minutes=5))
    assert reason == "إغلاق عند الوقف أو دونه"
    assert quantity == 6


def test_positions_are_private_and_reject_duplicate_reductions(monkeypatch, tmp_path):
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "positions.db")
    monkeypatch.delenv("NAMA_DATABASE_URL", raising=False)
    item = position()
    position_alerts.save("first", item)
    assert not position_alerts.positions("second")
    assert not position_alerts.record_reduction("second", item, 4)
    assert position_alerts.record_reduction("first", item, 4)
    assert not position_alerts.record_reduction("first", item, 4)
    [current] = position_alerts.positions("first")
    assert current["remaining"] == 6
    with pytest.raises(ValueError):
        position_alerts.next_remaining(current, 7)
    assert position_alerts.record_reduction("first", current, 6)
    assert not position_alerts.positions("first")


def test_price_status_checks_regular_session_and_freshness():
    now = pd.Timestamp("2026-12-07 15:00", tz="UTC")
    args = dict(historical=False, stale=False, feed="iex", connection="متصل", last_trade=now)
    assert chart_status("USD", now, **args) == "لحظي · صفقة حديثة"
    assert chart_status("USD", now - pd.Timedelta(days=2), **args) == "خارج الجلسة الرئيسية"
    assert chart_status("USD", now, **dict(args, last_trade=now-pd.Timedelta(minutes=3))) == "متصل · آخر صفقة قديمة"
    assert chart_status("USD", now, **dict(args, feed=None)) == "بيانات قد تتأخر"
    assert chart_status("USD", now, **dict(args, historical=True)) == "عرض تاريخي"
    saudnow = pd.Timestamp("2026-12-06 08:00", tz="UTC")
    assert chart_status("SAR", saudnow, **dict(args, feed=None)) == "بيانات قد تتأخر"
