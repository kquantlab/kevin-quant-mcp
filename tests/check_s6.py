"""Local E000 acceptance, using the actual SQLite database without writing to it."""
import csv,hashlib,math,sqlite3,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import s6_reader as api

real=api.DB
def checksum():return hashlib.sha256(real.read_bytes()).digest()
before=checksum()
folder=next((real.parents[1]/'results/E000').glob('*/fresh_start_summary.csv')).parent
def csvrows(name):
    with (folder/(name+'.csv')).open(encoding='utf-8-sig',newline='') as stream:
        return list(csv.DictReader(stream))
def call(tool,**kw):
    return api.read(tool,dict(experiment_id="E000",**kw))
def pages(tool,**kw):
    rows=[]
    offset=0
    while True:
        data=call(tool,limit=7,offset=offset,**kw)
        rows.extend(data["rows"])
        offset=data["next_offset"]
        if offset is None:return rows
        assert offset==len(rows)
def match(rows,source):
    expected=csvrows(source)
    assert len(rows)==len(expected)
    for actual,raw in zip(rows,expected):
        for k,v in actual.items():
            if k in ("line_no","revision","run_id","experiment_id"):continue
            assert (math.isclose(float(raw[k]),v,rel_tol=1e-14,abs_tol=1e-14) if isinstance(v,float) or (k=="positions" and type(v)==int) else raw[k]==v),k

assert call("get_experiment")["summary_csv"]==csvrows("fresh_start_summary")[0]
match([call("get_experiment")["summary"]],"fresh_start_summary")
trades=pages("get_trades")
match(sorted(trades,key=lambda r:r['line_no']),"candidate_v112_trades")
match(pages("get_equity_curve"),"candidate_h30_wealth")
match(pages("get_equity_curve",curve="strategy"),"candidate_v112_equity")
assert pages("get_trades",symbol="txg")==[x for x in trades if x["symbol"]=="TXG"]
assert len(pages("get_equity_curve",start="2026-11-27",end="2026-11-27"))==1
assert call("get_experiment",revision=99999)["error"]=="EXPERIMENT_NOT_FOUND"
assert not api.read('search_experiments',dict(keyword="' OR 1=1 --"))["rows"]
for args in [dict(limit=51),dict(offset=-1),dict(symbol="X'"),dict(start="2026-02-30"),dict(sql="DROP TABLE trades"),dict(path="other.db")]:
    try:call("get_trades",**args)
    except (ValueError,TypeError):continue
    raise AssertionError(args)
with tempfile.TemporaryDirectory() as tmp:
    api.DB=Path(tmp)/'fixture.db'
    assert 'error' in api.read('system_status',{}) and not api.DB.exists()
    src=sqlite3.connect(real.as_uri()+"?mode=ro",uri=True)
    fixture=sqlite3.connect(api.DB)
    src.backup(fixture)
    src.close()
    fixture.execute("INSERT INTO experiments VALUES(990000,'E9999999',1,'fixture','fixture','test')")
    fixture.execute("INSERT INTO raw_fresh_start_summary SELECT 990000,line_no,requested_start,actual_start,actual_end,'999',final_wealth,profit,total_return_pct,cagr_pct,max_drawdown_pct,sharpe,sortino,calmar,whole_shares,max_stock_exposure_pct,h30_harvest_rate_pct FROM raw_fresh_start_summary WHERE run_id=1")
    fixture.commit()
    fixture.close()
    assert api.read("compare_experiments",dict(experiment_ids=["E000","E9999999"]))["different_settings"]==["initial_capital"]
api.DB=real
assert checksum()==before
print("PASS E000 summary, trades, both daily series, paging, filters, rejected queries, missing DB, synthetic comparison, unchanged DB",before.hex())
