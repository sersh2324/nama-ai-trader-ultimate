"""Private chart workspace records and calculations."""

import json
import math
from io import StringIO
from uuid import uuid4

import pandas as pd

from services.monitoring import storage

APPROACH, TOUCH, ABOVE, BELOW = "اقتراب الإغلاق", "لمس المستوى", "إغلاق فوقه", "إغلاق تحته"
LEVEL_MODES = (APPROACH, TOUCH, ABOVE, BELOW)


def records(owner, kind):
    with storage() as (db, mark):
        rows = db.execute(f"SELECT id, payload FROM workspace_records WHERE owner={mark} AND kind={mark}",
                          (owner, kind)).fetchall()
    return {key: json.loads(payload) for key, payload in rows}


def save(owner, kind, item):
    with storage() as (db, mark):
        fields = ", ".join([mark] * 4)
        db.execute(f"INSERT INTO workspace_records (owner, kind, id, payload) VALUES ({fields}) "
                   "ON CONFLICT (owner, kind, id) DO NOTHING",
                   (owner, kind, item["id"], json.dumps(item)))


def replace(owner, kind, previous, item):
    with storage() as (db, mark):
        cursor = db.execute(f"UPDATE workspace_records SET payload={mark} WHERE owner={mark} "
                            f"AND kind={mark} AND id={mark} AND payload={mark}",
                            (json.dumps(item), owner, kind, item["id"], json.dumps(previous)))
    return cursor.rowcount == 1


def make_level(symbol, interval, period, price, mode, distance, now):
    if not math.isfinite(price) or price <= 0 or mode not in LEVEL_MODES:
        raise ValueError("حدّد سعرًا موجبًا وشرطًا صالحًا.")
    if mode == APPROACH and not 0 < distance <= 10:
        raise ValueError("حدّد نسبة اقتراب أكبر من صفر وحتى 10٪.")
    return dict(id=uuid4().hex, symbol=symbol, interval=interval, period=period,
                price=price, mode=mode, distance=distance, at=pd.Timestamp(now).isoformat(),
                result=None, disabled=False)


def matching_bar(frame, item):
    """Return the first matching completed bar that started after registration."""
    if frame.empty:
        return None
    timestamps = frame.index
    zone = "Asia/Riyadh" if item["symbol"].endswith(".SR") else "America/New_York"
    if timestamps.tz is None:
        timestamps = timestamps.tz_localize(zone)
    after = timestamps >= pd.Timestamp(item["at"])
    price, mode = item["price"], item["mode"]
    closes = frame["Close"]
    if mode == TOUCH:
        hit = frame["Low"].le(price) & frame["High"].ge(price)
    elif mode == ABOVE:
        hit = closes.gt(price)
    elif mode == BELOW:
        hit = closes.lt(price)
    else:
        hit = closes.sub(price).abs().le(price * item["distance"] / 100 + math.ulp(price))
    matches = frame.loc[after & hit.to_numpy(), "Close"]
    if matches.empty:
        return None
    return dict(bar=pd.Timestamp(matches.index[0]).isoformat(), close=float(matches.iloc[0]))


def chart_snapshot(frame, symbol, interval, source):
    prices = frame[["Open", "High", "Low", "Close", "Volume"]].tail(60)
    return dict(symbol=symbol, interval=interval, source=source,
                candles=prices.to_json(orient="split", date_format="iso"))


def restore_snapshot(snapshot):
    return pd.read_json(StringIO(snapshot["candles"]), orient="split")


def relative_performance(stock, benchmark, stock_name, benchmark_name):
    def dated_close(frame):
        if frame.empty:
            return pd.Series(dtype=float)
        return frame.groupby(frame.index.date)["Close"].last()

    values = pd.concat([dated_close(stock), dated_close(benchmark)], axis=1, join="inner").dropna()
    values = values.loc[(values > 0).all(axis=1)]
    if len(values) < 2:
        return pd.DataFrame()
    values.columns = [stock_name, benchmark_name]
    values.index = pd.to_datetime(values.index)
    return values.div(values.iloc[0]).mul(100)
