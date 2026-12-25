"""Append-only observations of rule-based signals and their market evidence."""

from contextlib import closing
import json

import pandas as pd
import streamlit as st

from services import breakouts, opportunity_flow as flow
from services.monitoring import storage
from services.signal_quality import market_for, zone_for

RULE_VERSION = "2026.12.1"
GUEST_LIMIT = 200


def source_label(item):
    feed = item.get("feed")
    return f"Alpaca {feed.upper()}" if feed else "Yahoo Finance"


def source_id(item):
    return f"{flow.record_id(item)}-{item.get('feed') or 'yahoo'}"


def observations(item, events, bars, observed_at):
    rows = []
    for event in flow.timeline(item, events):
        stamp = pd.Timestamp(event["at"])
        if stamp not in bars.index:
            continue
        bar = bars.loc[stamp]
        candle = {key: float(bar[key]) if key in bar and pd.notna(bar[key]) else None
                  for key in ("Open", "High", "Low", "Close", "Volume")}
        rows.append({
            "opportunity": source_id(item), "symbol": item["symbol"], "market": market_for(item["symbol"]),
            "origin": source_label(item), "rule": item.get("strategy", breakouts.KEY),
            "rule_version": item.get("rule_version", "إصدار سابق غير مسجل"), "interval": item["interval"],
            "observed_at": pd.Timestamp(observed_at).isoformat(), "bar": event["at"], "state": event["kind"],
            "reason": flow.explain_state(item, event["kind"]), "candle": candle, "levels": item["levels"],
            "setup": item,
        })
    return rows


def store_rows(db, marker, owner, rows):
    if not rows:
        return
    values = [(owner, row["opportunity"], row["state"], row["bar"], row["observed_at"], json.dumps(row))
              for row in rows]
    with closing(db.cursor()) as cursor:
        cursor.executemany(
            f"INSERT INTO signal_ledger (owner, opportunity, state, bar, observed, payload) "
            f"VALUES ({', '.join([marker] * 6)}) ON CONFLICT (owner, opportunity, state, bar) DO NOTHING",
            values,
        )


def save(owner, rows):
    if not rows:
        return
    if owner:
        with storage() as (db, marker):
            store_rows(db, marker, owner, rows)
    else:
        guest = st.session_state.setdefault("guest_signal_ledger", {})
        for row in rows:
            guest.setdefault(key(row), row)
        while len(guest) > GUEST_LIMIT:
            guest.pop(next(iter(guest)))


def key(row):
    return row["opportunity"], row["state"], row["bar"]


def recent(owner, limit=200):
    if not owner:
        return list(reversed(st.session_state.get("guest_signal_ledger", {}).values()))[:limit]
    with storage() as (db, marker):
        rows = db.execute(
            f"SELECT payload FROM signal_ledger WHERE owner={marker} ORDER BY observed DESC, bar DESC LIMIT {marker}",
            (owner, limit),
        ).fetchall()
    return [json.loads(row[0]) for row in rows]


def reassess(previous, frames, interval, now):
    groups = {}
    for row in previous:
        item = row.get("setup")
        if (item and item.get("rule_version") == RULE_VERSION and item["interval"] == interval and not item.get("feed")
                and item["symbol"] in frames):
            groups.setdefault(row["opportunity"], []).append(row)
    updates = []
    for records in groups.values():
        item = records[0]["setup"]
        states = {row["state"] for row in records}
        if states & breakouts.TERMINAL:
            continue
        events = [{"at": row["bar"], "kind": row["state"], "close": row["candle"]["Close"]}
                  for row in sorted(records, key=lambda r: pd.Timestamp(r["bar"])) if row["state"] != breakouts.OPEN]
        frame = frames[item["symbol"]]
        found, warning = breakouts.follow(item, frame, events)
        if not warning and found != events:
            updates.extend(observations(item, found, frame, now))
    return updates


def show(owner):
    with st.expander("أدلة الإشارات المحفوظة"):
        entries = recent(owner)
        if not entries:
            st.info("افحص الفرص أو حلّل سهمًا لحفظ أول ملاحظة قابلة للتحقق.")
            return
        market = st.radio("سوق سجل الإشارات", ("السعودي", "الأمريكي"), horizontal=True)
        rows = [r for r in entries if r["market"] == ("XSAU" if market == "السعودي" else "XNYS")]
        by_key = {key(row): row for row in rows}
        choice = st.selectbox(
            "الإشارة المحفوظة", list(by_key),
            format_func=lambda item: f"{by_key[item]['symbol']} · {item[1]} · {item[2]}",
        )
        if choice is None:
            st.info("لا توجد ملاحظات محفوظة لهذا السوق في السجل المعروض.")
            return
        row = by_key[choice]
        candle_time = pd.Timestamp(row["bar"])
        if candle_time.tz is None:
            candle_time = candle_time.tz_localize(zone_for(row["symbol"]))
        observed = pd.Timestamp(row["observed_at"]).tz_convert("Asia/Riyadh")
        st.write(row["reason"])
        st.caption(f"{row['origin']} · {row['interval']} · إصدار القاعدة {row['rule_version']}")
        st.caption(f"بداية الشمعة {candle_time.tz_convert('Asia/Riyadh'):%Y-%m-%d %H:%M} · "
                   f"رُصدت {observed:%Y-%m-%d %H:%M:%S} بتوقيت الرياض")
        st.dataframe([{"افتتاح": row["candle"]["Open"], "أعلى": row["candle"]["High"],
                       "أدنى": row["candle"]["Low"], "إغلاق": row["candle"]["Close"],
                       "حجم": row["candle"]["Volume"], "تأكيد": row["levels"]["trigger"],
                       "وقف": row["levels"]["invalidation"], "هدف": row["levels"]["objective"]}],
                     hide_index=True, width="stretch")
        if row.get("setup"):
            st.button("افتح الشمعة على الشارت", key="ledger-open-candle",
                      on_click=st.session_state.__setitem__,
                      args=("open_breakout", {**row["setup"], "focus_at": row["bar"]}))
        st.download_button("تنزيل أدلة هذا السوق", json.dumps(rows, ensure_ascii=False, indent=2),
                           "nama-signal-evidence.json", "application/json")
