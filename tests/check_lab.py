"""Offline acceptance with a disposable S6 copy and a local bare remote."""
import sys,sqlite3,threading,time,shutil,json,tempfile
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import lab,publish_lab,local_worker

def denied(fn):
    try:fn()
    except (ValueError,TypeError):return
    raise AssertionError("not rejected")

def wait(eid,state):
    for _ in range(300):
        r=lab.dispatch("lab_report",experiment_id=eid)
        if not lab.ACTIVE:
            assert r["state"]==state,r
            return r
        time.sleep(.1)
    raise AssertionError("timeout")

def old(c):
    return [line for line in c.iterdump() if "lab_runs" not in line]

def plan(n,p=0):
    return dict(experiment_id=f"E{n:03d}",exposure_pct=p)

live=lab.s6_reader.DB
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    lab.jobs.snapshot(live.parents[1],root,threading.Event())
    a=lab.a
    shutil.copytree(live.parents[1]/a.RESULT,root/a.RESULT)
    lab.s6_reader.DB=root/"database/research.db"
    lab.s6_reader.DB.parent.mkdir()
    with closing(sqlite3.connect(live.as_uri()+"?mode=ro",uri=True)) as src,closing(sqlite3.connect(lab.s6_reader.DB)) as dest:
        src.backup(dest)
        dest.execute("DROP TABLE IF EXISTS lab_runs") # disposable fixture only
        before=old(dest)
    denied(lambda:local_worker.execute(root,"lab_start",{},grant="research.backtest"))
    for bad in [plan(0),plan(1,95),plan(2,96),plan(2,True),plan(2,"exec"),dict(plan(3),path="../"),dict(experiment_id="../E001",exposure_pct=0)]:
        denied(lambda:lab.start([bad],"BAD_INPUT"))
    denied(lambda:lab.start([plan(i) for i in range(1,5)],"TOO_MANY"))
    lab.start([plan(1)],"TEST_E001")
    r=wait("E001","completed")
    assert r["stats"]["count"]==21 and r["stats"]["losses"]==20 and r["stats"]["longest_loss_streak"]==15
    assert r["stats"]["flat_zero_positions"] and r["stats"]["flat_sessions"]==10
    assert abs(r["metrics"]["profit"]+441.7428790718361)<1e-7
    assert r["delta"]["profit"]==0
    assert lab.start([plan(1)],"TEST_E001")["duplicate"]
    denied(lambda:lab.start([plan(2)],"TEST_E001"))
    denied(lambda:lab.start([plan(1)],"ANOTHER_TEST"))
    assert len(lab.dispatch("lab_report",experiment_id="E001",section="trades",offset=20)["trades"])==1
    lab.dispatch("lab_restore",experiment_id="E001",revision=1,request_id="RESTORE_1")
    assert wait("E001","completed")["revision"]==2
    bare=root/"remote.git"
    lab.git(root,"init","-q","--bare",str(bare))
    d=root/"export"
    d.mkdir()
    ref=publish_lab.export("E001",1,d)
    try:lab.git(d,"push",bare.as_posix(),ref)
    except lab.subprocess.CalledProcessError as exc:raise RuntimeError(exc.stderr) from None
    assert lab.git(bare,"ls-tree","--name-only","lab/E001/r1")=="summary.json"
    b=lab.start([plan(3),plan(4)],"CANCEL_TEST")
    lab.dispatch("lab_cancel",batch=b["batch"])
    wait("E004","cancelled")
    (root/a.RESULT/"candidate_v112_trades.csv").write_bytes(b"tamper")
    lab.start([plan(85),plan(86)],"MISMATCH_TEST")
    wait("E085","failed")
    wait("E086","blocked")
    with closing(lab.db()) as c:
        assert c.execute("pragma integrity_check").fetchone()[0]=="ok"
        assert old(c)==before
    print("PASS E001, isolation, restore, local Git push, limits, cancel, failure stop, original rows intact")

