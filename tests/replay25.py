"""Opt-in real frozen replay via the same worker dispatcher as MCP."""
import sys,time,uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import backtest_jobs as j
request=uuid.uuid4().hex
data=j.dispatch("run_backtest",request_id=request)
key=data["job_id"]
print(data,flush=True)
assert j.dispatch("run_backtest",request_id=request)["job_id"]==key
assert j.dispatch("run_backtest",request_id=uuid.uuid4().hex)["error"]=="BUSY"
while True:
    d=j.dispatch("get_job_status",job_id=key)
    if d["status"] not in ("preparing","running"):break
    time.sleep(3)
print(d)
assert d["status"]=="completed" and d["matched"]==17
assert j.dispatch("get_job_output",job_id=key)["tail"]
print("PASS real replay, duplicate, busy guard, status, output")
