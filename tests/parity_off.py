"""Offline, no Lab registration, no DB writes, no Git or Worker start."""
import hashlib,json,sys,threading,sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import lab,risk_variant as rv
root=lab.s6_reader.DB.parents[1]
assert lab.s6_reader.DB.is_file()
with lab.closing(lab.db()) as c:
    row=lab.fetch(c,"E008",1)[0]
    assert row["git_sha"]==rv.CONTROL and row["state"]=="completed"
    spec=json.loads(row["spec"])
    evidence=json.loads(row["result"])["evidence"]
    assert evidence["inputs"]==lab.jobs.PIN
    assert not lab.fetch(c,"E017")
control=root/"experiments/E008/r001/output"
def files(p):
    return {f.name:lab.a.digest(f) for f in p.glob("*.csv")}
assert files(control)==evidence["output"] and len(files(control))==17
spec.update(experiment_id="E999998",variant=rv.VARIANT,risk_budget_pct=0,
            risk_basis=rv.BASIS,baseline_experiment_id="E008",baseline_revision=1)
event=threading.Event()
folder=Path(sys.argv[1]).resolve()
folder.mkdir(exist_ok=False)
with TemporaryDirectory(prefix="off_replay_") as tmp:
    stage=Path(tmp)
    lab.jobs.snapshot(root,stage,event)
    print("verified input", lab.jobs.PIN,flush=True)
    out=lab.engine(stage,folder,95,event,spec)
actual=files(out)
diff=sorted(n for n in actual.keys()|evidence["output"].keys() if actual.get(n)!=evidence["output"].get(n))
data=dict(control=row["git_sha"],pin=lab.jobs.PIN,original=evidence["output"],replay=actual,different=diff,
          risk_budget_pct=0,observer=(folder/"observer.sha256").read_text(),metrics=lab.a.metrics(out))
(folder/"parity.json").write_text(json.dumps(data,indent=2),encoding="utf8")
print("different",diff,"files",len(actual),data["metrics"])
assert not diff and files(control)==actual
