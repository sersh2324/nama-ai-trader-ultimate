"""Read-only US stock bars and quotes for the chart workspace."""

import logging
import os
from dataclasses import dataclass
from math import isfinite

import pandas as pd
import requests

from services.market_data import normalize_history

logger = logging.getLogger(__name__)

TIMEFRAMES = {
    "1m": "1Min", "5m": "5Min", "15m": "15Min", "30m": "30Min", "60m": "1Hour",
    "1h": "1Hour", "1d": "1Day", "1wk": "1Week", "1mo": "1Month",
}
BAR_COLUMNS = {"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"}
LIVE_QUOTE_FEEDS = {"iex", "sip"}


@dataclass(frozen=True)
class StockQuote:
    bid: float
    ask: float
    at: pd.Timestamp

    def is_current(self, now):
        age = pd.Timestamp(now) - self.at
        return pd.Timedelta(0) <= age <= pd.Timedelta(seconds=60)


def alpaca_available(symbol):
    return bool(symbol and "." not in symbol and "^" not in symbol
                and os.getenv("APCA_API_KEY_ID") and os.getenv("APCA_API_SECRET_KEY"))


def _unavailable(message):
    frame = pd.DataFrame()
    frame.attrs["alpaca_status"] = message
    return frame, None


def get_latest_quote(symbol, feed):
    if feed not in LIVE_QUOTE_FEEDS or not alpaca_available(symbol):
        return None
    try:
        response = requests.get(
            "https://data.alpaca.markets/v2/stocks/quotes/latest",
            params={"symbols": symbol, "feed": feed},
            headers={"APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
                     "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"]},
            timeout=5,
        )
        response.raise_for_status()
        row = response.json()["quotes"][symbol]
        bid, ask, at = float(row["bp"]), float(row["ap"]), pd.Timestamp(row["t"])
    except (requests.RequestException, KeyError, TypeError, ValueError, OverflowError):
        return None
    if not (isfinite(bid) and isfinite(ask) and 0 < bid <= ask and pd.notna(at) and at.tz is not None):
        return None
    return StockQuote(bid, ask, at)


def get_alpaca_history(symbol, period, interval):
    """Return chart history and the actual feed, or an empty frame on failure."""
    if not alpaca_available(symbol) or interval not in TIMEFRAMES:
        return pd.DataFrame(), None

    unit = next((unit for unit in ("mo", "y", "d") if period.endswith(unit)), "")
    amount = period.removesuffix(unit) if unit else ""
    if not amount.isdigit() or int(amount) <= 0:
        return pd.DataFrame(), None
    start = pd.Timestamp.now(tz="UTC") - pd.DateOffset(
        **{{"mo": "months", "y": "years", "d": "days"}[unit]: int(amount)}
    )
    feed = os.getenv("NAMA_ALPACA_FEED", "iex").strip().lower()
    if feed not in {"iex", "sip", "delayed_sip"}:
        return _unavailable("إعداد تغذية Alpaca غير صالح.")
    try:
        response = requests.get(
            "https://data.alpaca.markets/v2/stocks/bars",
            params={"symbols": symbol, "timeframe": TIMEFRAMES[interval],
                    "start": start.isoformat(), "sort": "desc", "limit": 1000,
                    "adjustment": "all", "feed": feed},
            headers={"APCA-API-KEY-ID": os.environ["APCA_API_KEY_ID"],
                     "APCA-API-SECRET-KEY": os.environ["APCA_API_SECRET_KEY"]},
            timeout=8,
        )
        response.raise_for_status()
        payload = response.json()
        grouped = payload.get("bars") if isinstance(payload, dict) else None
        bars = grouped.get(symbol) if isinstance(grouped, dict) else None
        if not isinstance(bars, list) or not bars:
            return _unavailable("لم تُرجع تغذية Alpaca شموعًا لهذا الرمز والفاصل.")
        frame = pd.DataFrame.from_records(bars)
        timestamps = pd.to_datetime(frame.pop("t"), utc=True, errors="coerce")
        frame.index = pd.DatetimeIndex(timestamps).tz_convert("America/New_York")
        frame = normalize_history(frame.loc[frame.index.notna()].rename(columns=BAR_COLUMNS))
    except requests.HTTPError as error:
        status = error.response.status_code if error.response is not None else "unknown"
        logger.warning("Alpaca price history HTTP status: %s", status)
        messages = {
            400: "رفض Alpaca معلمات طلب الأسعار.",
            401: "رفض Alpaca بيانات المصادقة.",
            403: "التغذية المطلوبة غير متاحة لهذا الحساب في Alpaca.",
            429: "بلغ Alpaca حد الطلبات. أعد المحاولة بعد قليل.",
        }
        return _unavailable(messages.get(status, "تعذّر جلب الأسعار من Alpaca."))
    except requests.Timeout:
        return _unavailable("انتهت مهلة الاتصال بـ Alpaca.")
    except requests.RequestException as error:
        logger.warning("Alpaca price history connection failed: %s", type(error).__name__)
        return _unavailable("تعذّر الاتصال بـ Alpaca أو قراءة استجابته.")
    except (KeyError, TypeError, ValueError):
        logger.info("Alpaca price history had no usable bars.")
        return _unavailable("لم تتوفر شموع صالحة في استجابة Alpaca.")
    return (frame, feed) if not frame.empty else _unavailable("لم تتوفر شموع صالحة في استجابة Alpaca.")
