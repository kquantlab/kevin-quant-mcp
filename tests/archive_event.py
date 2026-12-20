"""Exercise startup reconciliation and coalesced completion events offline."""
import sys,tempfile,time,threading
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import local_archive as a
original=a.sync
source=a.snapshot
base_only=True

def snapshot(root,jobs):
    for item in source(root,jobs):
        yield item
        if base_only:return

with tempfile.TemporaryDirectory() as temp:
    folder=Path(temp).resolve()
    def project(_,jobs):
        yield from snapshot(a.s6_reader.DB.parents[1],jobs)
    a.snapshot=project
    def sync(root,jobs):
        return original(folder,jobs)
    a.sync=sync
    a.start()
    def wait_for(n):
        for _ in range(1200):
            state=a.status()
            assert state["status"]!="error",state
            if state["status"]=="ok" and state["records"]==n:
                print(state,flush=True)
                return
            time.sleep(.1)
        raise RuntimeError("archive thread timeout")
    wait_for(1)
    base_only=False
    a.notify()
    count=sum(1 for _ in source(a.s6_reader.DB.parents[1],a.backtest_jobs.HOME))
    wait_for(count)
    assert not a.git(folder/"research-archive","remote")
    assert a.status()["new_commits"]==count-1
    print("PASS local completion trigger with existing data, no backtest")
