"""Disposable SQLite and simulated short jobs. No real engine or trading actions."""
from pathlib import Path
from contextlib import closing
from unittest.mock import patch
import sys,time,tempfile,sqlite3,threading,subprocess,os,shutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import lab,resources as res,local_worker

def wait_idle():
    until=time.monotonic()+20
    while lab.queue_status()["batches"]:
        assert time.monotonic()<until
        time.sleep(.025)
    assert not lab.jobs.ACTIVE

def submit(n,count=1):
    return lab.dispatch("lab_matrix",plans=[{"experiment_id":f"E{i}","exposure_pct":95} for i in range(n,n+count)],
                        request_id=f"TEST_ONLY_{n}")

def state(i):
    with closing(lab.db()) as c:return lab.fetch(c,f"E{i}")[0]["state"]

def mock_run(row,cancel):
    assert not running
    running.add(1)
    try:
        seq.append(row["experiment_id"])
        progress.set()
        while not release.wait(.02):
            if cancel.is_set():raise InterruptedError()
        if row["experiment_id"]=="E860":raise RuntimeError("injected")
        return '{"delta":{"profit":0,"max_drawdown_pct":0}}',"test"
    finally:running.clear()

def held(n):
    progress.clear()
    release.clear()
    batch=submit(n)
    assert progress.wait(5),batch
    return batch

live=lab.s6_reader.DB
before=lab.a.digest(live)
seq=[]
running=set()
release=threading.Event()
progress=threading.Event()
good=dict(cpu_pct=8,ram_available_mib=4096,disk_min_free_mib=10000)
with tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,KEVIN_STOP=str(Path(tmp)/"stop")):
    root=Path(tmp)
    cal=Path(lab.h.CACHE)/"QQQ.csv"
    (root/cal).parent.mkdir(parents=True)
    shutil.copyfile(live.parents[1]/cal,root/cal)
    lab.s6_reader.DB=root/"database/research.db"
    lab.s6_reader.DB.parent.mkdir()
    sqlite3.connect(lab.s6_reader.DB).close()
    with patch.object(lab,"produce",mock_run),patch.object(res,"measure",return_value=good):
        first=held(800)
        assert submit(800)["duplicate"]
        assert lab.start([dict(experiment_id="E800",exposure_pct=95)],"ANOTHER_REQUEST")["error"]=="EXPERIMENT_PENDING"
        submit(801,12)
        submit(813,12)
        assert lab.queue_status()["waiting_batches"]==2
        assert submit(825)["error"]=="QUEUE_FULL"
        assert lab.jobs.dispatch("run_backtest",request_id="BUSY_MOCK_ONLY")["error"]=="BUSY"
        release.set()
        wait_idle()
        assert seq==[f"E{i}" for i in range(800,825)] and state(824)=="completed",seq
        assert lab.budget()["rolling_day_limit"] is None
        print("PASS 25 simulated FIFO completions, no daily quota, capacity, idempotency, legacy exclusion")
        try:submit(830,13)
        except ValueError:pass
        else:raise AssertionError("over batch limit")
        b=held(840)
        other=submit(841)
        assert lab.cancel(other["batch"])["status"]=="cancelled"
        assert lab.cancel(b["batch"])["status"]=="cancelling"
        wait_idle()
        assert state(840)==state(841)=="cancelled"
        held(860)
        submit(861,2)
        release.set()
        wait_idle()
        assert state(860)=="failed" and state(861)==state(862)=="blocked"
        assert "E861" not in seq
        print("PASS cancellation of queued and active jobs, stop on failure including later batches")
        with patch.object(res,"WAIT",0),patch.object(res,"measure",return_value=dict(good,cpu_pct=99)):
            submit(870,2)
            wait_idle()
            assert state(870)=="failed" and state(871)=="blocked"
            assert "E870" not in seq
        assert res.reason(dict(good,ram_available_mib=1200))=="RAM_LOW"
        assert res.reason(dict(good,disk_min_free_mib=4000))=="DISK_LOW"
        with patch.object(res,"measure",side_effect=[dict(good,cpu_pct=99),good]):
            reasons=[]
            res.admit(threading.Event(),reasons.append)
            assert reasons==["CPU_BUSY"]
        print("PASS CPU wait and recovery, RAM and disk gate, wait timeout")
    with patch.object(res,"measure",return_value=good):
        for fault,timeout,exception in [(dict(ram_available_mib=200),10,res.GuardError),
                (dict(disk_min_free_mib=100),10,res.GuardError),({},.01,TimeoutError)]:
            with patch.object(res,"measure",return_value=dict(good,**fault)):
                with subprocess.Popen([sys.executable,"-I","-c","import time; time.sleep(10)"],creationflags=res.FLAGS) as proc:
                    try:res.supervise(proc,threading.Event(),timeout)
                    except exception:assert proc.poll() is not None
                    else:raise AssertionError("child still running")
    print("PASS live harmless child process termination on simulated RAM/disk shortage and timeout")
    lab.s6_reader.DB=live
assert lab.a.digest(live)==before
print("PASS production SQLite unchanged")
