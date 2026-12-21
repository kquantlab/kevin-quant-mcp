"""Read-only resolver. No caller-supplied filesystem names."""
import csv, hashlib, io, json, os, re, traceback, uuid
from contextlib import closing
from pathlib import Path
import attribution, history, project_files, s6_reader
from periods import Fault, check, iso, near, number, reconcile, series

QQQ="c71aa9f737f0937b9f1d4af5da1e4b884bf1a1bffc0ab149c7364873dd6bc642"
SECTIONS={"risk","annual","monthly","summary","groups","evidence","trades","winners","skips"}
H30="candidate_h30_wealth.csv"
EQ="candidate_v112_equity.csv"
TR="candidate_v112_trades.csv"
MONTH="h30_monthly_performance.csv"
SUMMARY="fresh_start_summary.csv"
SCHEMA={
 H30:"date total_wealth strategy_balance reserve_balance underlying_v112_equity total_drawdown",
 EQ:"date strategy_equity cash invested_value positions drawdown risk_state",
 TR:"exit_date pnl pnl_pct",
 MONTH:"month start_date end_date start_wealth end_wealth profit return_pct intra_month_maxdd_pct end_strategy_balance end_reserve_balance",
 SUMMARY:"actual_start actual_end initial_capital final_wealth total_return_pct profit max_drawdown_pct",
}
MESSAGES={
 "TRADE_NOT_FOUND":"Closed trade or entry not found for this symbol and date.",
 "LAB_ACCESS_REQUIRED":"Approve research.lab to append Lab notes.",
 "EXPERIMENT_NOT_FOUND":"Experiment not found in authorized sources.",
 "REVISION_NOT_FOUND":"Requested revision does not exist.",
 "EXPERIMENT_NOT_COMPLETED":"Experiment has not completed.",
 "UNSUPPORTED_SECTION":"Unsupported report section or curve.",
 "REPORT_DATA_MISSING":"Registered report data unavailable.",
 "ARTIFACT_MISSING":"Required registered artifact is missing.",
 "ARTIFACT_HASH_MISMATCH":"Artifact SHA-256 verification failed.",
 "INVALID_CSV_SCHEMA":"Required CSV columns missing or malformed.",
 "INVALID_EQUITY_CURVE":"Invalid dates, daily values or session coverage.",
 "INSUFFICIENT_DATA":"No daily observations.",
 "INTERNAL_ERROR":"Local diagnostic recorded if available.",
 "REPORT_INCONSISTENT":"Daily, monthly, trade or summary reconciliation failed.",
 "UNSUPPORTED_CASH_FLOW":"External flows are unsupported.",
 "INVALID_REQUEST":"Invalid request fields.",
 "ACCESS_DENIED":"Path is not permitted.",
}
def failure(exc,kw):
    trace=uuid.uuid4().hex
    code=exc.code if isinstance(exc,Fault) else "INTERNAL_ERROR"
    try:
        folder=Path(os.getenv("LOCALAPPDATA",Path.home()))/"KevinQuantV23"/"diagnostics"
        folder.mkdir(parents=True,exist_ok=True)
        with (folder/"report.log").open("a",encoding="utf8") as f:
            print(trace,code,file=f)
            traceback.print_exception(type(exc),exc,exc.__traceback__,file=f)
    except OSError:pass
    eid=kw.get("experiment_id")
    rev=kw.get("revision",0)
    section=kw.get("section",kw.get("curve"))
    err=dict(code=code,message=MESSAGES[code],trace_id=trace,
             experiment_id=eid if isinstance(eid,str) and re.fullmatch("E[0-9]{3,10}",eid) else None,
             revision=rev if type(rev)==int else None,section=section if isinstance(section,str) and section in SECTIONS|{"h30","strategy"} else None)
    result=dict(ok=False,error=err)
    if hasattr(exc,"state"):result["state"]=exc.state
    return result

def guard(fn,kw):
    try:
        result=fn()
        json.dumps(result,allow_nan=False)
        return result
    except Exception as exc:
        return failure(exc,kw)

def resolve(c,eid,rev,lab_access=True):
    import lab
    check(isinstance(eid,str) and re.fullmatch("E[0-9]{3,10}",eid) and type(rev)==int and rev>=0,"INVALID_REQUEST")
    root=s6_reader.DB.parents[1]
    if eid=="E000":
        rows=c.execute("SELECT * FROM backtest_results WHERE experiment_id=? ORDER BY revision DESC",(eid,)).fetchall()
        check(rows,"EXPERIMENT_NOT_FOUND")
        row=next((x for x in rows if not rev or x["revision"]==rev),None)
        check(row is not None,"REVISION_NOT_FOUND")
        files=c.execute("SELECT file,sha256,row_count FROM artifacts WHERE run_id=?",(row["run_id"],)).fetchall()
        hashes={x[0]:x[1] for x in files}
        count=next((x[2] for x in files if x[0]==TR),None)
        meta=dict(experiment_id=eid,revision=row["revision"],state="completed",index="S6")
        return meta,root/attribution.RESULT,hashes,dict(row),count,None
    check(lab_access,"EXPERIMENT_NOT_FOUND")
    rows=lab.fetch(c,eid,rev)
    if not rows:
        raise Fault("REVISION_NOT_FOUND" if rev and lab.fetch(c,eid) else "EXPERIMENT_NOT_FOUND")
    row=rows[0]
    if row["state"]!="completed":
        exc=Fault("EXPERIMENT_NOT_COMPLETED")
        exc.state=lab.public(row)["state"] if "spec" in row else row["state"]
        raise exc
    check(row["result"],"REPORT_DATA_MISSING")
    payload=json.loads(row["result"])
    spec=json.loads(row["spec"])
    folder=root/"experiments"/eid/f"r{row['revision']:03d}"/"output" if spec["exposure_pct"] else root/attribution.RESULT
    return (lab.public(row),folder,payload.get("evidence",{}).get("output",{}),
            payload.get("metrics",{}),payload.get("stats",{}).get("count"),payload)

def bytes_for(p,expected):
    root=s6_reader.DB.parents[1]
    check(expected,"REPORT_DATA_MISSING")
    try:
        check(p.resolve()==p and p.is_relative_to(root) and project_files.safe(p,root),"ACCESS_DENIED")
        check(p.stat().st_size<=536870912,"INVALID_CSV_SCHEMA")
        raw=p.read_bytes()
    except FileNotFoundError:raise Fault("ARTIFACT_MISSING") from None
    check(hashlib.sha256(raw).hexdigest()==expected,"ARTIFACT_HASH_MISMATCH")
    return raw

def parse(raw,name):
    try:
        text=raw.decode("utf-8-sig")
        if name==TR and not text.strip():return []
        rows=csv.DictReader(io.StringIO(text,newline=""),strict=True)
        names=rows.fieldnames or []
        check(set(SCHEMA[name].split())<=set(names) and len(names)==len(set(names)),"INVALID_CSV_SCHEMA")
        result=list(rows)
        check(all(None not in r and None not in r.values() for r in result),"INVALID_CSV_SCHEMA")
        return result
    except (csv.Error,UnicodeError):raise Fault("INVALID_CSV_SCHEMA") from None

def load(res):
    meta,folder,hashes,metrics,count,_=res
    def read(name):return parse(bytes_for(folder/name,hashes.get(name)),name)
    summary=read(SUMMARY)
    check(len(summary)==1 and metrics,"REPORT_DATA_MISSING")
    summary=summary[0]
    for k in ("initial_capital","final_wealth","profit","total_return_pct","max_drawdown_pct"):
        check(k in metrics,"REPORT_DATA_MISSING")
        near(metrics[k],summary[k],1e-8 if k.endswith("_pct") else .01)
    spec=meta.get("spec",{})
    for k,col in (("start","actual_start"),("end","actual_end"),("capital","initial_capital")):
        if k in spec:
            check(spec[k]==(number(summary[col]) if k=="capital" else summary[col]),"REPORT_INCONSISTENT")
    raw=bytes_for(s6_reader.DB.parents[1]/history.CACHE/"QQQ.csv",QQQ)
    calendar=[r["Date"] for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))]
    w,e=read(H30),read(EQ)
    daily=series(w,e,summary,calendar)
    return summary,calendar,w,e,daily,read

def curve(c,kw,access):
    eid=kw.get("experiment_id")
    res=resolve(c,eid,kw.get("revision",0),access)
    kind=kw.get("curve","h30")
    check(kind in ("h30","strategy"),"UNSUPPORTED_SECTION")
    start,end=kw.get("start",""),kw.get("end","")
    offset,limit=kw.get("offset",0),kw.get("limit",20)
    check(type(offset)==int and offset>=0 and type(limit)==int and 1<=limit<=50,"INVALID_REQUEST")
    if start:iso(start)
    if end:iso(end)
    check(not start or not end or start<=end,"INVALID_REQUEST")
    _,_,w,e,_,_=load(res)
    keys=("strategy_balance reserve_balance total_wealth total_drawdown" if kind=="h30" else "strategy_equity cash invested_value positions drawdown").split()
    rows=[]
    for x in w if kind=="h30" else e:
        if start and x["date"]<start or end and x["date"]>end:continue
        d=dict(date=x["date"],**{k:number(x[k]) for k in keys})
        if kind=="strategy":d.update(risk_state=x["risk_state"],positions=int(d["positions"]))
        rows.append(d)
    return dict(experiment_id=eid,revision=res[0]["revision"],curve=kind,drawdown_unit="fraction",
                rows=rows[offset:offset+limit],next_offset=offset+limit if offset+limit<len(rows) else None)

def report(eid,revision,section,offset):
    import lab
    check(section in SECTIONS,"UNSUPPORTED_SECTION")
    check(type(offset)==int and offset>=0,"INVALID_REQUEST")
    with closing(lab.db()) as c:
        c.execute("PRAGMA query_only=ON")
        c.execute("BEGIN")
        res=resolve(c,eid,revision)
    meta,folder,hashes,metrics,count,payload=res
    if "spec" in meta and section in ("annual","monthly"):
        meta["spec"]={**history.DEFAULT,**meta["spec"]}
    if section not in ("annual","monthly"):
        if payload is None:
            if section=="summary":return dict(**meta,metrics=metrics,stats={"count":count})
            if section=="evidence":return dict(**meta,evidence={"output":hashes})
            raise Fault("REPORT_DATA_MISSING")
        check((section=="summary" and "metrics" in payload) or section in payload,"REPORT_DATA_MISSING")
        if section=="summary":
            meta.update({k:payload[k] for k in ("metrics","stats","baseline","delta","memory","baseline_id","baseline_revision") if k in payload})
        elif section=="groups":
            meta[section]={k:v[offset:offset+100] for k,v in payload[section].items()}
            meta["next_offset"]=offset+100 if any(len(v)>offset+100 for v in payload[section].values()) else None
        elif section=="risk":
            rows=payload["risk"]
            meta.update(risk=rows[offset:offset+20],next_offset=offset+20 if len(rows)>offset+20 else None)
        elif section=="evidence":meta[section]=payload[section]
        else:
            size=20 if section=="trades" else 50
            meta[section]=payload[section][offset:offset+size]
            meta["next_offset"]=offset+size if len(payload[section])>offset+size else None
        return meta
    summary,cal,w,e,daily,read=load(res)
    check(type(count)==int,"REPORT_DATA_MISSING")
    legacy=read(MONTH)
    result=reconcile(daily,read(TR),cal,summary,legacy,count)
    rows=result[section]
    if section=="annual":
        view={r["period"]:dict(r,start=r["start_wealth"],end=r["end_wealth"],drawdown_pct=r["max_drawdown_pct"],
                               peak=max([r["start_wealth"]]+[d["end"] for d in daily if d["date"].startswith(r["period"])])) for r in rows}
    else:
        view=[dict(r,month=r["period"],intra_month_maxdd_pct=r["max_drawdown_pct"],
                   end_strategy_balance=number(old["end_strategy_balance"]),end_reserve_balance=number(old["end_reserve_balance"]))
              for r,old in zip(rows,legacy)][offset:offset+50]
    return dict(**meta,ok=True,**{section:view},next_offset=offset+50 if section=="monthly" and offset+50<len(rows) else None,
                full_history_max_drawdown_pct=number(summary["max_drawdown_pct"]),
                verified_sha256={k:hashes[k] for k in SCHEMA},
                legacy_csv_check="verified_first_close_and_global_drawdown",
                legacy_different_months=result["legacy_differences"],
                convention="USD, pct=100*ratio, previous close or initial capital, period-local drawdown, close-to-close excluding inception, daily 252 sample SD and negative-only sample SD, cash excludes reserve, no external flows, closed V112 by exit date, net >=50%")


def directory(root,args):
    import lab
    eid=args["path"].split("/")[1]
    with closing(lab.db()) as c:
        meta,folder,hashes,_,_,_=resolve(c,eid,0)
    base=s6_reader.DB.parents[1]
    actual=folder.relative_to(base).as_posix()
    for name in SCHEMA:bytes_for(folder/name,hashes.get(name))
    data=project_files.dispatch(root,"list_directory",**{**args,"path":actual})
    return dict(**data,resolved_path=actual,revision=meta["revision"],verified=list(SCHEMA))
