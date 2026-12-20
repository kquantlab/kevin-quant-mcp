"""Revision-bound S6 research notes. Only append after explicit authorization."""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

import s6_reader as s6
from periods import Fault

LAB_SCHEMA="""CREATE TABLE IF NOT EXISTS lab_memory(
 id INTEGER PRIMARY KEY, experiment_id TEXT NOT NULL, revision INTEGER NOT NULL,
 git_sha TEXT NOT NULL, created_utc TEXT NOT NULL, conclusion TEXT NOT NULL,
 failure_reason TEXT NOT NULL, next_step TEXT NOT NULL, evidence TEXT NOT NULL,
 cause_status TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE,
 FOREIGN KEY(experiment_id,revision) REFERENCES lab_runs(experiment_id,revision))"""


def exists(db,name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone())


def next_id(db):
    return 1+max((db.execute("SELECT coalesce(max(id),0) FROM "+name).fetchone()[0]
                  for name in ("research_memory","lab_memory") if exists(db,name)),default=0)


def save_lab(db,eid,rev,fields):
    row=db.execute("SELECT state,git_sha FROM lab_runs WHERE experiment_id=? AND revision=?",
                   (eid,rev)).fetchone() if exists(db,"lab_runs") else None
    if not row:
        if exists(db,"lab_runs") and db.execute("SELECT 1 FROM lab_runs WHERE experiment_id=?",(eid,)).fetchone():
            raise Fault("REVISION_NOT_FOUND")
        raise Fault("EXPERIMENT_NOT_FOUND")
    if row["state"]!="completed":
        raise Fault("EXPERIMENT_NOT_COMPLETED")
    if not row["git_sha"]:
        raise Fault("REPORT_DATA_MISSING")
    db.execute(LAB_SCHEMA)
    target=(eid,rev,row["git_sha"])
    digest=hashlib.sha256(json.dumps(("lab",*target,*fields)).encode()).hexdigest()
    old=db.execute("SELECT id,created_utc FROM lab_memory WHERE fingerprint=?",(digest,)).fetchone()
    if old:
        note_id,created=old
    else:
        note_id,created=next_id(db),datetime.now(timezone.utc).isoformat()
        db.execute("""INSERT INTO lab_memory
            (id,experiment_id,revision,git_sha,created_utc,conclusion,failure_reason,next_step,evidence,cause_status,fingerprint)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(note_id,*target,created,*fields,digest))
    return dict(status="already_saved" if old else "saved",note_id=note_id,
                experiment_id=eid,revision=rev,created_utc=created,fingerprint=digest,git_sha=row["git_sha"])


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
         failure_reason="", cause_status="unknown", *,lab_access=False):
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
    if run is None:
        if experiment_id=="E000":
            raise Fault("REVISION_NOT_FOUND")
        if not lab_access:
            raise Fault("LAB_ACCESS_REQUIRED")
        return save_lab(db,experiment_id,revision,(conclusion,failure_reason,next_step,evidence,cause_status))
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
            (id,run_id,conclusion,failure_reason,next_step,evidence,cause_status,created_utc,fingerprint,finding_id,decision_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(next_id(db),*content,created,digest,fid,did)).lastrowid
    return dict(status="already_saved" if previous else "saved",note_id=note_id,
                experiment_id=experiment_id,revision=revision,created_utc=created,fingerprint=digest)


def search(db,experiment_id="",revision=0,keyword="",offset=0,limit=5,*,lab_access=False):
    if experiment_id:s6.eid(experiment_id)
    s6.number(revision)
    s6.require(not revision or experiment_id)
    s6.number(offset)
    s6.number(limit,1,5)
    keyword=s6.term(keyword)
    db.execute("BEGIN")
    sources=[]
    cols="m.id note_id,m.created_utc,m.conclusion,m.failure_reason,m.cause_status,m.next_step,m.evidence,m.fingerprint"
    if exists(db,"research_memory"):
        sources.append("SELECT e.experiment_id,e.revision,"+cols+",NULL git_sha FROM research_memory m JOIN experiments e USING(run_id)")
    if lab_access and exists(db,"lab_memory"):
        sources.append("SELECT m.experiment_id,m.revision,"+cols+",m.git_sha FROM lab_memory m")
    if not sources:return {"rows":[],"next_offset":None}
    rows=db.execute("SELECT * FROM ("+" UNION ALL ".join(sources)+""") m
        WHERE (?='' OR m.experiment_id=?) AND (?=0 OR m.revision=?)
        AND instr(lower(m.conclusion||char(10)||m.failure_reason||char(10)||m.next_step||char(10)||m.evidence),lower(?))
        ORDER BY m.note_id DESC LIMIT ? OFFSET ?""",
        (experiment_id,experiment_id,revision,revision,keyword,limit+1,offset)).fetchall()
    return {"rows":[dict(row) for row in rows[:limit]],"next_offset":offset+limit if len(rows)>limit else None}


def dispatch(tool,args,allowed=False,*,lab_access=False):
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
            if "lab_access" in args:raise Fault("INVALID_REQUEST")
            try:
                result=(save if write else search)(db,lab_access=lab_access,**args)
            except Fault:
                raise
            except (ValueError,TypeError) as exc:
                raise Fault("INVALID_REQUEST") from exc
    if write:
        import local_archive
        local_archive.notify()
    return {"source":"S6 SQLite","tool":tool,**result}
