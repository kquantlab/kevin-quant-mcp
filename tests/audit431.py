"""Offline read-only audit of archived runs. Capture verified inputs once for this process only."""
import sys, json, threading, csv, math, os, tempfile
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import stop_audit as a,local_worker as w,lab
root=a.s6_reader.DB.parents[1]
before=a.sha(a.s6_reader.DB.read_bytes())
cache={p.relative_to(root).as_posix():None for p in (root/a.CACHE).glob("*.csv")}
cache[a.ENGINE]=None
a.jobs.snapshot(root,None,threading.Event(),capture=cache)
total=0
with closing(lab.db()) as c:
    for i in range(19):
        eid=f"E{i:03}"
        _,folder,hashes,_,_,data=a.rr.resolve(c,eid,1)
        if data:assert data["evidence"]["inputs"]==a.jobs.PIN
        def rows(name):return list(a.records(a.rr.bytes_for(folder/name,hashes[name])))
        entries={(r["symbol"],r["trade_date"]):r for r in rows(a.ENT) if r["entry_execution_source"]}
        trades=rows(a.rr.TR)
        for t in trades:
            symbol=t["symbol"]
            e=entries[symbol,t["entry_date"]]
            path=a.daily(cache[a.CACHE+symbol+".csv"],e,t)
            last=path[-2]
            assert math.isclose(last["atr"],float(t["exit_atr"]),abs_tol=1e-6),(eid,symbol,last["atr"],t["exit_atr"])
            assert math.isclose(last["dynamic_stop"] or -math.inf,float(t["exit_effective_stop"]),abs_tol=1e-6)
            assert last["hard_trigger"]==(t["reason"]=="stop_loss")
            assert not any(x["hard_trigger"] or x["dynamic_trigger"] for x in path[1:-2])
        total+=len(trades)
        print(eid,len(trades),flush=True)
assert before==a.sha(a.s6_reader.DB.read_bytes())
print("PASS",total,before)
