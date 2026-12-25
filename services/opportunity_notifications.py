"""Optional Telegram delivery for saved opportunities with a durable outbox."""

import json
import logging
import os
import re
from urllib.parse import urlencode

import pandas as pd
import requests

from services import breakouts, signal_ledger, signal_quality
from services.market_data import get_history
from services.monitoring import storage, load_prices
from services.opportunity_flow import explain_state

LOGGER = logging.getLogger(__name__)
PUBLIC_URL = "https://nama-ai-trader-ultimate-dr3nehidjknwmbqgsachue.streamlit.app/"
NOTIFIABLE = {breakouts.ENTRY, breakouts.CANCEL, breakouts.EXIT, breakouts.STOP, breakouts.TARGET}


def recipient(owner):
    # A deployment operator assigns the account and a private Telegram chat.
    chat = os.getenv("NAMA_TELEGRAM_CHAT_ID", "")
    return chat if owner and owner == os.getenv("NAMA_TELEGRAM_OWNER") and re.fullmatch(r"[1-9][0-9]{0,19}", chat) else None


def save_preference(owner, previous, enabled):
    current = json.dumps({"id": "preferences", "enabled": enabled})
    with storage() as (db, mark):
        if previous is None:
            updated = db.execute(
                f"INSERT INTO workspace_records (owner, kind, id, payload) VALUES "
                f"({mark}, 'telegram', 'preferences', {mark}) ON CONFLICT (owner, kind, id) DO NOTHING",
                (owner, current),
            )
        else:
            updated = db.execute(
                f"UPDATE workspace_records SET payload={mark} WHERE owner={mark} AND kind='telegram' "
                f"AND id='preferences' AND payload={mark}", (current, owner, json.dumps(previous)),
            )
        if updated.rowcount != 1:
            return False
        if not enabled:
            db.execute(f"UPDATE opportunity_outbox SET status='cancelled' WHERE owner={mark} AND status='pending'",
                       (owner,))
    return True


def update_tracking(owner, previous, current, *, evidence=()):
    """Persist the change and queue only new, opted-in events in the same transaction."""
    events = current["events"][len(previous["events"]):]
    with storage() as (db, mark):
        cursor = db.execute(f"UPDATE workspace_records SET payload={mark} WHERE owner={mark} "
                            f"AND kind='breakout' AND id={mark} AND payload={mark}",
                            (json.dumps(current), owner, current["id"], json.dumps(previous)))
        if cursor.rowcount != 1:
            return False
        signal_ledger.store_rows(db, mark, owner, evidence)
        opted_in = db.execute(f"SELECT payload FROM workspace_records WHERE owner={mark} "
                             "AND kind='telegram' AND id='preferences'", (owner,)).fetchone()
        if recipient(owner) and opted_in and json.loads(opted_in[0])["enabled"]:
            for event in events:
                if event["kind"] not in NOTIFIABLE:
                    continue
                db.execute(f"INSERT INTO opportunity_outbox (owner, opportunity, kind, bar, payload, status) "
                           f"VALUES ({mark}, {mark}, {mark}, {mark}, {mark}, 'pending') "
                           "ON CONFLICT (owner, opportunity, kind, bar) DO NOTHING",
                           (owner, current["id"], event["kind"], event["at"],
                            json.dumps({"setup": current["setup"], "event": event})))
    return True


def refresh_saved(owner, now):
    with storage() as (db, mark):
        rows = db.execute(f"SELECT payload FROM workspace_records WHERE owner={mark} "
                          "AND kind='breakout'", (owner,)).fetchall()
    prices = {}
    for (payload,) in rows:
        previous = json.loads(payload)
        item, events = previous["setup"], previous["events"]
        if events and events[-1]["kind"] in breakouts.TERMINAL:
            continue
        key = tuple(item[field] for field in ("symbol", "period", "interval")) + (item.get("feed"),)
        if key not in prices:
            raw = load_prices(item) if item.get("feed") else get_history(*key[:3])
            prices[key] = breakouts.completed_bars(raw, item["symbol"], item["interval"], now)
        frame = prices[key]
        if not signal_quality.assess(item["symbol"], item["interval"], frame, now, feed=item.get("feed")).usable:
            continue
        updated, _ = breakouts.follow(item, frame, events)
        if updated != events:
            evidence = signal_ledger.observations(item, updated, frame, now)
            update_tracking(owner, previous, {**previous, "events": updated}, evidence=evidence)


def deliver_pending(owner, chat, token, *, post=requests.post):
    with storage() as (db, mark):
        preferences = db.execute(f"SELECT payload FROM workspace_records WHERE owner={mark} "
                                 "AND kind='telegram' AND id='preferences'", (owner,)).fetchone()
        if not preferences or not json.loads(preferences[0])["enabled"]:
            return
        rows = db.execute(f"SELECT opportunity, kind, bar, payload FROM opportunity_outbox "
                          f"WHERE owner={mark} AND status='pending' ORDER BY bar LIMIT 50",
                          (owner,)).fetchall()
    for opportunity, kind, bar, raw in rows:
        key = (owner, opportunity, kind, bar)
        where = f"owner={mark} AND opportunity={mark} AND kind={mark} AND bar={mark}"
        with storage() as (db, mark):
            claim = db.execute(f"UPDATE opportunity_outbox SET status='sending' WHERE {where} "
                               "AND status='pending'", key)
            if claim.rowcount != 1:
                continue
        payload = json.loads(raw)
        item, event = payload["setup"], payload["event"]
        link = PUBLIC_URL + "?" + urlencode({"opportunity": opportunity, "event": bar})
        source = f"Alpaca {item['feed'].upper()}" if item.get("feed") else "Yahoo Finance · قد تتأخر البيانات"
        message = (f"نماء · {item['symbol']} · {item['interval']}\n{kind} · {explain_state(item, kind)}\n"
                   f"بداية شمعة الإشارة {bar} · إغلاق {event['close']:,.4f}\n{source}\n{link}")
        try:
            response = post(f"https://api.telegram.org/bot{token}/sendMessage",
                            json={"chat_id": chat, "text": message,
                                  "link_preview_options": {"is_disabled": True}}, timeout=12)
            data = response.json()
            status = "sent" if response.ok and data.get("ok") is True else "failed"
        except (requests.RequestException, ValueError, AttributeError):
            # An ambiguous send is recorded for review. Blind retries could duplicate an alert.
            status = "uncertain"
        with storage() as (db, mark):
            db.execute(f"UPDATE opportunity_outbox SET status={mark} WHERE {where}", (status, *key))
        if status != "sent":
            LOGGER.warning("Telegram opportunity delivery status: %s", status)


def main():
    owner = os.getenv("NAMA_TELEGRAM_OWNER")
    chat, token = recipient(owner), os.getenv("NAMA_TELEGRAM_BOT_TOKEN")
    if not (chat and token and os.getenv("NAMA_DATABASE_URL")):
        raise SystemExit("Configure the durable database and private Telegram recipient.")
    refresh_saved(owner, pd.Timestamp.now(tz="UTC"))
    deliver_pending(owner, chat, token)


if __name__ == "__main__":
    main()
