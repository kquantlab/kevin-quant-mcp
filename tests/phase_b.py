"""Post-replay validation only. Does not call any launch or restore method."""
import sys,json,sqlite3,tempfile,shutil,hashlib
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import local_worker as w,lab,lab41,history as h,account_risk as risk,risk_variant as rv,risk_report
from periods import Fault
from types import SimpleNamespace
root=lab.s6_reader.DB.parents[1]
folder=Path(sys.argv[1]).resolve()
database=lab.s6_reader.DB
before=lab.a.digest(database)
def reject(fn,code=None):
    try:fn()
    except ValueError as exc:
        if code:assert isinstance(exc,Fault) and exc.code==code,exc
    else:raise AssertionError("expected rejection")
spec=dict(experiment_id="E999998",start="2022-01-03",end="2026-11-27",capital=10000,
          exposure_pct=95,variant=rv.VARIANT,risk_budget_pct=0,risk_basis=rv.BASIS,
          baseline_experiment_id="E008",baseline_revision=1)
with closing(lab.db()) as db:
    assert not lab.fetch(db,"E017")
    row=lab41.reference(db,spec)
    assert row["revision"]==1 and row["git_sha"]==rv.CONTROL
    ref=json.loads(row["result"])
    lab41.preflight(db,lab41.prepared([spec]),root)
    assert h.key(h.normalize(spec))!=h.key(json.loads(row["spec"]))
    assert lab41.reference(db,{**spec,"variant":None})["experiment_id"]=="E008"
    for change in (dict(risk_basis="h30"),dict(experiment_id="E008"),dict(baseline_revision=2),
                   dict(risk_budget_pct=-1),dict(risk_budget_pct=True),dict(risk_budget_pct=float("nan")),
                   dict(unknown=1),dict(variant="other"),dict(exposure_pct=45)):
        reject(lambda:lab41.prepared([{**spec,**change}]))
    positive={**spec,"risk_budget_pct":1}
    assert h.key(h.normalize(spec))!=h.key(h.normalize(positive))
    lab41.preflight(db,lab41.prepared([positive]),root)
out=folder/"output"
assert {p.name:lab.a.digest(p) for p in out.glob("*.csv")}==ref["evidence"]["output"]
report=lab.lr.summarize(root,out,spec)
report["evidence"]={}
risk_report.summarize(folder,spec,report,ref)
assert report["metrics"]==ref["metrics"]
print("PASS E008 parity, reference, schema",report["stats"]["account_risk"],flush=True)
fee=lambda q,v:min(.01*v,max(1,.005*q)) if q else 0
costs=(.1,.0025,.0025,fee,lambda q,v:0)
limit,budget=risk.risk_plan(10000,100,1,*costs)
assert risk.planned_loss(limit,100,*costs)<=budget<risk.planned_loss(limit+1,100,*costs)
assert risk.risk_plan(None,100,1,*costs)[0]==0
assert risk.risk_plan(100,1000,1,*costs)[0]==0
assert risk.risk_plan(100,1000,0,*costs)[0] is None
frame=SimpleNamespace(index=["T"],loc={("T","close"):15})
assert risk.decision_equity(100,{"X":SimpleNamespace(shares=2)},{"X":frame},"T")==130
assert risk.decision_equity(100,{"X":SimpleNamespace(shares=2)},{"X":frame},"missing") is None
print("PASS synthetic only: lot, fee, zero, disabled, signal-close marks")
with tempfile.TemporaryDirectory() as tmp:
    clone=Path(tmp)/"copy.db"
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as src,closing(sqlite3.connect(clone)) as dst:
        src.backup(dst)
    lab.s6_reader.DB=clone
    data=dict(experiment_id="E008",revision=1,conclusion="copy only",next_step="none",evidence="offline")
    def save(**changes):
        return w.execute(None,"save_research_note",{**data,**changes},note_grant=True,grant="research.lab")
    def get(**params):
        return w.execute(None,"get_research_memory",params,grant="research.lab")
    old=get(experiment_id="E000")["rows"]
    assert len(old)==2
    reject(lambda:w.execute(None,"save_research_note",data,grant="research.lab"))
    reject(lambda:w.execute(None,"save_research_note",data,note_grant=True),"LAB_ACCESS_REQUIRED")
    reject(lambda:save(revision=999),"REVISION_NOT_FOUND")
    reject(lambda:save(experiment_id="E999999"),"EXPERIMENT_NOT_FOUND")
    a=save()
    assert a["status"]=="saved" and a["git_sha"]==rv.CONTROL
    assert save()["status"]=="already_saved"
    assert get(experiment_id="E008",revision=1)["rows"][0]["fingerprint"]==a["fingerprint"]
    assert get(experiment_id="E000")["rows"]==old
    assert not w.execute(None,"get_research_memory",dict(experiment_id="E008"))["rows"]
    b=save(experiment_id="E000")
    assert b["note_id"]>a["note_id"]
    assert get(limit=1,offset=1)["rows"][0]["note_id"]==a["note_id"]
    with closing(sqlite3.connect(clone)) as c:
        assert not c.execute("pragma foreign_key_check").fetchall()
        assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
    lab.s6_reader.DB=database
assert lab.a.digest(database)==before
print("PASS isolated memory append, auth, errors, retry, search, pagination, E000, DB unchanged",before)
