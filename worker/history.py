"""Offline calendar and immutable plan validation."""
from datetime import date
import csv,hashlib,json,math,threading
from tempfile import TemporaryDirectory
from pathlib import Path
import attribution as a
import backtest_jobs as jobs
import risk_variant as rv

DEFAULT=dict(start="2026-09-21",end="2026-11-27",capital=2300)
CACHE="data/momentum_rs_top5_v12_broad_discovery_results/cache"
FIELDS=set(DEFAULT)
def normalize(plan):
    if type(plan)!=dict or set(plan)-FIELDS-rv.FIELDS!={"experiment_id","exposure_pct"}:
        raise ValueError("unknown plan fields")
    v={**DEFAULT,**plan}
    for k in ("start","end"):
        if type(v[k])!=str or date.fromisoformat(v[k]).isoformat()!=v[k]:
            raise ValueError("ISO date required")
    if not "2020-01-02"<=v["start"]<v["end"]<=DEFAULT["end"]:
        raise ValueError("outside snapshot")
    if type(v["capital"])!=int or not 100<=v["capital"]<=100000000:
        raise ValueError("integer capital 100..100000000")
    if v["exposure_pct"]==0 and not frozen(v):
        raise ValueError("attribution is frozen")
    if rv.FIELDS.intersection(plan):
        pct=plan.get("risk_budget_pct")
        required=dict(variant=rv.VARIANT,risk_basis=rv.BASIS,
                      baseline_experiment_id="E008",baseline_revision=1)
        if (any(plan.get(k)!=val for k,val in required.items()) or
            type(plan["baseline_revision"])!=int or type(pct) not in (int,float)
            or not 0<=pct<=100 or window(v)!=("2022-01-03","2026-11-27",10000)
            or v["exposure_pct"]!=95 or int(v["experiment_id"][1:])<=16):
            raise ValueError("invalid account risk design")
        v["risk_budget_pct"]=float(pct)
    return v

def frozen(v):
    return all(v.get(k,x)==x for k,x in DEFAULT.items())

def window(v):
    return tuple(v.get(k,x) for k,x in DEFAULT.items())

def key(v):
    return (*window(v),v["exposure_pct"],*(v.get(k) for k in sorted(rv.FIELDS)))

def calendar(root,v):
    dates=[r["Date"] for r in a.read(root/CACHE/"QQQ.csv") if v["start"]<=r["Date"]<=v["end"]]
    if len(dates)<2 or dates!=sorted(set(dates)) or dates[0]!=v["start"] or dates[-1]!=v["end"]:
        raise ValueError("both dates must be cached sessions")
    return dates

def fingerprint(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def coverage(root,v,offset=0):
    days=set(calendar(root,v))
    gaps=[]
    files=sorted((root/CACHE).glob("*.csv"))
    for p in files:
        with p.open("rb") as f:
            next(f,None)
            seen={line[:10].decode("ascii") for line in f if len(line)>=10}
        missing=days-seen
        if missing:gaps.append(dict(symbol=p.stem,missing=len(missing),first_missing=min(missing)))
    return dict(sessions=len(days),symbols=len(files),partial=len(gaps),examples=gaps[offset:offset+30],
                next_offset=offset+30 if offset+30<len(gaps) else None,
                note="QQQ session gaps include IPOs and inactive periods. Not a point-in-time universe audit.")

def pins(stage):
    return {name:fingerprint({str(p.relative_to(stage).as_posix()):a.digest(p) for p in paths})
            for name,paths in (("engine",[stage/"run_frozen.py",*(stage/"baseline").rglob("*.py")]),
                               ("prices",(stage/"data").rglob("*.csv")),("universe",(stage/"baseline").rglob("*.csv")))}

