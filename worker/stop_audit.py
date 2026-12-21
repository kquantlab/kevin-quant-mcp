"""Read-only reconciliation of archived fills with pinned V112 daily bars. No engine imports."""
import csv, hashlib, io, json, math, re, threading
from contextlib import closing
from datetime import date
import backtest_jobs as jobs
import lab, report_reader as rr, s6_reader
from periods import Fault, check

ENGINE="baseline/V112_H30/v43_candidate_v112_h30_fresh_start_live_parity_v5.py"
CACHE="data/momentum_rs_top5_v12_broad_discovery_results/cache/"
ENT="candidate_v112_entries.csv"
PAGE=20

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def pinned(root,*names):
    capture=dict.fromkeys(names)
    try:
        jobs.snapshot(root,None,threading.Event(),capture=capture)
    except (OSError,ValueError) as exc:
        raise Fault("ARTIFACT_HASH_MISMATCH") from exc
    check(all(capture.values()),"ARTIFACT_MISSING")
    return capture

def script(filename,offset,grant):
    check(grant=="research.files","ACCESS_DENIED")
    check(isinstance(filename,str) and len(filename)<=256,"INVALID_REQUEST")
    check(type(offset)==int and 0<=offset<=16000000,"INVALID_REQUEST")
    root=s6_reader.DB.parents[1]
    if filename in (ENGINE,ENGINE.split("/")[-1]):
        name=ENGINE
        data=pinned(root,name)[name]
    else:
        match=re.fullmatch(r"experiments/(E[0-9]{3,10})/r([0-9]{3,8})/experiment\.py",filename)
        check(match and int(match[2])>0,"ACCESS_DENIED")
        eid,revision=match[1],int(match[2])
        name=f"experiments/{eid}/r{revision:03d}/experiment.py"
        check(name==filename and eid!="E000","ACCESS_DENIED")
        with closing(lab.db()) as c:
            payload=rr.resolve(c,eid,revision)[-1]
        data=rr.bytes_for(root/name,payload["evidence"]["code"])
    text=data.decode("utf-8-sig")
    end=offset+12000
    return dict(filename=name,sha256=sha(data),text=text[offset:end],offset=offset,
                first_line=text.count("\n",0,offset)+1,next_offset=end if end<len(text) else None)

def one(rows):
    check(len(rows)==1,"TRADE_NOT_FOUND" if not rows else "REPORT_INCONSISTENT")
    return rows[0]

def records(raw):
    return csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))

def daily(raw,entry,trade):
    """Independent reconstruction of V112 L799, 7057, 18870. Exit day is fill-only."""
    start,end=entry["trade_date"],trade["exit_date"]
    signal=entry["signal_date"]
    avg=peak=float(entry["entry_price"])
    prev=atr=None
    rows=[]
    for i,r in enumerate(records(raw)):
        day=r["Date"][:10]
        if day>end:break
        hi,lo,close,op=[float(r[k]) for k in ("high","low","close","open")]
        check(all(math.isfinite(v) and v>0 for v in (hi,lo,close,op)),"INVALID_CSV_SCHEMA")
        tr=hi-lo if prev is None else max(hi-lo,abs(hi-prev),abs(lo-prev))
        atr=tr if atr is None else (13*atr+tr)/14
        prev=close
        if day<signal:continue
        row=dict(date=day,open=op,high=hi,low=lo,close=close,volume=r["volume"])
        rows.append(row)
        if day==signal or day==end:
            row["phase"]="signal" if day==signal else "exit_open_only"
            continue
        check(day>=start and i>=13,"INSUFFICIENT_DATA")
        if day==trade["v56_addback_trade_date"]:
            avg=float(trade["entry_price"])
            row["addback"]=True
        peak=max(peak,close)
        up=peak/avg-1
        hard=avg*.90
        trail=floor=None
        if up>=.08:
            trail=peak*(1-min(.16,max(.07,3*atr/close)))
            if up>=.1:floor=avg*(1.2 if up>=.50 else 1.08 if up>=.25 else 1.0025)
        dynamic=max(trail,floor or 0) if trail else None
        row.update(phase="close_check",avg_entry=avg,highest_close=peak,atr=atr,hard_stop=hard,
                   chandelier=trail,profit_floor=floor,dynamic_stop=dynamic,
                   combined_threshold=max(hard,dynamic or 0),low_crossed_hard=lo<=hard,
                   hard_trigger=close<=hard,dynamic_trigger=dynamic is not None and close<=dynamic)
    check(len(rows)>=3 and rows[0]["date"]==signal and rows[1]["date"]==start and
          rows[-1]["date"]==end and len(rows)-2==int(float(trade["holding_bars"])),"INSUFFICIENT_DATA")
    return rows

def trace(eid,rev,symbol,entry_date,offset):
    check(type(rev)==int and rev>0 and type(offset)==int and offset>=0 and
          isinstance(symbol,str) and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}",symbol)
          and isinstance(entry_date,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",entry_date),"INVALID_REQUEST")
    try:date.fromisoformat(entry_date)
    except ValueError:raise Fault("INVALID_REQUEST") from None
    root=s6_reader.DB.parents[1]
    with closing(lab.db()) as c:
        meta,folder,hashes,_,_,payload=rr.resolve(c,eid,rev)
    ev=payload["evidence"] if payload else {}
    if payload:check(ev.get("inputs")==jobs.PIN,"ARTIFACT_HASH_MISMATCH")
    def select(name,key):
        data=rr.bytes_for(folder/name,hashes.get(name))
        return one([r for r in records(data) if r["symbol"]==symbol and r[key]==entry_date
                    and (key=="entry_date" or r.get("entry_execution_source"))])
    trade=select(rr.TR,"entry_date")
    entry=select(ENT,"trade_date")
    cache=CACHE+symbol+".csv"
    inputs=pinned(root,ENGINE,cache)
    fp=dict(engine_pin=jobs.PIN,source=sha(inputs[ENGINE]),ohlc=sha(inputs[cache]),
            trades=hashes[rr.TR],entries=hashes[ENT],observed_engine_recorded=ev.get("observer"))
    if payload:
        wrapper=root/"experiments"/eid/f"r{rev:03d}"/"experiment.py"
        fp["wrapper"]=sha(rr.bytes_for(wrapper,ev.get("code")))
    risk=None
    if ev.get("risk"):
        raw=rr.bytes_for(folder/"risk.jsonl",ev["risk"]["ledger_sha256"])
        fp["risk"]=sha(raw)
        risk=one([x for x in map(json.loads,raw.splitlines()) if x.get("filled") and
                  x["symbol"]==symbol and x["date"]==entry_date])
    rows=daily(inputs[cache],entry,trade)
    last=rows[-2]
    check(offset<len(rows),"INVALID_REQUEST")
    q=float(trade["shares"])
    gross=q*(float(trade["exit_price"])-float(trade["entry_price"]))
    costs=sum(float(trade[k]) for k in ("entry_commission","exit_commission","exit_regulatory_fees"))
    def same(a,b):return math.isclose(float(a),float(b),rel_tol=1e-8,abs_tol=1e-6)
    checks=dict(net=same(gross-costs,trade["pnl"]),peak=same(last["highest_close"],trade["highest_close"]),
                atr=same(last["atr"],trade["exit_atr"]),average=same(last["avg_entry"],trade["entry_price"]),
                no_prior_trigger=not any(r["hard_trigger"] or r["dynamic_trigger"] for r in rows[1:-2]),
                hard_reason=last["hard_trigger"]==(trade["reason"]=="stop_loss"),
                dynamic=same(last["dynamic_stop"] or -math.inf,trade["exit_effective_stop"]))
    for side,row,bar,factor in (("entry",entry,rows[1],1.0025),("exit",trade,rows[-1],.9975)):
        if row[side+"_execution_source"]=="DAILY_OPEN_SLIPPAGE":
            checks[side+"_open"]=same(bar["open"],row[side+"_reference_price"]) and same(bar["open"]*factor,row[side+"_price"])
        else:checks[side+"_open"]=None
    threshold=last["hard_stop"]
    execution=float(trade["exit_reference_price"])
    # Signed bridge for the final lot, including any blended entry. Positive = loss.
    bridge=dict(to_hard_stop=q*(float(trade["entry_price"])-threshold),
        hard_stop_to_signal_close=q*(threshold-last["close"]),
        close_to_exit_reference=q*(last["close"]-execution),
        exit_slippage=float(trade["exit_slippage_cost"]),explicit_costs=costs)
    checks["bridge"]=same(sum(bridge.values()),-float(trade["pnl"]))
    checks["fees"]=same(costs,trade["total_explicit_cost"])
    checks["signal"]=same(rows[0]["close"],entry["signal_close"])
    if risk:
        checks["initial_size"]=same(float(entry["allocation"])-float(entry["entry_commission"]),
                                     risk["filled"]*float(entry["entry_price"]))
    return dict(experiment_id=eid,revision=rev,symbol=symbol,entry_date=entry_date,
        git_sha=meta.get("git_sha"),hard_stop_loss_bridge=bridge if last["hard_trigger"] else None,
        first_low_touch=next((r["date"] for r in rows if r.get("low_crossed_hard")),None),
        hard_trigger_close=last["close"] if last["hard_trigger"] else None,
        source=ENGINE,cache=cache,sha256=fp,lines=dict(atr=799,dynamic=7057,stop=18885,exit=19044,fees=19054,addback=19544,entry=20413),
        raw_entry=entry,raw_trade=trade,initial_risk=risk,initial_stop=rows[1]["hard_stop"],
        exit_signal_date=last["date"],exit_signal_close=last["close"],execution_reference=float(trade["exit_reference_price"]),
        gross_after_slippage=gross,explicit_costs=costs,net=gross-costs,
        checks=checks,reconciled=all(v is True for v in checks.values()),
        method="Reconstructed from frozen daily bars and archived fills. Close checks only. Exit-day HLC excluded. Slippage included in fills. No intraday or broker confirmation.",
        daily=rows[offset:offset+PAGE],offset=offset,total=len(rows),next_offset=offset+PAGE if offset+PAGE<len(rows) else None)
