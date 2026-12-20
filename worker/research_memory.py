"""Revision-bound S6 research notes. Only append after explicit authorization."""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import s6_reader as s6

SAVE = "save_research_note"
READ = "get_research_memory"
SCHEMA = """CREATE TABLE IF NOT EXISTS research_memory(
 id INTEGER PRIMARY KEY, run_id INTEGER NOT NULL REFERENCES experiments(run_id),
 created_utc TEXT NOT NULL, conclusion TEXT NOT NULL, failure_reason TEXT NOT NULL,
 next_step TEXT NOT NULL, evidence TEXT NOT NULL, cause_status TEXT NOT NULL,
 fingerprint TEXT NOT NULL UNIQUE, finding_id INTEGER NOT NULL REFERENCES research_findings(id),
 decision_id INTEGER NOT NULL REFERENCES research_decisions(id))"""


def clean(value, limit, optional=False):
    s6.require(isinstance(value, str) and len(value)<=limit and "\0" not in value)
    value=value.strip()
    s6.require(optional or value)
    return value


def save(db, experiment_id, revision, conclusion, next_step, evidence,
         failure_reason="", cause_status="unknown"):
    s6.eid(experiment_id)
    s6.number(revision,1)
    conclusion=clean(conclusion,1200)
    failure_reason=clean(failure_reason,800,True)
    next_step=clean(next_step,800)
    evidence=clean(evidence,500)
    s6.require(cause_status in ("unknown","hypothesis","verified","not_applicable"))
    s6.require(bool(failure_reason)==(cause_status in ("hypothesis","verified")))
    db.execute("BEGIN IMMEDIATE")
    run=db.execute("SELECT run_id FROM experiments WHERE experiment_id=? AND revision=?",
                   (experiment_id,revision)).fetchone()
    s6.require(run is not None)
    rid=run[0]
    content=(rid,conclusion,failure_reason,next_step,evidence,cause_status)
    digest=hashlib.sha256(json.dumps(content).encode()).hexdigest()
    db.execute(SCHEMA)
    previous=db.execute("SELECT id,created_utc FROM research_memory WHERE fingerprint=?",(digest,)).fetchone()
    if previous:
        note_id,created=previous
    else:
        created=datetime.now(timezone.utc).isoformat()
        finding=conclusion+(f"\n[{cause_status}] {failure_reason}" if failure_reason else "")
        fid=db.execute("INSERT INTO research_findings(run_id,finding,evidence) VALUES(?,?,?)",
                       (rid,finding,evidence)).lastrowid
        did=db.execute("INSERT INTO research_decisions(run_id,decision) VALUES(?,?)",
                       (rid,"下一步研究方向（计划） "+next_step)).lastrowid
        note_id=db.execute("""INSERT INTO research_memory
            (run_id,conclusion,failure_reason,next_step,evidence,cause_status,created_utc,fingerprint,finding_id,decision_id)
            VALUES(?,?,?,?,?,?,?,?,?,?)""",(*content,created,digest,fid,did)).lastrowid
    return dict(status="already_saved" if previous else "saved",note_id=note_id,
                experiment_id=experiment_id,revision=revision,created_utc=created,fingerprint=digest)


def search(db,experiment_id="",revision=0,keyword="",offset=0,limit=5):
    if experiment_id:s6.eid(experiment_id)
    s6.number(revision)
    s6.require(not revision or experiment_id)
    s6.number(offset)
    s6.number(limit,1,5)
    keyword=s6.term(keyword)
    db.execute("BEGIN")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='research_memory'").fetchone():
        return {"rows":[],"next_offset":None}
    rows=db.execute("""SELECT e.experiment_id,e.revision,m.id note_id,m.created_utc,m.conclusion,
        m.failure_reason,m.cause_status,m.next_step,m.evidence,m.fingerprint
        FROM research_memory m JOIN experiments e ON e.run_id=m.run_id
        WHERE (?='' OR e.experiment_id=?) AND (?=0 OR e.revision=?)
        AND instr(lower(m.conclusion||char(10)||m.failure_reason||char(10)||m.next_step||char(10)||m.evidence),lower(?))
        ORDER BY m.id DESC LIMIT ? OFFSET ?""",
        (experiment_id,experiment_id,revision,revision,keyword,limit+1,offset)).fetchall()
    return {"rows":[dict(row) for row in rows[:limit]],"next_offset":offset+limit if len(rows)>limit else None}


def dispatch(tool,args,allowed=False):
    s6.require(tool in (READ,SAVE) and type(args) is dict)
    write=tool==SAVE
    s6.require(not write or allowed is True)
    path=s6.DB
    s6.require(path.is_file() and not path.is_symlink())
    mode="rw" if write else "ro"
    with closing(sqlite3.connect(path.as_uri()+"?mode="+mode,uri=True,timeout=2)) as db:
        db.row_factory=sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        if not write:db.execute("PRAGMA query_only=ON")
        with db:
            result=(save if write else search)(db,**args)
    if write:
        import local_archive
        local_archive.notify()
    return {"source":"S6 SQLite","tool":tool,**result}
