"""V4 bounded research. Only generated integer exposure arguments enter the frozen engine."""
import hashlib,json,os,re,shutil,sqlite3,subprocess,sys,threading,time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import attribution as a
import history as h
import long_report as lr
import lab41
import backtest_jobs as jobs
import s6_reader

EXTRA={"lab_validate","lab_compare","lab_data_coverage","lab_capabilities"}
READ=EXTRA|{"lab_history","lab_report"}
WRITE={"lab_matrix","lab_start","lab_cancel","lab_restore"}
ACTIVE={}
def db(write=False):
    if s6_reader.DB.resolve()!=s6_reader.DB or not s6_reader.DB.is_file():raise ValueError("unsafe database")
    c=sqlite3.connect(s6_reader.DB.as_uri()+("?mode=rw" if write else "?mode=ro"),uri=True,timeout=5)
    c.row_factory=sqlite3.Row
    if write:
        c.execute("""CREATE TABLE IF NOT EXISTS lab_runs(
        experiment_id TEXT, revision INTEGER, batch TEXT, spec TEXT, state TEXT,
        created TEXT DEFAULT CURRENT_TIMESTAMP, result TEXT, git_sha TEXT, error TEXT,
        PRIMARY KEY(experiment_id,revision))""")
    return c

def fetch(c,eid="",rev=0):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lab_runs'").fetchone():
        return []
    return [dict(r) for r in c.execute("""SELECT * FROM lab_runs WHERE (?='' OR experiment_id=?)
    AND (?=0 OR revision=?) ORDER BY rowid DESC LIMIT 30""",(eid,eid,rev,rev))]

def public(r):
    d={k:v for k,v in r.items() if k!="result"}
    d["spec"]=json.loads(d["spec"])
    if d["state"] in ("queued","running") and d["batch"] not in ACTIVE:
        d["state"]="interrupted"
    return d

def git(p,*args):
    env={k:v for k,v in os.environ.items() if k.upper() in ("SYSTEMROOT","PATH","TEMP","TMP","WINDIR")}
    env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT="0")
    return subprocess.check_output(["git","-c","core.hooksPath="+os.devnull,"-c","user.name=Kevin Quant Lab",
           "-c","user.email=lab@localhost","-c","core.autocrlf=false",*args],cwd=p,env=env,
           stderr=subprocess.PIPE,timeout=30,text=True).strip()

def engine(stage,folder,pct,event,spec):
    env={k:v for k,v in os.environ.items() if k.upper() in ("SYSTEMROOT","PATH","TEMP","TMP","WINDIR","LOCALAPPDATA","APPDATA","USERPROFILE","HOMEDRIVE","HOMEPATH")}
    env.update(MPLBACKEND="Agg",MPLCONFIGDIR=str(stage/"mpl"),OPENBLAS_NUM_THREADS="1")
    observed=lr.instrument(stage)
    (folder/"observer.sha256").write_text(observed,encoding="ascii")
    script=stage/"run_frozen.py"
    code=script.read_text(encoding="utf8")
    spec=h.normalize({k:spec[k] for k in (*h.FIELDS,"experiment_id","exposure_pct")})
    h.calendar(stage,spec)
    for k,v in h.DEFAULT.items():
        old=f"'--{k}','{v}'"
        a.check(code.count(old)==1)
        code=code.replace(old,f"'--{k}','{spec[k]}'")
    marker="try:runpy.run_path"
    a.check(code.count(marker)==1)
    code=code.replace(marker,f"sys.argv.extend(['--max-exposure','{pct/100}'])\n"+marker)
    script.write_text(code,encoding="utf8")
    (folder/"experiment.py").write_text(code,encoding="utf8")
    with (folder/"terminal.log").open("wb") as log, subprocess.Popen(
        [sys.executable,"-I","-B","-u","-X","utf8","run_frozen.py"],cwd=stage,env=env,
        stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
        until=time.monotonic()+3600
        while proc.poll() is None:
            if event.wait(.25) or time.monotonic()>until:
                proc.kill()
                proc.wait()
                if event.is_set():raise InterruptedError()
                raise TimeoutError()
        if proc.returncode:raise RuntimeError("engine")
    shutil.copytree(stage/"results/E000"/("fresh_start_live_parity_"+spec["start"].replace("-","")+"_h30_results"),folder/"output")
    return folder/"output"

def produce(row,event):
    root=s6_reader.DB.parents[1].resolve()
    eid,rev=row["experiment_id"],row["revision"]
    spec=json.loads(row["spec"])
    spec={**h.DEFAULT,**spec}
    pct=spec["exposure_pct"]
    validate(eid,pct)
    folder=root/"experiments"/eid/f"r{rev:03d}"
    a.check(folder.resolve()==folder)
    folder.mkdir(parents=True,exist_ok=False)
    with TemporaryDirectory(prefix="quant40_") as tmp:
        stage=Path(tmp)
        jobs.snapshot(root,stage,event)
        input_pins=h.pins(stage)
        expected=a.baseline(stage,root)
        # Analyze immutable copies and hash those bytes again before saving.
        base=stage/"reference"
        shutil.copytree(root/a.RESULT,base)
        a.check(expected=={p.name:a.digest(p) for p in base.glob("*.csv")})
        if pct:
            output=engine(stage,folder,pct,event,spec)
        else:
            output=base
            (folder/"experiment.py").write_text("from attribution import analyze\n\ndef run(stage, baseline):\n    return analyze(stage, baseline)\n",encoding="utf8")
        if event.is_set():raise InterruptedError()
        hashes={p.name:a.digest(p) for p in output.glob("*.csv")}
        a.check(set(hashes)==set(expected))
        if h.frozen(spec) and pct==95:a.check(hashes==expected)
        lr.near(float(a.read(output/"fresh_start_summary.csv")[0]["max_stock_exposure_pct"]),pct or 95)
        report=lr.summarize(stage,output,spec)
        baseline_id="E000"
        baseline_revision=1
        if h.frozen(spec):
            ref=lr.summarize(stage,base,spec)
            legacy=a.analyze(stage,output) if report["trades"] and not report["stats"]["open_positions"] else dict(stats={},memory=report["memory"],trades=[])
            report["stats"].update(legacy["stats"])
            report["memory"]=legacy["memory"]
            if not pct:report["stats"]["skips"]=None
            for trade,old in zip(report["trades"],legacy["trades"]):
                trade.update({k:v for k,v in old.items() if k not in trade})
        elif pct==95:
            ref=report
            baseline_id=eid
            baseline_revision=rev
            expected=hashes
        else:
            with closing(db()) as c:
                anchor=lab41.reference(c,spec)
            a.check(anchor is not None)
            baseline_id=anchor["experiment_id"]
            baseline_revision=anchor["revision"]
            ref=json.loads(anchor["result"])
            expected=ref["evidence"]["output"]
        before=ref["metrics"]
        report["stats"]["retention_pct"]=lr.retention(ref,report)
        report.update(baseline=before,baseline_id=baseline_id,baseline_revision=baseline_revision,
                      delta={k:v-before[k] if v is not None and before[k] is not None else None for k,v in report["metrics"].items()},
                      evidence=dict(inputs=jobs.PIN,definition=1,pins=input_pins,parameters=h.fingerprint(spec),
                                    observer=(folder/"observer.sha256").read_text() if pct else None,
                                    baseline=expected,output=hashes,matched=sum(hashes[k]==v for k,v in expected.items()),
                                    code=a.digest(folder/"experiment.py"),analyzer=a.digest(Path(lr.__file__))))
        a.baseline(stage,root)
    body=json.dumps(report,ensure_ascii=False,allow_nan=False)
    (folder/"report.json").write_text(body,encoding="utf8")
    (folder/"report.md").write_text(lr.markdown(eid,report),encoding="utf8")
    (folder/"plan.json").write_text(row["spec"],encoding="utf8")
    git(folder,"init","-q","-b","main")
    git(folder,"add","--","experiment.py","plan.json","report.md","report.json")
    git(folder,"commit","-qm",f"{eid} revision {rev}")
    return body,git(folder,"rev-parse","HEAD")

def update(row,state,body=None,sha=None,error=None):
    with closing(db(True)) as c,c:
        c.execute("UPDATE lab_runs SET state=?,result=?,git_sha=?,error=? WHERE experiment_id=? AND revision=?",
                  (state,body,sha,error,row["experiment_id"],row["revision"]))

def loop(rows,event):
    stop="cancelled"
    try:
        for r in rows:
            if event.is_set():
                update(r,stop)
                continue
            try:
                update(r,"running")
                body,sha=produce(r,event)
                with jobs.LOCK:
                    if event.is_set():raise InterruptedError()
                    update(r,"completed",body,sha)
                    spec=json.loads(r["spec"])
                    delta=json.loads(body)["delta"]
                    if (spec["policy"]=="stop_on_dominance" and spec["exposure_pct"]
                            and delta["profit"]>0 and delta["max_drawdown_pct"]>0):
                        stop="skipped"
                        event.set()
            except InterruptedError:
                update(r,"cancelled")
            except Exception as ex:
                stop="blocked"
                event.set()
                update(r,"failed",error=type(ex).__name__+(":"+str(ex) if isinstance(ex,(ValueError,RuntimeError)) else ""))
    finally:
        with jobs.LOCK:
            key=rows[0]["batch"]
            ACTIVE.pop(key,None)
            jobs.ACTIVE.pop(key,None)

def validate(eid,pct):
    if not re.fullmatch(r"E(?:[0-9]{3}|[1-9][0-9]{3,5})",eid) or int(eid[1:])<1 or type(pct)!=int or not (pct==0 or 10<=pct<=95) or (int(eid[1:])==1 and pct):
        raise ValueError("invalid plan")

def start(plans,request_id,restore=0,policy="all",matrix=False):
    if policy not in ("all","stop_on_dominance"):raise ValueError()
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}",request_id) or not 1<=len(plans)<=(12 if matrix else 3):
        raise ValueError("invalid batch")
    plans=lab41.prepared(plans)
    key="lab-"+hashlib.sha256(request_id.encode()).hexdigest()[:24]
    with jobs.LOCK,closing(db(True)) as c:
        c.execute("BEGIN IMMEDIATE")
        specs=[json.dumps(dict(**x,restore=restore,policy=policy),sort_keys=True) for x in plans]
        old=[dict(r) for r in c.execute("SELECT * FROM lab_runs WHERE batch=? ORDER BY rowid",(key,))]
        if old:
            if [json.loads(x) for x in specs]!=[{**h.DEFAULT,**json.loads(x["spec"])} for x in old]:raise ValueError("request conflict")
            return dict(batch=key,rows=list(map(public,old)),duplicate=True)
        lab41.preflight(c,plans,s6_reader.DB.parents[1],restore)
        if jobs.ACTIVE:return {"error":"BUSY"}
        rows=[]
        for plan,spec in zip(plans,specs):
            eid=plan["experiment_id"]
            prior=fetch(c,eid)
            rev=prior[0]["revision"]+1 if prior else 1
            c.execute("INSERT INTO lab_runs(experiment_id,revision,batch,spec,state) VALUES(?,?,?,?,'queued')",(eid,rev,key,spec))
            rows.append(fetch(c,eid)[0])
        c.commit()
        event=ACTIVE[key]=jobs.ACTIVE[key]=threading.Event()
        threading.Thread(target=loop,args=(rows,event),daemon=False).start()
        return dict(batch=key,rows=list(map(public,rows)))

def dispatch(tool,experiment_id="",revision=0,section="summary",offset=0,plans=None,request_id="",batch="",policy="all",start_date=None,end=None,experiment_ids=None):
    if tool in EXTRA:return lab41.read(tool,plans,start_date,end,experiment_ids,offset)
    if tool=="lab_matrix":return start(plans,request_id,matrix=True)
    if tool=="lab_start":return start(plans,request_id,policy=policy)
    if tool=="lab_cancel":
        with jobs.LOCK:
            if batch not in ACTIVE:return {"status":"inactive"}
            ACTIVE[batch].set()
            return {"status":"cancelling"}
    if tool=="lab_restore" and (not experiment_id or revision<1):raise ValueError()
    if offset<0:raise ValueError()
    with closing(db()) as c:
        rows=fetch(c,experiment_id,revision)
    if tool=="lab_history":return {"rows":list(map(public,rows))}
    if not experiment_id or not rows:return {"error":"NOT_FOUND"}
    r=rows[0]
    if tool=="lab_restore":
        if revision<1 or r["state"]!="completed":raise ValueError()
        return start([{k:v for k,v in json.loads(r["spec"]).items() if k not in ("restore","policy")}],request_id,revision)
    data=public(r)
    if r["result"]:
        report=json.loads(r["result"])
        if section=="summary":data.update({k:report[k] for k in ("metrics","stats","baseline","delta","memory","baseline_id","baseline_revision") if k in report})
        elif section=="trades" and offset>=0:data["trades"]=report["trades"][offset:offset+20]
        elif section=="groups":
            data["groups"]={k:v[offset:offset+100] for k,v in report["groups"].items()}
            data["next_offset"]=offset+100 if any(len(v)>offset+100 for v in report["groups"].values()) else None
        elif section in ("monthly","winners","skips") and section in report:
            data[section]=report[section][offset:offset+50]
            data["next_offset"]=offset+50 if len(report[section])>offset+50 else None
        elif section in ("annual","evidence") and section in report:data[section]=report[section]
        else:raise ValueError()
    return data

