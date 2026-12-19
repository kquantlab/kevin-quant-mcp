"""V4.1 preflight only. No submissions. Use a disposable SQLite copy for preflight tests."""
import sys,shutil,threading,tempfile,sqlite3
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import lab,local_worker as w

def reject(fn):
    try:
        result=fn()
        if isinstance(result,dict) and result.get("valid") is False:return
    except (ValueError,TypeError):return
    raise AssertionError("expected rejection")

def check():
    live=lab.s6_reader.DB
    before=lab.a.digest(live)
    plans=[dict(experiment_id=f"E{900+i}",start=start,end="2025-12-31",capital=12500,exposure_pct=pct)
           for i,(start,pct) in enumerate((start,pct) for start in ("2020-02-03","2021-01-04","2022-02-01","2023-02-01") for pct in (95,60,45))]
    for patch in (dict(capital=True),dict(start="2021-01-03"),dict(end="2027-01-02"),dict(foo=1),dict(exposure_pct=96),dict(start="2025-12-31")):
        reject(lambda:lab.dispatch("lab_validate",plans=[{**plans[0],**patch}]))
    reject(lambda:w.execute(None,"lab_matrix",dict(plans=plans,request_id="REJECT_ME"),grant="research.backtest"))
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        lab.jobs.snapshot(live.parents[1],root,threading.Event())
        shutil.copytree(live.parents[1]/lab.a.RESULT,root/lab.a.RESULT)
        lab.s6_reader.DB=root/"database/research.db"
        lab.s6_reader.DB.parent.mkdir()
        with closing(sqlite3.connect(lab.s6_reader.DB)) as dest:
            dest.execute("CREATE TABLE test_fixture(v)")
        out=lab.dispatch("lab_validate",plans=plans)
        assert out["valid"] and len(out["sessions"])==12 and out["remaining"] is None and not out["daily_limit_enabled"]
        reject(lambda:lab.dispatch("lab_validate",plans=plans[1:]))
        assert not lab.dispatch("lab_history")["rows"]
        assert not (root/"experiments").exists()
    lab.s6_reader.DB=live
    assert lab.a.digest(live)==before
    print("PASS 12-plan dry run, missing control, invalid fields, grants, unchanged DB")
if __name__=="__main__":check()
