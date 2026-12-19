"""Optional single E000-equivalent offline replay in a temporary lab."""
from pathlib import Path
from contextlib import closing
import shutil,sqlite3,sys,tempfile,threading,time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import lab
live=lab.s6_reader.DB
before=lab.a.digest(live)
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    lab.jobs.snapshot(live.parents[1],root,threading.Event())
    shutil.copytree(live.parents[1]/lab.a.RESULT,root/lab.a.RESULT)
    lab.s6_reader.DB=root/"database/research.db"
    lab.s6_reader.DB.parent.mkdir()
    sqlite3.connect(lab.s6_reader.DB).close()
    print("Isolated E984: one frozen control with real resource guard",flush=True)
    job=lab.start([dict(experiment_id="E984",exposure_pct=95)],"QA_GUARDED_REPLAY")
    assert job["queue_position"]==1
    while lab.queue_status()["batches"]:time.sleep(1)
    with closing(lab.db()) as c:
        r=lab.fetch(c,"E984")[0]
        assert r["state"]=="completed",r["error"]
    ev=lab.dispatch("lab_report",experiment_id="E984",section="evidence")
    assert ev["evidence"]["matched"]==17
    lab.s6_reader.DB=live
assert lab.a.digest(live)==before
print("PASS 17/17 frozen CSV hashes, live DB unchanged")
