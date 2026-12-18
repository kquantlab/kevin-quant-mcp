"""Test on a disposable copy of S6. The original DB is opened in read-only mode."""
import hashlib
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import s6_reader as s6
import research_memory as memory

def expect_error(fn):
    try:
        fn()
    except (ValueError,TypeError,sqlite3.IntegrityError):
        return
    raise AssertionError("should reject")

def test(tmp):
    src=s6.DB
    s6.DB=Path(tmp)/"copy.db"
    with closing(sqlite3.connect(src.as_uri()+"?mode=ro",uri=True)) as source, closing(sqlite3.connect(s6.DB)) as db:
        source.backup(db)
        original=db.execute("SELECT * FROM backtest_results").fetchall()
        note=dict(experiment_id="E000",revision=1,conclusion="测试专用",failure_reason="尚待验证",
                  cause_status="hypothesis",evidence="fresh_start_summary.csv",next_step="测试标识V241")
        def send(**changes):
            return memory.dispatch(memory.SAVE,{**note,**changes},True)
        expect_error(lambda:memory.dispatch(memory.SAVE,note))
        expect_error(lambda:send(revision=0))
        expect_error(lambda:send(revision=9999999))
        expect_error(lambda:send(evidence=""))
        expect_error(lambda:send(cause_status="unknown"))
        expect_error(lambda:send(conclusion="x"*1201))
        expect_error(lambda:send(sql="DELETE FROM experiments"))
        expect_error(lambda:send(experiment_id="../bad"))
        assert send()["status"]=="saved"
        assert send()["status"]=="already_saved"
        found=memory.dispatch(memory.READ,{"keyword":"测试标识V241"})["rows"]
        assert len(found)==1 and all(found[0][k]==v for k,v in note.items())
        for t,k,v in [("get_research_findings","finding",note["conclusion"]),
                      ("get_research_decisions","decision",note["next_step"])]:
            data=s6.read(t,dict(experiment_id="E000",revision=1))
            assert any(v in row[k] for row in data["rows"])
        before=db.execute("SELECT count(*) FROM research_findings").fetchone()
        db.execute("CREATE TRIGGER test_abort BEFORE INSERT ON research_decisions BEGIN SELECT RAISE(ABORT,'test'); END")
        expect_error(lambda:send(next_step="rollback"))
        assert before==db.execute("SELECT count(*) FROM research_findings").fetchone()
        assert db.execute("SELECT * FROM backtest_results").fetchall()==original
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()

real=s6.DB
before=hashlib.sha256(real.read_bytes()).digest()
try:
    with tempfile.TemporaryDirectory() as tmp:
        test(tmp)
finally:
    s6.DB=real
assert hashlib.sha256(real.read_bytes()).digest()==before
print("PASS S6 copy, bounds, revision, legacy projections, rollback, deduplication, original DB unchanged")
