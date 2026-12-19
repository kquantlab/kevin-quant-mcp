"""Fast local tests, no network and no real backtest."""
import tempfile,sys
from pathlib import Path
from threading import Event

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import local_worker as w
import backtest_jobs as jobs
import s6_reader

def must_reject(fn):
    try: fn()
    except (ValueError,OSError,TypeError):return
    raise AssertionError("accepted unsafe input")

with tempfile.TemporaryDirectory() as tmp:
    base=Path(tmp)
    root=base/"stock"
    root.mkdir()
    s6_reader.DB=root/"database/research.db"
    results=root/"results"
    results.mkdir()
    for name in ("v173a.py","safe.csv",".env","password.json","x.exe"):
        (results/name).write_text("fixture",encoding="utf8")
    def read(tool,**kw):return w.execute(root,tool,kw,grant="research.files")
    assert read("list_directory",path="results")["total"]==2
    assert read("find_files",keyword="v173")["rows"][0]["path"]=="results/v173a.py"
    assert read("find_files",keyword=".",limit=1)["next_offset"]==1
    assert not read("get_file_hash",path="results/safe.csv",expected="0"*64)["matches"]
    for path in ("../private.csv","C:/hidden.csv","results/x.exe","results/password.json",
                 "results/.env","results/safe.csv:xyz","results\\safe.csv","database/research.db"):
        must_reject(lambda:read("get_file_hash",path=path))
    must_reject(lambda:w.execute(root,"run_backtest",dict(request_id="rejected")))
    must_reject(lambda:read("run_backtest",request_id="rejected"))
    must_reject(lambda:jobs.dispatch("run_backtest",command="test",request_id="rejected"))
    must_reject(lambda:jobs.dispatch("run_backtest",request_id="../rejected"))
    must_reject(lambda:jobs.dispatch("cancel_job",job_id="../unsafe"))
    must_reject(lambda:jobs.dispatch("run_backtest",request_id="rejected",experiment_id="E001"))
    (root/"reports").mkdir()
    (root/"reports/E000_files.csv").write_text("test")
    (root/"run_frozen.py").write_text("altered")
    must_reject(lambda:jobs.snapshot(root,base/"stage",Event()))
    print("PASS grant boundary, metadata filters, path and command rejection, mismatching SHA-256, changed engine rejected")
