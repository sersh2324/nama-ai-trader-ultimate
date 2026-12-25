from unittest.mock import Mock

import pandas as pd

from services import breakouts, opportunity_flow as flow, opportunity_notifications as notifications
from services import portfolio, workspace_tools
from services.breakout_ui import tracking_payload


def example():
    return {
        "symbol": "AAPL", "interval": "5m", "period": "30d", "state": breakouts.OPEN,
        "anchor": "2025-03-04T09:35:00-05:00", "close": 99,
        "levels": {"trigger": 100, "invalidation": 96, "entry_ceiling": 101, "objective": 108},
    }


def test_timeline_and_chart_window_use_the_event_bar():
    item = example()
    event = breakouts.event(breakouts.ENTRY, pd.Timestamp("2025-03-04T09:40:00-05:00"), 101)
    assert [row["kind"] for row in flow.timeline(item, [event])] == [breakouts.OPEN, breakouts.ENTRY]
    index = pd.date_range("2025-03-04T14:30:00Z", periods=40, freq="5min")
    frame = pd.DataFrame({"Close": 101}, index=index)
    visible = flow.chart_window(frame, event["at"])
    assert index[2] in visible.index and len(visible) == 13
    assert flow.chart_window(frame, "2025-03-01").empty


def test_practice_classifies_confirmation_invalidation_and_waiting():
    levels = example()["levels"]
    assert breakouts.pending_state(100, levels) == breakouts.OPEN
    assert breakouts.pending_state(100.01, levels) == breakouts.ENTRY
    assert breakouts.pending_state(96, levels) == breakouts.CANCEL


def test_telegram_opt_in_atomic_outbox_and_no_double_delivery(monkeypatch, tmp_path):
    monkeypatch.delenv("NAMA_DATABASE_URL", raising=False)
    monkeypatch.setattr(portfolio, "DB_PATH", tmp_path / "outbox.db")
    monkeypatch.setenv("NAMA_TELEGRAM_OWNER", "owner-one")
    monkeypatch.setenv("NAMA_TELEGRAM_CHAT_ID", "10001")
    item = example()
    before = tracking_payload(item, [])
    event = breakouts.event(breakouts.ENTRY, pd.Timestamp("2025-03-04T09:40:00-05:00"), 101)
    confirmed = tracking_payload(item, [event])
    exit_event = breakouts.event(breakouts.EXIT, pd.Timestamp("2025-03-04T10:00:00-05:00"), 99)
    exited = tracking_payload(item, [event, exit_event])
    workspace_tools.save("owner-one", "breakout", before)
    assert notifications.update_tracking("owner-one", before, confirmed)
    workspace_tools.save("owner-one", "telegram", {"id": "preferences", "enabled": True})
    assert notifications.update_tracking("owner-one", confirmed, exited)
    assert not notifications.update_tracking("owner-one", confirmed, exited)
    assert notifications.recipient("owner-two") is None
    sender = Mock()
    sender.return_value.ok = True
    sender.return_value.json.return_value = {"ok": True}
    notifications.deliver_pending("owner-one", "10001", "test-token", post=sender)
    notifications.deliver_pending("owner-one", "10001", "test-token", post=sender)
    assert sender.call_count == 1
    message = sender.call_args.kwargs["json"]["text"]
    assert breakouts.EXIT in message and breakouts.ENTRY not in message
    assert "?opportunity=" in message and "&event=" in message
