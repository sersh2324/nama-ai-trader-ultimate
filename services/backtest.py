import numpy as np
import pandas as pd
from services import breakouts
from services.indicators import add_indicators
from strategies.rules import evaluate_strategy

def run_backtest(raw, strategy="trend_following", threshold=70, horizon=15,
                 fee_pct=0.15, slippage_pct=0.10, stop_atr=1.5, target_atr=2.5, *, evaluate_from=None, entry_delay=0, require_volume=False):
    empty = {"trades": 0, "win_rate_pct": 0.0, "net_return_pct": 0.0,
             "max_drawdown_pct": 0.0, "profit_factor": 0.0, "expectancy_pct": 0.0}
    if raw is None or len(raw) < 61:
        return pd.DataFrame(), empty
    d = add_indicators(raw)
    first_signal = d.index.searchsorted(evaluate_from) if evaluate_from is not None else 59
    trades, i = [], max(59, first_signal)
    breakout = strategy in breakouts.STRATEGIES
    if entry_delay not in (0, 1):
        raise ValueError("entry_delay must be zero or one")
    costs = (fee_pct + slippage_pct) / 100.0
    first_open = i + 1 + entry_delay
    baseline = {}
    if first_open < len(d):
        opening, closing = float(d["Open"].iloc[first_open]), float(d["Close"].iloc[-1])
        if np.isfinite(opening) and np.isfinite(closing) and opening > 0 and closing > 0:
            baseline = {"buy_hold_pct": round((closing / opening - 1 - costs) * 100, 2),
                        "buy_hold_start": str(d.index[first_open])}
    prior_volume = d["Volume"].rolling(20).mean().shift() if require_volume else None
    while i + 1 + entry_delay < len(d):
        if breakout:
            if strategy == breakouts.RETEST:
                levels = breakouts.retest_levels(d.iloc[i-25:i+1])
                eligible = levels is not None
            else:
                levels = breakouts.setup_levels(d.iloc[i-20:i])
                eligible = breakouts.is_breakout(d["Close"].iloc[i], levels)
            score = None
        else:
            signal_result = evaluate_strategy(d.iloc[:i+1], strategy)
            score = signal_result["score"]
            eligible = score >= threshold
        if eligible and require_volume:
            average = prior_volume.iloc[i]
            eligible = average > 0 and d["Volume"].iloc[i] > average
        if not eligible:
            i += 1
            continue
        entry_i = i + 1 + entry_delay
        entry = float(d["Open"].iloc[entry_i])
        atr = float(d["ATR"].iloc[i])
        valid_entry = np.isfinite(entry) and entry > 0
        if breakout:
            valid_entry = valid_entry and levels["trigger"] <= entry <= levels["entry_ceiling"]
            if entry_delay and breakouts.closed_exit(d["Close"].iloc[i + 1], levels):
                valid_entry = False
        else:
            valid_entry = valid_entry and np.isfinite(atr) and atr > 0
        if not valid_entry:
            i += 1
            continue
        if not breakout:
            stop, target = max(0, entry-stop_atr*atr), entry+target_atr*atr
        end_i = min(entry_i + horizon - 1, len(d)-1)
        exit_price, exit_i = float(d["Close"].iloc[end_i]), end_i
        exit_trigger_i = None
        reason = "انتهاء مدة الاحتفاظ" if end_i == entry_i + horizon - 1 else "نهاية البيانات"
        for j in range(entry_i, end_i+1):
            if breakout:
                # Close-based events can fill only at the next open.
                signal = breakouts.closed_exit(d["Close"].iloc[j], levels)
                if signal and j + 1 < len(d):
                    exit_i = j + 1
                    exit_price = float(d["Open"].iloc[exit_i])
                    if np.isfinite(exit_price) and exit_price > 0:
                        reason = signal
                        exit_trigger_i = j
                        break
                    exit_i, exit_price = end_i, float(d["Close"].iloc[end_i])
                continue
            op, lo, hi = map(float, (d["Open"].iloc[j], d["Low"].iloc[j], d["High"].iloc[j]))
            if 0 < op <= stop:
                exit_price, exit_i, reason = op, j, "وقف بعد فجوة"
                break
            if op >= target:
                exit_price, exit_i, reason = target, j, "هدف بعد فجوة"
                break
            # Conservative assumption if stop and target both hit in same candle.
            if lo <= stop:
                exit_price, exit_i, reason = stop, j, "وقف الخسارة"
                break
            if hi >= target:
                exit_price, exit_i, reason = target, j, "تحقق الهدف"
                break
        ret = (exit_price / entry - 1) - costs
        trades.append({"signal_date": str(d.index[i]),
                       "signal_reason": (breakouts.STRATEGIES[strategy] if breakout else
                                         "؛ ".join(signal_result.get("reasons") or ())),
                       "entry_date": str(d.index[entry_i]),
                       "exit_trigger_date": str(d.index[exit_i if exit_trigger_i is None else exit_trigger_i]),
                       "exit_date": str(d.index[exit_i]),
                       "entry": entry, "exit": exit_price,
                       "return_pct": ret*100, "reason": reason,
                       "holding_bars": exit_i-entry_i+1,
                       "score": score})
        i = exit_i + 1
    t = pd.DataFrame(trades)
    if t.empty:
        return t, {**empty, **baseline}
    rets = t["return_pct"].to_numpy()/100
    equity = np.cumprod(1+rets)
    curve = np.r_[1.0, equity]
    dd = curve/np.maximum.accumulate(curve)-1
    wins, losses = rets[rets>0], rets[rets<0]
    pf = wins.sum()/abs(losses.sum()) if len(losses) and abs(losses.sum()) else (float("inf") if len(wins) else 0.0)
    stats = {"trades": len(t), "win_rate_pct": round(float((rets>0).mean()*100),2),
             "net_return_pct": round(float((equity[-1]-1)*100),2),
             "max_drawdown_pct": round(float(dd.min()*100),2),
             "profit_factor": round(float(pf),2) if np.isfinite(pf) else "∞",
             "expectancy_pct": round(float(rets.mean()*100),3)}
    return t, {**stats, **baseline}
