"""No engine entry points. The real SQLite file is used only in mode=ro."""
from pathlib import Path
import sys,os,json,tempfile,math,io
from contextlib import closing
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import local_worker as worker,lab,report_reader as rr,periods as p

def err(code,fn):
    try:fn()
    except p.Fault as ex:
        assert ex.code==code,(code,ex)
        return
    raise AssertionError(code)

def unit():
    cal=["2024-12-27","2024-12-30","2024-12-31","2025-01-02","2025-01-03","2025-02-03"]
    daily=[dict(date=d,start=x,end=y,r=y/x-1,stock=40,cash=45,reserve=15) for d,x,y in
           zip(cal[1:5],[100,110,110,99],[110,110,99,99])]
    rows=p.period_rows(daily,[],cal,4)
    assert len(rows)==2 and rows[0]["partial_period"] and rows[1]["partial_period"]
    assert rows[1]["start_wealth"]==110 and rows[1]["closed_trades"]==0
    assert abs(rows[1]["max_drawdown_pct"]+10)<1e-10
    assert abs(p.compound(rows)+1)<1e-10
    assert p.ratio([0,0,0]) is None and p.ratio([.01]) is None and p.ratio([-.01,.02],True) is None
    assert p.ratio([-.02,-.01,.06],True)>0
    assert p.period_rows(daily,[dict(exit_date=cal[3],pnl=25,pnl_pct=.50)],cal,7)[1]["super_winners"]==1
    assert rr.parse(b"",rr.TR)==[]
    err("INVALID_CSV_SCHEMA",lambda:rr.parse(b"invalid\nx",rr.EQ))
    err("INSUFFICIENT_DATA",lambda:p.series([],[],{},[]))
    for bad in ("NaN","Infinity","-Infinity",""):
        err("INVALID_EQUITY_CURVE",lambda:p.number(bad))
    with tempfile.TemporaryDirectory() as tmp,patch.object(rr.s6_reader,"DB",Path(tmp)/"database/research.db"):
        path=Path(tmp)/"bad.csv"
        err("ARTIFACT_MISSING",lambda:rr.bytes_for(path,"abc"))
        path.write_bytes(b"bad")
        err("ARTIFACT_HASH_MISMATCH",lambda:rr.bytes_for(path,"abc"))
    print("PASS cross-year, first-day drawdown, partial periods, no trades, threshold, zero SD, nonfinite, missing/schema/hash")
    with closing(lab.db()) as c:
        res=rr.resolve(c,"E003",1)
        s,cal,w,e,daily,read=rr.load(res)
        for bad in (w[:1]+w,w[::-1],w[1:],w[:2]+w[3:]):
            err("INVALID_EQUITY_CURVE",lambda:p.series(bad,e,s,cal))
        err("UNSUPPORTED_CASH_FLOW",lambda:p.series([{**w[0],"external_flow":100}]+w[1:],e,s,cal))
        err("REPORT_INCONSISTENT",lambda:p.reconcile(daily,read(rr.TR),cal,s,read(rr.MONTH),999))
        err("REPORT_INCONSISTENT",lambda:p.reconcile(daily,read(rr.TR),cal,s,read(rr.MONTH)[1:],res[4]))
        with patch.object(lab,"fetch",return_value=[{"state":"queued"}]):
            err("EXPERIMENT_NOT_COMPLETED",lambda:rr.resolve(c,"E003",1))
        with patch.object(lab,"fetch",return_value=[{"state":"completed","result":None}]):
            err("REPORT_DATA_MISSING",lambda:rr.resolve(c,"E003",1))
    print("PASS duplicate/reverse/gap, cash flow rejection, count/month reconciliation, pending/missing experiment report")

def run(call,dest=None):
    for eid in ["E000","E001","E002","E003","E004"]:
        result={}
        for section in ("annual","monthly"):
            data=call("lab_report",experiment_id=eid,revision=1,section=section)
            assert data.get("ok"),data
            json.dumps(data,allow_nan=False)
            result[section]=data
        year=result["annual"]["annual"]["2026"]
        months=result["monthly"]["monthly"]
        if eid=="E000":
            assert abs(year["sharpe"]+2.7866554073603313)<1e-8
            assert abs(year["sortino"]+3.0135)<.0001
            assert abs(months[1]["start_wealth"]-2421.223762073517)<1e-7
            assert abs(months[2]["start_wealth"]-2039.2168098950392)<1e-7
        assert len(months)==3 and year["sessions"]==49 and year["partial_period"]
        assert [m["partial_period"] for m in months]==[True,False,True]
        curve=call("get_equity_curve",experiment_id=eid,curve="h30",limit=50)
        assert len(curve["rows"])==49 and curve["revision"]==1
        assert year["end_wealth"]==curve["rows"][-1]["total_wealth"]
        assert abs(year["return_pct"]-p.compound(months))<1e-8
        for m in months:assert abs(m["avg_cash_pct"]+m["avg_stock_pct"]+m["avg_reserve_pct"]-100)<1e-6
        if dest:
            for section,body in result.items():
                (dest/f"{eid}-{section}.json").write_text(json.dumps(body,indent=2,ensure_ascii=False,allow_nan=False),encoding="utf8")
            (dest/f"{eid}-curve.json").write_text(json.dumps(curve,indent=2),encoding="utf8")
        print("PASS",eid,"annual/monthly, revision 1/0, sessions",year["sessions"],"trades",year["closed_trades"],"return_pct",year["return_pct"])
    for eid in ("E000","E003"):
        for tool in ("lab_report","get_equity_curve"):
            r=call(tool,experiment_id=eid,revision=999999)
            assert r["error"]["code"]=="REVISION_NOT_FOUND"
    r=call("lab_report",experiment_id="E003",section="unknown")
    assert r["error"]["code"]=="UNSUPPORTED_SECTION"
    assert call("lab_report",experiment_id="E999999")["error"]["code"]=="EXPERIMENT_NOT_FOUND"
    assert call("lab_report",experiment_id="E003",section="monthly")["revision"]==1
    for name in ("summary","groups","evidence"):
        r=call("lab_report",experiment_id="E003",section=name)
        assert ("metrics" if name=="summary" else name) in r
    assert call("get_equity_curve",experiment_id="E003",limit=2)["next_offset"]==2
    assert call("get_equity_curve",experiment_id="E003",curve="strategy",offset=48)["next_offset"] is None
    listing=call("list_directory",project="stock",path="results/E003")
    assert listing["resolved_path"]=="experiments/E003/r001/output" and len(listing["verified"])==5
    assert call("lab_history")["rows"]
    assert len(call("lab_compare",experiment_ids=["E000","E003","E004"])["rows"])==3
    assert call("get_research_memory",experiment_id="E000")["rows"]
    print("PASS exact revision errors, unsupported sections, missing ID, summary/groups/evidence, both curves, artifact directory, history, compare, memory")
    plans=[dict(experiment_id=f"E{900+i}",exposure_pct=95) for i in range(12)]
    with closing(lab.db()) as c:
        remaining=max(0,12-c.execute("SELECT count(*) FROM lab_runs WHERE created>=datetime('now','-1 day')").fetchone()[0])
    res=call("lab_validate",plans=plans)
    assert res["remaining"]==remaining and res["valid"]==(remaining==12)
    if remaining<12:assert res["error"]=="BUDGET_EXCEEDED" and res["requested"]==12
    print("PASS read-only preflight requested 12, remaining",remaining)
    if dest:(dest/"preflight.json").write_text(json.dumps(res,indent=2),encoding="utf8")

if __name__=="__main__":
    before=rr.attribution.digest(rr.s6_reader.DB)
    with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,LOCALAPPDATA=tmp):
        unit()
        run(lambda t,**kw:worker.execute(None,t,kw,grant="research.files" if t=="list_directory" else "research.lab"))
        assert "Traceback" in (Path(tmp)/"KevinQuantV23/diagnostics/report.log").read_text(encoding="utf8")
        assert worker.execute(None,"get_equity_curve",dict(experiment_id="E003"))["error"]["code"]=="EXPERIMENT_NOT_FOUND"
    assert before==rr.attribution.digest(rr.s6_reader.DB)
    print("PASS diagnostics, lab scope isolation, unchanged SQLite",before)
