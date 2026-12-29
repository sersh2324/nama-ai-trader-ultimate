"""Reviewed scanner filters, event context, and universe-wide historical research."""

import re
from dataclasses import dataclass

import pandas as pd

from services import breakouts
from services.backtest import run_backtest

UNIVERSES = {
    "السعودي": ("2222.SR", "1120.SR", "2010.SR", "1180.SR", "7010.SR", "1211.SR", "2082.SR", "4001.SR"),
    "الأمريكي": ("AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL", "JPM", "XOM"),
}
FOMC_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
# Meeting end dates verified against the Federal Reserve calendar on 2026-12-25.
FOMC_DAYS = ("2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29",
             "2026-09-16", "2026-10-28", "2026-12-09", "2027-01-27", "2027-03-17",
             "2027-04-28", "2027-06-09", "2027-07-28", "2027-09-15", "2027-10-27", "2027-11-17")
TEMPLATES = {
    "قرب المقاومة مع نشاط الحجم": "قريب من المقاومة وحجم أعلى من المعتاد",
    "اختراق مؤكد مع اتجاه يومي": "اختراق مؤكد واتجاه يومي صاعد",
    "شروط الثلاثة على 15 دقيقة": "اختراق مؤكد على 15 دقيقة واتجاه يومي صاعد وحجم أعلى من المعتاد",
}


@dataclass(frozen=True)
class Filter:
    market: str | None
    near: bool
    breakout: bool
    volume: bool
    trend: bool
    interval: str | None


def read_filter(question):
    """Turn supported Arabic phrases into inspectable booleans without executing text."""
    value = re.sub(r"[\u064b-\u065fـ]", "", question.casefold())
    value = value.translate(str.maketrans("أإآى٠١٢٣٤٥٦٧٨٩", "اااي0123456789"))
    for filler in ("ابغى", "ابغي", "اعرض لي", "اسهم", "اسهما", "سوق", "التي", "اللي", "شركات", "في السوق", "في"):
        value = re.sub(rf"(?<!\w){filler}(?!\w)", " ", value)
    parts = re.split(r"\s*(?:،|,|\s+و\s*|\s+مع\s+)\s*", value.strip())
    near = breakout = volume = trend = False
    interval = None
    market = None
    missed = []
    for part in parts:
        part = " ".join(part.split())
        if not part:
            continue
        part, market_matches = re.subn(r"\b(?:(?:ال)?سعودي(?:ة|ا)?|تداول)\b", "", part)
        if market_matches:
            market = "السوقان معًا" if market == "الأمريكي" else "السعودي"
        part, market_matches = re.subn(r"\b(?:(?:ال)?امريكي(?:ة|ا)?|امريكا)\b", "", part)
        if market_matches:
            market = "السوقان معًا" if market == "السعودي" else "الأمريكي"
        interval_match = re.search(r"(?:على|علي|فاصل)\s*(1|5|15|30|60)\s*(?:دقيقة|دقائق|د)(?!\w)", part)
        if interval_match:
            interval = interval_match[1] + "m"
            part = part[:interval_match.start()] + part[interval_match.end():]
        part = part.strip()
        if not part:
            continue
        if re.fullmatch(r"قريب[ة]? من (?:اختراق )?(?:مستوى )?(?:ال)?مقاومة", part):
            near = True
        elif re.fullmatch(r"(?:ال)?اختراق (?:مؤكد|تم تاكيده)", part):
            breakout = True
        elif re.fullmatch(r"(?:ال)?حجم(?:ها)? (?:اعلى|اعلي|اكبر) من (?:المعتاد|المتوسط)", part):
            volume = True
        elif re.fullmatch(r"(?:ال)?اتجاه (?:يومي|اليومي) صاعد", part):
            trend = True
        else:
            missed.append(part)
    return Filter(market, near, breakout, volume, trend, interval), missed


def requirements(rule):
    return [label for enabled, label in (
        (rule.near, "قرب الإغلاق من مقاومة 20 شمعة داخل مسافة ربع المخاطرة"),
        (rule.breakout, "إغلاق فوق مقاومة 20 شمعة سابقة"),
        (rule.volume, "حجم الشمعة أكبر من متوسط الشموع العشرين السابقة"),
        (rule.trend, "الإغلاق اليومي فوق EMA20، وEMA20 فوق EMA50"),
    ) if enabled]


def trend_ok(daily):
    if len(daily) < 60:
        return False
    close = daily["Close"]
    return bool(close.iloc[-1] > close.ewm(span=20, adjust=False).mean().iloc[-1] >
                close.ewm(span=50, adjust=False).mean().iloc[-1])


def matches(rule, frame, daily):
    if len(frame) < 21:
        return False
    close = frame["Close"].iloc[-1]
    if rule.breakout and not breakouts.is_breakout(close, breakouts.setup_levels(frame.iloc[:-1])):
        return False
    if rule.near:
        levels = breakouts.setup_levels(frame)
        if levels is None or not 0 <= levels["trigger"] - close <= levels["entry_ceiling"] - levels["trigger"]:
            return False
    if rule.volume:
        prior = frame["Volume"].iloc[-21:-1].mean()
        if not (prior > 0 and frame["Volume"].iloc[-1] > prior):
            return False
    return not rule.trend or trend_ok(daily)


def entry_opportunities(frame, strategy, start, *, require_volume=False):
    close, volume = frame["Close"], frame["Volume"]
    average = volume.rolling(20).mean().shift()
    count = 0
    for i in range(start, len(frame)):
        if require_volume and not (average.iloc[i] > 0 and volume.iloc[i] > average.iloc[i]):
            continue
        if strategy == breakouts.RETEST:
            eligible = breakouts.retest_levels(frame.iloc[i - 25:i + 1]) is not None
        else:
            eligible = breakouts.is_breakout(close.iloc[i], breakouts.setup_levels(frame.iloc[i - 20:i]))
        count += int(eligible)
    return count


def lab_rows(histories, symbols, strategy, fee, slippage, horizon, holdout, now):
    report, trades = [], []
    for symbol in symbols:
        frame = breakouts.completed_bars(histories.get(symbol, pd.DataFrame()), symbol, "1d", now)
        row = {"السهم": symbol, "الشموع المكتملة": len(frame)}
        if len(frame) < (200 if holdout else 61):
            report.append({**row, "الحالة": "بيانات غير كافية"})
            continue
        split = int(len(frame) * .70) if holdout else 59
        cutoff = frame.index[split]
        fills, stats = run_backtest(frame, strategy, 70, horizon, fee, slippage, evaluate_from=cutoff)
        _, stress = run_backtest(frame, strategy, 70, horizon, fee + .15, slippage + .25,
                                 evaluate_from=cutoff, entry_delay=1)
        opportunities = entry_opportunities(frame, strategy, split)
        report.append({**row, "من": str(cutoff.date()), "إلى": str(frame.index[-1].date()),
                       "شموع طابقت قاعدة الدخول": opportunities, "صفقات المحاكاة": stats["trades"],
                       "عائد بعد التكاليف %": stats["net_return_pct"], "أقصى تراجع %": stats["max_drawdown_pct"],
                       "صفقات التحمّل": stress["trades"], "عائد التحمّل %": stress["net_return_pct"],
                       "الحالة": "عدد صفقات محدود" if stats["trades"] < 10 else "اكتمل"})
        trades.extend({"symbol": symbol, **item} for item in fills.to_dict("records"))
    return report, trades


def filter_history(histories, symbols, rule, holdout, now):
    """Evaluate when a daily filter would have matched using only data then available."""
    results = []
    for symbol in symbols:
        frame = breakouts.completed_bars(histories.get(symbol, pd.DataFrame()), symbol, "1d", now)
        minimum = 60 if rule.trend else 21
        split = max(minimum - 1, int(len(frame) * .70) if holdout else 0)
        count = len(frame) - split - 1
        if count <= 0:
            results.append({"السهم": symbol, "الحالة": "بيانات غير كافية"})
            continue
        close = frame["Close"]
        checks = pd.Series(True, index=frame.index)
        if rule.breakout:
            checks &= close.gt(frame["High"].rolling(20).max().shift())
        if rule.near:
            resistance = frame["High"].rolling(20).max()
            risk = resistance - frame["Low"].rolling(5).min()
            checks &= (resistance - close).between(0, risk / 4) & risk.gt(0)
        if rule.volume:
            average = frame["Volume"].rolling(20).mean().shift()
            checks &= average.gt(0) & frame["Volume"].gt(average)
        if rule.trend:
            fast, slow = (close.ewm(span=n, adjust=False).mean() for n in (20, 50))
            checks &= close.gt(fast) & fast.gt(slow)
        index = checks.iloc[split:-1]
        next_move = (close.shift(-1) / close - 1).loc[index[index].index] * 100
        results.append({"السهم": symbol, "الشموع المقيمة": count, "مطابقات الفلتر": len(next_move),
                        "متوسط تغيّر الإغلاق التالي %": round(float(next_move.mean()), 3) if len(next_move) else None})
    return results


def calendar_rows(symbol, company, now):
    today = pd.Timestamp(now).tz_convert("Asia/Riyadh").normalize().date()
    start, end = today - pd.Timedelta(days=30), today + pd.Timedelta(days=90)
    rows = [{"date": day, "title": "اليوم الأخير لاجتماع الفيدرالي", "source": "الاحتياطي الفيدرالي",
             "url": FOMC_URL, "note": "موعد مجدول وقابل للتعديل · ساعة البيان في المصدر"}
            for day in FOMC_DAYS if start.isoformat() <= day <= end.isoformat()]
    rows.extend({"date": day, "title": title, "source": "Yahoo Finance", "url": None,
                 "note": f"{symbol} · تاريخ لدى المزوّد، راجع إفصاح الشركة لتأكيد الوقت"}
                for day, title in company or () if start.isoformat() <= day <= end.isoformat())
    return sorted(rows, key=lambda item: item["date"])
