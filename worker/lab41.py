"""V4.1 read-only API and preflight."""
import json,threading
from contextlib import closing
from pathlib import Path

import history as h
import long_report as lr
import lab

def prepared(plans,limit=12):
    if not isinstance(plans,list) or not 1<=len(plans)<=limit:raise ValueError("plan count")
    seen=set()
    out=[]
    for p in plans:
        v=h.normalize(p)
        eid=v["experiment_id"]
        lab.validate(eid,v["exposure_pct"])
        if eid in seen:raise ValueError("duplicate ID")
        seen.add(eid)
        out.append(v)
    return out

def reference(c,v):
    if h.frozen(v):return None
    if not lab.fetch(c):return None
    for row in c.execute("SELECT * FROM lab_runs WHERE state='completed' ORDER BY rowid DESC"):
        p=json.loads(row["spec"])
        if p["exposure_pct"]==95 and h.window(p)==h.window(v):
            data=json.loads(row["result"])
            if data["evidence"]["inputs"]==lab.jobs.PIN and data["evidence"].get("definition")==1:
                return dict(row)
    return None

def preflight(c,plans,stage,restore=False):
    quota=12
    if lab.fetch(c):
        quota-=c.execute("SELECT count(*) FROM lab_runs WHERE created>=datetime('now','-1 day')").fetchone()[0]
    if len(plans)>quota:
        from report_reader import Budget
        raise Budget(len(plans),quota)
    baselines=set()
    for v in plans:
        h.calendar(stage,v)
        if not restore and any(x["state"]=="completed" and h.key(json.loads(x["spec"]))==h.key(v)
                              for x in lab.fetch(c,v["experiment_id"])):
            raise ValueError("duplicate completed design")
        if v["exposure_pct"]==95:baselines.add(h.window(v))
        if not h.frozen(v) and h.window(v) not in baselines and not reference(c,v):
            raise ValueError("supply a 95% plan first for each new window")
    return quota

def compare(c,ids):
    if not 2<=len(ids)<=12 or len(set(ids))!=len(ids):raise ValueError("2-12 distinct IDs")
    rows=[]
    for eid in ids:
        if eid=="E000":
            root=lab.s6_reader.DB.parents[1]
            lab.jobs.snapshot(root,None,threading.Event())
            lab.a.baseline(root,root)
            data=lr.summarize(root,root/lab.a.RESULT,h.DEFAULT)
            data.update(evidence=dict(inputs=lab.jobs.PIN),delta={k:0 for k in data["metrics"]})
            data["stats"]["skips"]=None
            rows.append((dict(experiment_id=eid,revision=1),dict(exposure_pct=95),data))
            continue
        found=lab.fetch(c,eid)
        if not eid or not found or found[0]["state"]!="completed":raise ValueError("missing completed experiment")
        r=found[0]
        v=json.loads(r["spec"])
        data=json.loads(r["result"])
        if "definition" not in data["evidence"]:
            root=lab.s6_reader.DB.parents[1]
            folder=root/"experiments"/eid/f"r{r['revision']:03d}"/"output" if v["exposure_pct"] else root/lab.a.RESULT
            if folder.resolve()==folder and folder.is_dir() and data["evidence"]["output"]=={p.name:lab.a.digest(p) for p in folder.glob("*.csv")}:
                detail=lr.summarize(root,folder,h.DEFAULT)
                detail["stats"]["skips"]=None
                data.update(metrics=detail["metrics"],stats={**data["stats"],**detail["stats"]},winners=detail["winners"])
        rows.append((r,v,data))
    output=[]
    for r,v,data in rows:
        base=next((other for _,p,other in rows if h.window(p)==h.window(v) and p["exposure_pct"]==95),None)
        out=dict(experiment_id=r["experiment_id"],revision=r["revision"],window=h.window(v),
                 exposure_pct=v["exposure_pct"],metrics=data["metrics"],stats=data["stats"],
                 baseline_id=data.get("baseline_id","E000"),baseline_revision=data.get("baseline_revision",1),delta=data["delta"])
        if base and "winners" in data and data["evidence"]["inputs"]==base["evidence"]["inputs"]:
            out["retention_pct"]=lr.retention(base,data)
        output.append(out)
    return dict(rows=output,definition="V112 net trade return >=50%, paired on symbol and entry date. Deltas use stored same-window reference. Missing legacy fields are unavailable.")

def read(tool,plans=None,start=None,end=None,experiment_ids=None,offset=0):
    if tool=="lab_capabilities":
        return dict(version="4.1.1",engine="V112 H30 V5",defaults=h.DEFAULT,dates=["2020-01-02",h.DEFAULT["end"]],
                    capital=[100,100000000],exposure_pct=[10,95],attribution=0,lab_start=3,lab_matrix=12,
                    rolling_day_limit=12,timeout_seconds=3600,reference="95% first per window",pin=lab.jobs.PIN)
    with closing(lab.db()) as c:
        if tool=="lab_compare":return compare(c,experiment_ids)
        root=lab.s6_reader.DB.parents[1]
        stage=root
        lab.jobs.snapshot(root,None,threading.Event())
        lab.a.baseline(stage,root)
        if tool=="lab_data_coverage":
            if not 0<=offset<=10000:raise ValueError()
            return h.coverage(stage,h.normalize(dict(experiment_id="E999",exposure_pct=95,start=start,end=end)),offset)
        from report_reader import Budget,failure
        try:
            normalized=prepared(plans)
            budget=preflight(c,normalized,stage)
        except Budget as exc:
            err=failure(exc,{})["error"]
            return dict(valid=False,ok=False,error=err["code"],requested=exc.requested,remaining=exc.remaining,trace_id=err["trace_id"])
        except (ValueError,TypeError,KeyError) as exc:
            err=failure(exc,{})["error"]
            return dict(ok=False,valid=False,error="INVALID_REQUEST",trace_id=err["trace_id"])
        return dict(valid=True,remaining=budget,plans=normalized,parameters=h.fingerprint(normalized),inputs=lab.jobs.PIN,
                    sessions=[len(h.calendar(stage,v)) for v in normalized],pins=h.pins(stage),busy=bool(lab.jobs.ACTIVE))

