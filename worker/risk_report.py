"""Post-fill observations only. Never used for sizing."""
import json
import platform
from pathlib import Path
from importlib.metadata import version
import risk_variant as rv
import attribution as a


def summarize(folder, spec, report, ref):
    output=folder/"output"
    path=output/"risk.jsonl"
    if not path.exists():
        path.touch(exist_ok=False)
    rows=[json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
    initial={}
    count=blocked=over=0
    budget_pct=spec["risk_budget_pct"]
    actual={(r["symbol"],r["trade_date"]):r for r in a.read(output/"candidate_v112_entries.csv")
            if r["entry_execution_source"]}
    for r in rows:
        if r["kind"]=="addback":
            original=initial[(r["symbol"],r["entry"])]
            r["initial_budget"]=original["budget"]
            r["above_initial_budget"]=bool(original["budget"] is not None and r["loss"]>original["budget"])
            over+=r["above_initial_budget"]
            continue
        a.check(r["signal"]<r["date"] and 0<=r["filled"]<=r["capped"]<=r["original"])
        if budget_pct:
            a.check(r["capped"]==min(r["original"],r["limit"]))
            a.check(not r["filled"] or r["planned"]<=r["budget"]+1e-8)
        else:
            a.check(r["original"]==r["capped"] and r["limit"] is None)
        count+=r["original"]>r["capped"]
        blocked+=r["reason"]=="risk_cap"
        if r["filled"]:
            key=r["symbol"],r["date"]
            entry=actual.pop(key)
            a.check(abs(float(entry["allocation"])-float(entry["entry_commission"])-
                        r["filled"]*float(entry["entry_price"]))<1e-6)
            initial[key]=r
    a.check(not actual)
    realized=[]
    for t in report["trades"]:
        row=initial[(t["symbol"],t["entry"])]
        if row["equity"]:
            realized.append(-100*t["pnl"]/row["equity"])
    winners={(x[0],x[1]):x[2] for x in ref["winners"]}
    paired=[t for t in report["trades"] if (t["symbol"],t["entry"]) in winners]
    report["risk"]=rows
    report["stats"]["account_risk"]=dict(basis=rv.BASIS,budget_pct=budget_pct,
        initial_fills=len(initial),truncated=count,blocked=blocked,
        missing_mark=sum(r["kind"]=="entry" and r["equity"] is None for r in rows),
        addbacks=sum(r["kind"]=="addback" for r in rows),addbacks_over_initial_budget=over,
        losses_ge_5pct=sum(x>=5 for x in realized),max_loss_pct=max([0]+realized),
        basis_matched=len(realized),control_winners=len(winners),paired_closed=len(paired),
        paired_pnl=sum(t["pnl"] for t in paired),control_winner_pnl=sum(winners.values()))
    report["evidence"]["risk"]=dict(variant=rv.VARIANT,basis=rv.BASIS,
        control_git_sha=rv.CONTROL,kernel_sha256=rv.digest(rv.KERNEL),
        instrument_sha256=rv.digest(Path(rv.__file__)),report_sha256=rv.digest(Path(__file__)),
        ledger_sha256=rv.digest(path),python=platform.python_version(),
        dependencies={k:version(k) for k in ("numpy","pandas","yfinance")})
