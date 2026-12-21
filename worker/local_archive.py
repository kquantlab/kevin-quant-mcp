"""Append-only Git archive. No user-selected destinations or MCP-supplied paths."""
import hashlib
import json
import logging
import os
import re
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

import archive_push
import attribution
import backtest_jobs
import s6_reader

log = logging.getLogger("quant.worker")
wake = threading.Event()
state = {"mode":"local_only", "push_enabled":False, "status":"idle"}
FILES = ("experiment.py", "plan.json", "report.md", "report.json")
ATTR = b"* -text -filter -ident\n"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def git(path, *args):
    env = {k:v for k,v in os.environ.items()
           if not k.upper().startswith(("GIT_", "KEVIN_"))}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return subprocess.run(["git","-c","core.hooksPath="+os.devnull,
                           "-c","user.name=Kevin Research Archive",
                           "-c","user.email=archive@localhost",
                           "-c","core.autocrlf=false",*args],cwd=path,env=env,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          timeout=90,check=True).stdout


def sha(data):
    return hashlib.sha256(data).hexdigest()


def encoded(obj):
    return (json.dumps(obj,sort_keys=True,ensure_ascii=False,indent=2,allow_nan=False)+"\n").encode()


def read(path):
    check(path.resolve()==path and path.is_file() and path.stat().st_nlink==1,"unsafe source")
    return path.read_bytes()


def outputs(folder,expected):
    check(len(expected)==17 and set(expected)=={p.name for p in folder.glob("*.csv")},"CSV set")
    files={}
    for name,digest in expected.items():
        check(re.fullmatch(r"[a-zA-Z0-9_]+\.csv",name),"CSV name")
        data=read(folder/name)
        check(sha(data)==digest,"CSV digest")
        files["output/"+name]=data
    return files


def snapshot(root,jobs):
    db=root/"database/research.db"
    check(db.resolve()==db and db.is_file(),"database path")
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True,timeout=5)) as con:
        con.row_factory=sqlite3.Row
        con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN")
        base=dict(con.execute("SELECT experiment_id,revision,fingerprint,indexed_utc FROM experiments WHERE experiment_id='E000' AND revision=1").fetchone())
        labs=con.execute("SELECT * FROM lab_runs WHERE state='completed' ORDER BY rowid").fetchall()
        notes=con.execute("SELECT e.experiment_id,e.revision,m.* FROM research_memory m JOIN experiments e USING(run_id) ORDER BY m.id").fetchall()
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lab_memory'").fetchone():
            notes.extend(con.execute("SELECT * FROM lab_memory ORDER BY id").fetchall())
    backtest_jobs.snapshot(root,None,threading.Event())
    hashes=attribution.baseline(root,root)
    base["engine_pin"]=backtest_jobs.PIN
    files=outputs(root/attribution.RESULT,hashes)
    files["E000_files.csv"]=read(root/"reports/E000_files.csv")
    engine=root/"baseline/V112_H30"
    for src in (root/"run_frozen.py",*engine.glob("*.py"),*(engine/"frozen_v112").glob("*.csv")):
        files["engine/"+src.relative_to(root).as_posix()]=read(src)
    summary,=attribution.read(root/attribution.RESULT/"fresh_start_summary.csv")
    files["plan.json"]=encoded({k:summary[k] for k in ("requested_start","actual_end","initial_capital",
        "whole_shares","max_stock_exposure_pct","h30_harvest_rate_pct")})
    files["summary.json"]=encoded(attribution.metrics(root/attribution.RESULT))
    yield "E000/r001",base,files
    for row in labs:
        eid,rev,commit=row["experiment_id"],row["revision"],row["git_sha"]
        check(re.fullmatch("E[0-9]{3,10}",eid) and rev>0 and re.fullmatch("[0-9a-f]{40}",commit),"revision")
        key=f"{eid}/r{rev:03d}"
        folder=root/"experiments"/key
        check(folder.resolve()==folder and (folder/".git").is_dir() and
              (folder/".git").resolve()==folder/".git","experiment git")
        check(git(folder,"rev-parse","HEAD").decode().strip()==commit,"source SHA")
        files={n:read(folder/n) for n in FILES}
        # Verify the original commit (including possible Git CRLF normalization).
        tree={line.split("\t",1)[1]:line.split()[2] for line in
              git(folder,"ls-tree",commit).decode().splitlines()}
        for name,data in files.items():
            def oid(raw):
                return hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()
            check(tree[name] in (oid(data),oid(data.replace(b"\r\n",b"\n"))),"source change")
        plan=json.loads(row["spec"])
        report=json.loads(row["result"])
        check(json.loads(files["report.json"])==report and json.loads(files["plan.json"])==plan,"SQL mismatch")
        evidence=report["evidence"]
        check(sha(files["experiment.py"])==evidence["code"],"code mismatch")
        ref=None
        if plan["exposure_pct"]:
            files.update(outputs(folder/"output",evidence["output"]))
            if plan.get("variant")=="account_risk_v1":
                ledger=read(folder/"output/risk.jsonl")
                check(sha(ledger)==evidence["risk"]["ledger_sha256"],"risk ledger")
                files["output/risk.jsonl"]=ledger
            for name in ("observer.sha256","output/skips.jsonl"):
                if (folder/name).is_file():
                    files[name]=read(folder/name)
        else:
            check(evidence["output"]==hashes,"attribution baseline")
            ref="E000/r001"
        yield key,dict(experiment_id=eid,revision=rev,git_sha=commit,created=row["created"],
                       plan=plan,output_reference=ref),files
    for note in notes:
        text="\n\n".join("## "+k+"\n\n"+str(note[k]) for k in
                         ("conclusion","failure_reason","cause_status","next_step","evidence"))
        yield f"memory/note-{int(note['id']):06d}",dict(experiment_id=note["experiment_id"],revision=note["revision"]),{
            "note.json":encoded(dict(note)),"note.md":(text+"\n").encode()}
    if jobs.is_dir():
        for folder in sorted(jobs.iterdir()):
            if not re.fullmatch("[a-f0-9]{32}",folder.name) or not (folder/"status.json").is_file():
                continue
            job=json.loads(read(folder/"status.json"))
            if job.get("status")!="completed":
                continue
            check(job["job_id"]==folder.name and job["matched"]==17 and not job["different"],"replay status")
            outputs(folder/"results",hashes)
            yield "replays/"+folder.name,dict(output_reference="E000/r001"),{"status.json":encoded(job)}

    import autonomous
    yield from autonomous.records()


def sync(root,jobs,hashes=None):
    dest=root/"research-archive"
    check(root.resolve()==root and dest.resolve()==dest,"archive path")
    dest.mkdir(exist_ok=True)
    if not (dest/".git").exists():
        check(not any(dest.iterdir()),"nonempty destination")
        git(dest,"init","-q","-b","main")
    check((dest/".git").resolve()==dest/".git" and (dest/".git").is_dir(),"git directory")
    check(Path(git(dest,"rev-parse","--show-toplevel").decode().strip()).resolve()==dest,"git root")
    check(not git(dest,"remote").strip() and git(dest,"branch","--show-current").strip()==b"main","local main required")
    # Recover our own interrupted add only if the staged files are exact new records.
    indexed=set(git(dest,"ls-files").decode().splitlines())
    tracked=(set(git(dest,"ls-tree","-r","--name-only","HEAD").decode().splitlines())
             if git(dest,"branch","--list","main").strip() else set())
    staged=set(git(dest,"diff","--cached","--name-only").decode().splitlines())
    check(staged==indexed-tracked and not (staged & tracked),"pending edits")
    if tracked:
        check(read(dest/".gitattributes")==ATTR,"archive attributes")
        check(not git(dest,"diff","--name-only").strip(),"modified archive")
    count=added=0
    expected={".gitattributes"}
    for key,meta,files in snapshot(root,jobs):
        count+=1
        files["manifest.json"]=encoded(dict(schema=1,**meta,sha256={k:sha(v) for k,v in files.items()}))
        paths={key+"/"+name:value for name,value in files.items()}
        if hashes is not None:
            hashes[".gitattributes"]=sha(ATTR)
            hashes.update({name:sha(value) for name,value in paths.items()})
        expected.update(paths)
        if not tracked:
            paths[".gitattributes"]=ATTR
        missing=[]
        for name,data in paths.items():
            target=dest/name
            check(target.resolve()==target,"unsafe target")
            if target.exists():
                check(read(target)==data,"immutable archive differs")
            else:
                check(name not in tracked,"tracked archive missing")
                target.parent.mkdir(parents=True,exist_ok=True)
                with target.open("xb") as out:
                    out.write(data)
            if name not in tracked:
                if name in staged:
                    check(git(dest,"show",":"+name)==data,"pending data mismatch")
                missing.append(name)
        if missing:
            git(dest,"add","-f","--",*missing)
            git(dest,"commit","-qm","Archive "+key+" "+meta.get("git_sha","")[:10],"--",*missing)
            tracked.update(missing)
            added+=1
    check(staged<=tracked and expected==tracked,"archive source missing or unexpected file")
    return dict(records=count,new_commits=added,head=git(dest,"rev-parse","HEAD").decode().strip())


def status():
    return dict(state)


def notify():
    wake.set()


def start(*,allow_backup=False):
    def loop():
        global state
        while True:
            wake.wait()
            wake.clear()
            state=dict(status="syncing",push_enabled=False,mode="checking")
            try:
                root=s6_reader.DB.parents[1]
                hashes={}
                info=(sync(root,backtest_jobs.HOME,hashes) if allow_backup else sync(root,backtest_jobs.HOME))
                state=dict(**info,mode="local_only",status="syncing",push_enabled=False,
                           local_verified=True,last_local=int(time.time()))
                log.info("local archive %s",info)
                repo_id=archive_push.configured() if allow_backup else None
                if repo_id:
                    state=dict(state,mode="private_github",push_enabled=True,status="pushing")
                    result=archive_push.publish(root/"research-archive",info["head"],hashes,repo_id)
                    state=dict(state,**result)
                    log.info("verified archive branch at %s",result["remote_head"])
                state=dict(state,status="ok",last_success=int(time.time()))
            except Exception as exc:
                code=str(exc) if isinstance(exc,archive_push.Blocked) else type(exc).__name__
                state=dict(state,status="error",error_code=code)
                log.error("archive error %s; retry after 300s",code)
                wake.wait(300)
                wake.set()
    threading.Thread(target=loop,name="local-archive",daemon=True).start()
    notify()
