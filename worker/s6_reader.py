"""V4.0. Only fixed local S6 projections. No raw SQL, filesystem paths or writes from MCP."""
import json, re, sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

# This local setting is not an MCP argument. Never fall back to the archived S6.
import os

def stock_root():
    configured=os.environ.get("KEVIN_STOCK_ROOT")
    root=Path(configured) if configured else Path(__file__).resolve().parents[2]/"kevin-quant-stock"
    if not root.is_absolute():
        raise ValueError("KEVIN_STOCK_ROOT must be an absolute directory")
    return root

DB=stock_root()/"database/research.db"
TOOLS=frozenset("""system_status search_experiments get_experiment compare_experiments
search_parameters get_research_history find_similar_experiments get_research_findings
get_research_decisions get_trades get_equity_curve""".split())
METRICS="""experiment_id,revision,run_id,actual_start,actual_end,initial_capital,
final_wealth,profit,total_return_pct,cagr_pct,max_drawdown_pct,sharpe,sortino,
calmar,whole_shares,max_stock_exposure_pct,h30_harvest_rate_pct"""
def require(condition):
    if not condition: raise ValueError("Invalid S6 query")

def eid(x):
    require(isinstance(x,str) and re.fullmatch(r"E[0-9]{3,10}",x))
    return x

def number(n,lo=0,hi=1000000):
    require(type(n) is int and lo<=n<=hi)
    return n

def term(x):
    require(isinstance(x,str) and len(x)<=100 and '\x00' not in x)
    return x.strip()

def read(tool,args,include_lab=False):
    require(tool in TOOLS and type(args) is dict)
    if not DB.is_file() or DB.is_symlink():
        return {"error":"S6_DATABASE_UNAVAILABLE"}
    try:
        with closing(sqlite3.connect(DB.as_uri()+"?mode=ro",uri=True,timeout=2)) as db:
            db.row_factory=sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            if tool=="get_equity_curve":
                import report_reader as rr
                result=rr.guard(lambda:rr.curve(db,args,include_lab),args)
            elif include_lab and tool in ("system_status","search_experiments","get_experiment") and db.execute("SELECT 1 FROM sqlite_master WHERE name='lab_runs'").fetchone():
                result=combined(db,tool,args)
            else:
                result=query(db,tool,**args)
            require(len(json.dumps(result,ensure_ascii=False).encode())<140000)
            return {"source":"S6 SQLite","tool":tool,**result}
    except sqlite3.Error:
        return {"error":"S6_DATABASE_UNAVAILABLE_OR_INCOMPATIBLE"}

def query(db,tool,*,experiment_id=None,revision=0,keyword="",offset=0,limit=20,
          symbol="",start="",end="",experiment_ids=None,curve="h30"):
    number(offset);number(limit,1,50);number(revision)
    keyword=term(keyword)
    def many(sql,p=()):
        return [dict(row) for row in db.execute(sql,p)]
    def page(sql,p=()):
        rows=many(sql+" LIMIT ? OFFSET ?",(*p,limit+1,offset))
        return {"rows":rows[:limit],"next_offset":offset+limit if len(rows)>limit else None}
    def lookup(code,rev):
        row=db.execute("SELECT "+METRICS+" FROM backtest_results WHERE experiment_id=? AND (?=0 OR revision=?) ORDER BY revision DESC LIMIT 1",(eid(code),rev,rev)).fetchone()
        return dict(row) if row else None
    def details(rid):
        return {x["name"]:x["value"] for x in many("SELECT name,value FROM parameters WHERE run_id=? ORDER BY name LIMIT 100",(rid,))}
    if tool=="system_status":
        return {"project":"kevin-quant-stock","worker_version":"4.3.1","read_only":bool(db.execute('PRAGMA query_only').fetchone()[0]),
            **many("SELECT count(distinct experiment_id) experiments,count(*) revisions,max(indexed_utc) last_indexed_utc FROM experiments")[0]}
    if tool=="get_research_history":
        return page("SELECT e.experiment_id,e.revision,e.indexed_utc,e.fingerprint FROM experiments e ORDER BY e.run_id DESC")
    if tool=="search_experiments":
        return page("""SELECT e.experiment_id,e.revision,e.indexed_utc,b.actual_start,b.actual_end,b.final_wealth,b.total_return_pct
        FROM experiments e JOIN backtest_results b USING(run_id)
        WHERE instr(lower(e.experiment_id),lower(?)) OR EXISTS
        (SELECT 1 FROM artifacts a WHERE a.run_id=e.run_id AND instr(lower(a.file),lower(?))) OR EXISTS
        (SELECT 1 FROM research_findings f WHERE f.run_id=e.run_id AND instr(lower(f.finding),lower(?))) OR EXISTS
        (SELECT 1 FROM parameters p WHERE p.run_id=e.run_id AND instr(lower(p.name||'='||p.value),lower(?)))
        ORDER BY e.run_id DESC""",(keyword,)*4)
    if tool=="search_parameters":
        if experiment_id: eid(experiment_id)
        return page("""SELECT e.experiment_id,e.revision,p.name,p.value FROM parameters p JOIN experiments e USING(run_id)
        WHERE instr(lower(p.name),lower(?)) AND (?='' OR e.experiment_id=?) ORDER BY e.run_id DESC,p.name""",
        (keyword,experiment_id or "",experiment_id or ""))
    if tool=="compare_experiments":
        require(type(experiment_ids) is list and 2<=len(experiment_ids)<=5)
        rows=[lookup(code,0) for code in experiment_ids]
        require(len(set(experiment_ids))==len(rows))
        if not all(rows): return {"error":"EXPERIMENT_NOT_FOUND","missing":[k for k,v in zip(experiment_ids,rows) if not v]}
        keys=("actual_start","actual_end","initial_capital","whole_shares","max_stock_exposure_pct","h30_harvest_rate_pct")
        return {"rows":rows,"different_settings":[k for k in keys if len({row[k] for row in rows})>1],
          "caution":"Descriptive only. Universe, fees, slippage and data provenance are not certified comparable. Do not rank."}
    row=lookup(experiment_id,revision)
    if not row:return {"error":"EXPERIMENT_NOT_FOUND"}
    rid=row["run_id"]
    meta={"experiment_id":row["experiment_id"],"revision":row["revision"]}
    if tool=="get_experiment":
        return {"summary":row,"parameters":details(rid),
           "summary_csv":many("""SELECT requested_start,actual_start,actual_end,initial_capital,
               final_wealth,profit,total_return_pct,cagr_pct,max_drawdown_pct,sharpe,sortino,calmar,
               whole_shares,max_stock_exposure_pct,h30_harvest_rate_pct FROM raw_fresh_start_summary WHERE run_id=? LIMIT 1""",(rid,))[0],
           "artifacts":many("SELECT file,row_count,sha256 FROM artifacts WHERE run_id=? ORDER BY file LIMIT 50",(rid,)),
           "units":"Summary _pct values are percent. Historical simulation only."}
    if tool=="find_similar_experiments":
        return {**meta,"basis":"Count of identical stored parameter pairs only; not strategy similarity.",
            **page("""SELECT e.experiment_id,e.revision,count(*) matching_pairs FROM parameters a
            JOIN parameters b ON a.name=b.name AND a.value=b.value JOIN experiments e ON e.run_id=b.run_id
            WHERE a.run_id=? AND e.experiment_id<>? GROUP BY b.run_id ORDER BY matching_pairs DESC,b.run_id DESC""",(rid,experiment_id))}
    if tool in ("get_research_findings","get_research_decisions"):
        sql=("SELECT id,finding,evidence FROM research_findings" if tool=="get_research_findings"
             else "SELECT id,decision,revisit_when FROM research_decisions")
        data=page(sql+" WHERE run_id=? ORDER BY id DESC",(rid,))
        while len(data["rows"])>1 and len(json.dumps(data,ensure_ascii=False).encode())>100000:
            data["rows"].pop()
            data["next_offset"]=offset+len(data["rows"])
        return {**meta,**data}
    for d in (start,end):
        if d: require(date.fromisoformat(d).isoformat()==d)
    require(not start or not end or start<=end)
    bounds=(rid,start or "0001-01-01",end or "9999-12-31")
    if tool=="get_trades":
        require(re.fullmatch(r"[A-Za-z0-9.-]{0,16}",symbol))
        return {**meta,"date_filter":"exit_date","pnl_pct_unit":"fraction",
            **page("""SELECT line_no,symbol,entry_date,exit_date,shares,entry_price,exit_price,pnl,pnl_pct,total_explicit_cost,reason,exit_execution_source
            FROM trades WHERE run_id=? AND exit_date BETWEEN ? AND ? AND (?='' OR symbol=?) ORDER BY exit_date,line_no""",(*bounds,symbol,symbol.upper()))}
    require(tool=="get_equity_curve" and curve in ("h30","strategy"))
    source=("date,strategy_balance,reserve_balance,total_wealth,total_drawdown FROM h30_wealth" if curve=="h30"
            else "date,strategy_equity,cash,invested_value,positions,drawdown,risk_state FROM equity_curve")
    return {**meta,"curve":curve,"drawdown_unit":"fraction",
        **page("SELECT "+source+" WHERE run_id=? AND date BETWEEN ? AND ? ORDER BY date,line_no",bounds)}


def combined(db,tool,args):
    if tool=="system_status":
        result=query(db,tool,**args)
        counts=db.execute("SELECT count(distinct experiment_id),count(*) FROM lab_runs WHERE state='completed'").fetchone()
        return dict(result,lab_experiments=counts[0],lab_revisions=counts[1],indexed_total=result["experiments"]+counts[0])
    if tool=="get_experiment":
        result=query(db,tool,**args)
        if result.get("error")!="EXPERIMENT_NOT_FOUND":return result
        rev=args.get("revision",0)
        r=db.execute("SELECT * FROM lab_runs WHERE state='completed' AND experiment_id=? AND (?=0 OR revision=?) ORDER BY revision DESC LIMIT 1",(args["experiment_id"],rev,rev)).fetchone()
        if not r:return result
        report=json.loads(r["result"])
        return dict(index="lab",summary=dict(experiment_id=r["experiment_id"],revision=r["revision"],**report["metrics"]),parameters=json.loads(r["spec"]),memory=report["memory"])
    offset=args.get("offset",0)
    limit=args.get("limit",20)
    key=term(args.get("keyword",""))
    number(offset)
    number(limit,1,50)
    native=query(db,tool,keyword=key,limit=50)
    rows=native["rows"]
    while native["next_offset"] is not None:
        native=query(db,tool,keyword=key,limit=50,offset=native["next_offset"])
        rows.extend(native["rows"])
    for r in db.execute("SELECT experiment_id,revision,created,spec,json_extract(result,'$.metrics') AS metrics FROM lab_runs WHERE state='completed' AND instr(lower(experiment_id||' '||spec),lower(?)) ORDER BY rowid DESC",(key,)):
        spec=json.loads(r["spec"])
        metrics=json.loads(r["metrics"])
        rows.append(dict(index="lab",experiment_id=r["experiment_id"],revision=r["revision"],indexed_utc=r["created"],
                         actual_start=spec.get("start","2026-09-21"),actual_end=spec.get("end","2026-11-27"),
                         final_wealth=metrics["final_wealth"],total_return_pct=metrics["total_return_pct"]))
    return dict(rows=rows[offset:offset+limit],next_offset=offset+limit if len(rows)>offset+limit else None)
