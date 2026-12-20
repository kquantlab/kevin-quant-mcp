"""Apply audited hooks to the disposable, already observed engine only."""
import hashlib
from pathlib import Path

KERNEL = Path(__file__).with_name("account_risk.py")
VARIANT = "account_risk_v1"
BASIS = "v112_signal_close"
CONTROL = "b3738cde0a9cb24c23ce54b483dbdf4ae9505dc7"
FIELDS = {"variant","risk_basis","risk_budget_pct","baseline_experiment_id","baseline_revision"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def instrument(stage, pct):
    if type(pct) not in (int,float) or not 0 <= pct <= 100:
        raise ValueError("risk budget")
    engine=stage/"baseline/V112_H30/v43_candidate_v112_h30_fresh_start_live_parity_v5.py"
    src=engine.read_text(encoding="utf8")
    start=src.index("def run_backtest_v56(")
    end=src.index("\ndef ",start+1)
    body=src[start:end]
    def before(anchor, code):
        nonlocal body
        if body.count(anchor)!=1:
            raise ValueError("risk hook mismatch")
        body=body.replace(anchor,code+"\n"+anchor)
    before("        # 1. Existing-position exits.",'''        _risk_equity = decision_equity(cash, positions, all_data, signal_date)''')
    before("            entry_price, entry_execution_source, entry_reference_price = (",'''            if not FRESH_LIVE_PARITY_WHOLE_SHARES:
                raise ValueError("whole shares required")
            _risk_price = float(item["signal_close"])
            _risk_limit, _risk_budget = risk_plan(
                _risk_equity, _risk_price, _risk_pct, STOP_LOSS_PCT, _v110_entry_slip,
                _v110_exit_slip, calculate_commission, calculate_sell_regulatory_fees)''')
    marker="                shares = float(math.floor(max(0.0, target_value) / signal_close))"
    if body.count(marker)!=1:
        raise ValueError("quantity hook mismatch")
    body=body.replace(marker,marker+'''
                _uncapped = int(shares)
                if _risk_limit is not None:
                    shares = float(min(_uncapped, _risk_limit))
                _risk_row = dict(kind="entry",symbol=item["symbol"],signal=str(signal_date)[:10],
                    date=str(trade_date)[:10],equity=_risk_equity,reference=_risk_price,
                    budget=_risk_budget,limit=_risk_limit,original=_uncapped,capped=int(shares))
                if shares <= 0 and _uncapped > 0:
                    risk_write(RESULT_DIR,dict(_risk_row,filled=0,planned=0,reason="risk_cap"))
                    with (RESULT_DIR/"skips.jsonl").open("a",encoding="utf8") as _stream:
                        _stream.write(_risk_json.dumps([str(trade_date)[:10],item["symbol"],"risk_cap"])+"\\n")
                    continue''')
    before('            entry_slippage_cost = shares * (', '''            _planned = planned_loss(shares, _risk_price, STOP_LOSS_PCT, _v110_entry_slip,
                _v110_exit_slip, calculate_commission, calculate_sell_regulatory_fees)
            risk_write(RESULT_DIR,dict(_risk_row,filled=int(shares),planned=_planned,reason="filled"))''')
    audit='                    with (RESULT_DIR / "skips.jsonl").open("a",encoding="utf8") as _audit:'
    if body.count(audit)!=2:
        raise ValueError("skip hook mismatch")
    body=body.replace(audit,'''                    risk_write(RESULT_DIR,dict(_risk_row,filled=0,planned=0,reason="legacy_skip"))
'''+audit)
    before('                            _v563_log_cash_event("ADD_BACK",', '''                            _risk_exit = pos.entry_price * (1 - STOP_LOSS_PCT) * (1 - _v110_exit_slip)
                            _risk_after = (pos.cost - pos.shares * _risk_exit +
                                calculate_commission(pos.shares,pos.shares*_risk_exit) +
                                calculate_sell_regulatory_fees(pos.shares,pos.shares*_risk_exit))
                            risk_write(RESULT_DIR,dict(kind="addback",symbol=symbol,date=str(trade_date)[:10],
                                entry=str(pos.entry_date)[:10],shares=int(pos.shares),loss=_risk_after))''')
    code=src[:start]+KERNEL.read_text(encoding="utf8")+f"\n_risk_pct={pct!r}\n"+body+src[end:]
    engine.write_text(code,encoding="utf8")
    return digest(engine)
