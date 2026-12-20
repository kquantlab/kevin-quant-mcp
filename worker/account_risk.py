"""Pure, first-entry-only risk budget. No historical wealth or fill lookup."""
import math as _risk_math
import json as _risk_json


def decision_equity(cash, positions, data, signal):
    # Capture BEFORE next-session exits change cash or holdings. Strict close marks.
    balance = float(cash)
    for symbol, position in positions.items():
        frame = data[symbol]
        if signal not in frame.index:
            return None
        close = float(frame.loc[signal, "close"])
        if not _risk_math.isfinite(close) or close <= 0:
            return None
        balance += float(position.shares) * close
    return balance if _risk_math.isfinite(balance) and balance > 0 else None


def planned_loss(q, price, stop, buy_slip, sell_slip, commission, fees):
    buy = price * (1 + buy_slip)
    sell = buy * (1 - stop) * (1 - sell_slip)
    return (q * (buy - sell) + commission(q, q * buy) +
            commission(q, q * sell) + fees(q, q * sell))


def risk_plan(equity, price, pct, stop, buy_slip, sell_slip, commission, fees):
    if not (0 <= pct <= 100 and 0 < stop < 1 and 0 <= buy_slip < 1 and 0 <= sell_slip < 1):
        raise ValueError("risk inputs")
    def loss(q):
        return planned_loss(q, price, stop, buy_slip, sell_slip, commission, fees)
    budget = equity * pct / 100 if equity is not None else None
    if pct == 0:
        return None, None
    if budget is None or not _risk_math.isfinite(price) or price <= 0:
        return 0, budget
    lo, hi = 0, int(budget / (price * stop)) + 2
    while hi - lo > 1:
        mid = (hi + lo) // 2
        if loss(mid) <= budget:
            lo = mid
        else:
            hi = mid
    return lo, budget


def risk_write(directory, record):
    with (directory / "risk.jsonl").open("a",encoding="utf8") as stream:
        stream.write(_risk_json.dumps(record,allow_nan=False)+"\n")
