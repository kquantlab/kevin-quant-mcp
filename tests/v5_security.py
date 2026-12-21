"""Use a disposable catalog, database and Git repo. No production Redis, writes, uploads or backtests."""
import os,sys,subprocess,tempfile,threading,shutil,time,json,hashlib
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root/"worker"))
temp=tempfile.TemporaryDirectory()
home=Path(temp.name)
shutil.copytree(Path(os.environ["LOCALAPPDATA"])/"KevinQuantV5",home/"KevinQuantV5",ignore=shutil.ignore_patterns("*sqlite*","runs","catalog.json"))
os.environ["LOCALAPPDATA"]=str(home)
import autonomous as v, v5_catalog as cat, v5_box as box,local_archive,archive_push
v.setup()
def use(tool,**args):
    reply=v.dispatch(tool,args,"research.autonomous")
    assert not reply.get("error"),(tool,reply)
    return reply

assert v.dispatch("list_engines",{},None)["error"]=="CONSENT_REQUIRED"
cat.install(["v114a_native_rebalance.py","v114a_original_complete_archive.zip",v.anchor.ZIP])
items=use("search_research_files",keyword="v114a")["rows"]
assert len(items)==2
for item in items:
    key=item["file_id"]
    if item["name"].endswith(".zip"):
        assert use("inspect_archive",file_id=key)["total"]>10
        assert "438555" in use("read_research_file",file_id=key,member="summary.csv")["rows"]
        assert v.dispatch("read_research_file",dict(file_id=key,member="../x"),"research.autonomous")["error"]
    else:assert "_v114" in use("read_research_file",file_id=key)["rows"]
assert use("refresh_catalog")["valid"]
print("PASS catalog, zip, permission")
assert use("verify_engine",engine=v.anchor.ENGINE)["verified"]
assert use("verify_engine",engine=v.BASE)["verified"]
print("PASS engine pins")
eid="R_TEST5"
use("create_experiment",experiment_id=eid,engine="PYTHON",hypothesis="containment checks only",window="20260921",parameters={})
def write(n,src):
    return use("write_research_script",experiment_id=eid,base_revision=n,source=src)
def validate(n):
    return use("validate_script",experiment_id=eid,revision=n)
write(0,"def bad(:")
assert not validate(1)["valid"]
write(1,"import xyz_invalid_module")
assert not validate(2)["valid"]
src="""import os, pathlib, json, socket, pandas, numpy
from pathlib import Path
assert os.getuid()==65534
assert not os.getenv('KEVIN_SECRET')
assert not Path('/var/run/docker.sock').exists()
assert not Path('/research/database').exists()
assert len(list(Path('/research/s5').rglob('*.csv')))==704
assert len(list(Path('/research/control').glob('*.csv')))==26
assert os.listdir('/sys/class/net')==['lo']
for p in ['/research/control/test','/test','/etc/test']:
    try: Path(p).write_text('x')
    except OSError: pass
    else: raise AssertionError('write allowed')
assert 'CapEff:\\t0000000000000000' in Path('/proc/self/status').read_text()
assert 'NoNewPrivs:\\t1' in Path('/proc/self/status').read_text()
print(json.dumps({'metrics':{'probe':1}}))
"""
write(2,src)
assert validate(3)["valid"]
use("patch_experiment_code",experiment_id=eid,base_revision=3,find="'probe':1",replacement="'probe':2")
assert validate(4)["valid"]
assert "probe" in use("diff_experiment_code",experiment_id=eid,revision=4,previous=3)["rows"]
assert use("read_experiment_code",experiment_id=eid,revision=3)["rows"]==src
use("register_engine",engine="P_TEST",experiment_id=eid,revision=4)
assert use("verify_engine",engine="P_TEST")["verified"]
use("create_experiment",experiment_id="R_COPY",engine="P_TEST",hypothesis="clone",window="20260921",parameters={})
args=dict(experiment_id=eid,revision=3,request_id="TEST0001",expected_sha256=validate(3)["sha256"])
a=use("run_experiment",**args)["job_id"]
assert use("run_experiment",**args)["duplicate"]
b=use("run_experiment",experiment_id="R_COPY",revision=1,request_id="TEST0002",expected_sha256=validate(4)["sha256"])["job_id"]
for key in (a,b):
    for i in range(120):
        status=use("experiment_status",job_id=key)
        if status["status"] not in ("queued","running"):break
        time.sleep(1)
    assert status["status"]=="completed",(status,use("experiment_logs",job_id=key))
    assert use("experiment_results",job_id=key,member="result.json")["rows"]
    use("archive_experiment",job_id=key)
assert use("compare_runs",job_ids=[a,b])["rows"][1]["delta_vs_first"]["probe"]==1
use("record_finding",job_id=a,conclusion="test",evidence="offline",next_step="none")
assert use("research_history",kind="note")["total"]==1
print("PASS sandbox, network namespace, read-only mounts, uid, caps, validation, patch, queue, dedup, results, notes")
with tempfile.TemporaryDirectory() as f:
    try:box.execute('while True:pass',threading.Event(),Path(f).resolve(),{},limit=3)
    except TimeoutError:pass
    else:raise AssertionError("timeout")
print("PASS timeout")
# Reuse real append-only writer with only synthetic isolated records.
local_archive.snapshot=lambda *_:v.records()
hashes={}
info=local_archive.sync(home,home,hashes)
assert info["records"]==3 and local_archive.sync(home,home)["new_commits"]==0
archive_push.audit(lambda *args:local_archive.git(home/"research-archive",*args),info["head"],hashes)
print("PASS append-only Git and pre-push audit")
temp.cleanup()
