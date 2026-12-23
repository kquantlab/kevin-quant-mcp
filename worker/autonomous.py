"""Independent V5 namespace. Untrusted Python and output never run as Worker code."""
import difflib,json,math,os,re,shutil,sqlite3,tempfile,threading,time,uuid
from contextlib import contextmanager,closing
from pathlib import Path
import archive_push, backtest_jobs as jobs, local_archive, resources, s6_reader
import v5_r2 as r2
import v5_r2_reconstructed as proxy
R2_ENGINES={r2.ENGINE:r2,proxy.ENGINE:proxy}
import v5_anchor as anchor, v5_box as box, v5_catalog as cat
from v5_anchor import sha,require

HOME=box.HOME
DB=HOME/"lab.sqlite3"
READ=set("search_research_files read_research_file inspect_archive list_engines inspect_engine verify_engine read_experiment_code diff_experiment_code experiment_status experiment_logs experiment_results compare_runs research_history".split())
WRITE=set("refresh_catalog register_engine create_experiment write_research_script patch_experiment_code validate_script run_experiment cancel_experiment archive_experiment record_finding".split())
import registry as reg, research_output as artifacts
READ.update(reg.READ)
WRITE.update(reg.WRITE)
KEY="v5-sandbox"
QUEUE={}
LOCK=threading.RLock()
BASE="V112_H30_V5"
CUSTOM="PYTHON"
WINDOWS=anchor.WINDOWS
def dump(x):return json.dumps(x,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":"))
def encode(x):return dump(x).encode()
def safe_text(x,size=2500):
    require(type(x)==str and x.strip() and len(x.encode())<=size and "\0" not in x,"TEXT")
    archive_push.scan(x.encode())
    return x
def setup():
    HOME.mkdir(exist_ok=True,parents=True)
    with closing(sqlite3.connect(DB)) as c,c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS objects(kind TEXT, id TEXT, body TEXT, PRIMARY KEY(kind,id));
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, design TEXT UNIQUE, created INTEGER, body TEXT);
        """)
        for key,body in c.execute("SELECT id,body FROM runs").fetchall():
            obj=json.loads(body)
            if obj["status"] in ("running","queued"):
                obj.update(status="interrupted")
                if obj["spec"].get("dataset_id"):
                    obj.update(evidence=artifacts.seal(job_dir(key)),finding=artifacts.finding("interrupted"))
                c.execute("UPDATE runs SET body=? WHERE id=?",(dump(obj),key))
@contextmanager
def database(write=False):
    require(DB.resolve()==DB and DB.is_file(),"LAB_NOT_INITIALIZED")
    with closing(sqlite3.connect(DB.as_uri()+("?mode=rw" if write else "?mode=ro"),uri=True,timeout=4)) as c,c:
        if write:c.execute("BEGIN IMMEDIATE")
        yield c
def get(c,kind,key):
    row=c.execute("SELECT body FROM objects WHERE kind=? AND id=?",(kind,key)).fetchone()
    require(row,kind.upper()+"_NOT_FOUND")
    return json.loads(row[0])
def add(c,kind,key,value):
    raw=dump(value)
    c.execute("INSERT OR IGNORE INTO objects VALUES(?,?,?)",(kind,key,raw))
    require(get(c,kind,key)==value,"IMMUTABLE_CONFLICT")
    return value
def code(c,eid,revision):
    require(type(revision)==int and revision>=1,"REVISION")
    return get(c,"code",f"{eid}/{revision}")
def getrun(c,key):
    row=c.execute("SELECT body FROM runs WHERE id=?",(key,)).fetchone()
    require(row,"JOB_NOT_FOUND")
    return json.loads(row[0])
def update(key,**data):
    with database(True) as c:
        obj=getrun(c,key)
        obj.update(data)
        c.execute("UPDATE runs SET body=? WHERE id=?",(dump(obj),key))
def engines(c):
    return {proxy.ENGINE:dict(kind='reconstructed_replay',windows=[proxy.WINDOW],research_only=True,requires='verify_engine',original_snapshot_verified=False),
            r2.ENGINE:dict(kind="frozen_replay",windows=[r2.WINDOW],research_only=True,requires="verify_engine"),
            BASE:dict(kind="legacy",pin=jobs.PIN,tool="lab_validate"),
            anchor.ENGINE:dict(kind="frozen_replay",pin=anchor.PIN,windows=list(WINDOWS),research_only=True),
            CUSTOM:dict(kind="draft",sandbox="Docker",snapshot=anchor.PIN),
            **{k:json.loads(v) for k,v in c.execute("SELECT id,body FROM objects WHERE kind='engine'")}}
def clean(eid):
    require(re.fullmatch(r"R[0-9A-Z_]{3,39}",eid),"USE_R_NAMESPACE")
    return eid
def info(key,obj):
    return dict(job_id=key,**{k:v for k,v in obj.items() if k not in ("results","log","files")})
def status():
    data=dict(catalog_size=0,box_configured=box.PIN.is_file(),queue=list(QUEUE),
              custom_results="unverified script metrics",namespace="R",runs=0)
    if DB.is_file():
        with database() as c:
            data["runs"]=c.execute("SELECT count(*) FROM runs").fetchone()[0]
    if cat.CAT.is_file():data["catalog_size"]=len(cat.index())
    return data

def history(c,offset):
    rows=[info(k,json.loads(b)) for k,b in c.execute("SELECT id,body FROM runs ORDER BY rowid DESC")]
    return reg.page(rows,offset)
def job_dir(key):
    require(re.fullmatch("[0-9a-f]{32}",key),"JOB")
    folder=HOME/"runs"/key
    require(folder.resolve()==folder,"UNSAFE_PATH")
    return folder

def prepare_inputs(folder,window):
    with anchor.archive() as z:
        anchor.stage(folder,z)
        out=folder/"control"
        out.mkdir()
        prefix=anchor.base(window)
        for n in z.namelist():
            if n.startswith(prefix) and n.endswith(".csv"):
                (out/Path(n).name).write_bytes(z.read(n))
    # No executable mounted as an entrypoint. Experiment receives these data only.
    for p in (folder/"s5").glob("*.py"):p.unlink()
def execute_job(key,cancel):
    with database() as c:
        row=getrun(c,key)
        spec=row["spec"]
        src=code(c,spec["experiment_id"],spec["revision"])["source"] if spec["revision"] else None
    folder=job_dir(key)
    folder.mkdir(exist_ok=False,parents=True)
    update(key,status="running")
    resources.admit(cancel,extra=folder)
    if spec["engine"] in R2_ENGINES:
        result=R2_ENGINES[spec["engine"]].run(folder,spec,cancel)
    elif spec.get("dataset_id"):
        require(sha(src.encode())==spec["sha256"],"CODE_HASH")
        with tempfile.TemporaryDirectory(prefix="quant_data_") as tmp:
            inputs=Path(tmp).resolve()
            with database() as c:
                require(reg.bind(c,spec,inputs)==spec["pins"],"INPUT_CHANGED")
                reg.gate(c,spec)
                plan=reg.fetch(c,"plan",spec["plan_id"],spec["plan_revision"]) if spec.get("plan_id") else None
            if cancel.is_set():raise InterruptedError
            reply=box.execute(artifacts.wrap(src),cancel,inputs,spec,log=folder/"terminal.log",expected=spec["image"],artifacts=True)
            result=artifacts.finish(folder,reply,plan)
            m=result["metrics"]
            require(type(m)==dict and 0<len(m)<=40 and all(re.fullmatch("[a-zA-Z0-9_]{1,48}",k)
                and type(v) in (int,float) and math.isfinite(v) for k,v in m.items()),"RESULT_METRICS")
    elif src is None:
        result=anchor.run(folder,spec["window"],cancel)
        require(result["identical"],"CONTROL_MISMATCH")
    else:
        require(sha(src.encode())==spec["sha256"],"CODE_HASH")
        with tempfile.TemporaryDirectory(prefix="v5_inputs_") as tmp:
            folder_in=Path(tmp).resolve()
            prepare_inputs(folder_in,spec["window"])
            if cancel.is_set():raise InterruptedError
            result=box.execute(src,cancel,folder_in,spec,log=folder/"terminal.log",expected=spec["image"])
        m=result.get("metrics")
        require(type(m)==dict and 0<len(m)<=40 and all(re.fullmatch("[a-zA-Z0-9_]{1,48}",k)
            and type(v) in (int,float) and math.isfinite(v) for k,v in m.items()),"RESULT_METRICS")
    raw=encode(result)
    archive_push.scan(raw)
    require(len(raw)<=1000000,"RESULT_TOO_LARGE")
    if cancel.is_set():raise InterruptedError
    (folder/"result.json").write_bytes(raw)
    extra={"evidence":artifacts.seal(folder),"finding":artifacts.finding("completed",result=result)} if spec.get("dataset_id") else {}
    update(key,**extra,status="completed",metrics=result["metrics"],result_sha256=sha(raw),finished=int(time.time()))
    local_archive.notify()

def drain():
    while True:
        with jobs.LOCK:
            if not QUEUE:
                jobs.ACTIVE.pop(KEY,None)
                return
            key=next(iter(QUEUE))
            event=QUEUE[key]
        try:
            if event.is_set():raise InterruptedError
            execute_job(key,event)
        except Exception as exc:
            reason=str(exc) if type(exc)==ValueError and re.fullmatch("[A-Z_]+",str(exc)) else type(exc).__name__
            with database() as c:modern=getrun(c,key)["spec"].get("dataset_id")
            extra={"evidence":artifacts.seal(job_dir(key)),"finished":int(time.time())} if modern else {}
            if modern:extra["finding"]=artifacts.finding("cancelled" if isinstance(exc,InterruptedError) else "failed",reason)
            update(key,status="cancelled" if isinstance(exc,InterruptedError) else "failed",reason=reason,**extra)
            if modern:local_archive.notify()
            with jobs.LOCK:
                if not isinstance(exc,InterruptedError):
                    for item in QUEUE.values():item.set()
        finally:
            with jobs.LOCK:QUEUE.pop(key,None)

def start(eid,revision,request_id,expected_sha256):
    require(type(revision)==int and revision>=0,"REVISION")
    require(re.fullmatch("[a-zA-Z0-9_-]{8,64}",request_id),"REQUEST_ID")
    key=sha(request_id.encode())[:32]
    with jobs.LOCK:
        with database(True) as c:
            draft=get(c,"draft",eid)
            if draft["engine"] in R2_ENGINES:
                cfg,_=R2_ENGINES[draft["engine"]].inspect()
                require(cfg["ready"],cfg.get("reason","CONTROL_NOT_READY"))
                require(revision==0 and expected_sha256==cfg["pin"],"CONTROL_PIN")
                pin,image=cfg["pin"],cfg["image"]
            elif draft["engine"]==anchor.ENGINE:
                require(revision==0 and expected_sha256==anchor.PIN,"CONTROL_PIN")
                pin=anchor.PIN
                image=None
            else:
                src=code(c,eid,revision)
                pin=src["sha256"]
                image=box.image()
                require(pin==expected_sha256 and get(c,"valid",pin+"/"+image)["valid"],"VALIDATE_FIRST")
            spec=dict(**draft,revision=revision,sha256=pin,image=image,inputs=pin if draft["engine"] in R2_ENGINES else anchor.PIN)
            if draft.get("dataset_id"):
                require(reg.enabled(),"REGISTRY_NOT_ENABLED")
                require(reg.bind(c,draft)==draft["pins"],"INPUT_CHANGED")
                reg.gate(c,draft)
                spec.update(inputs=reg.digest(draft["pins"]),audit=reg.static(src["source"]))
            design=sha(encode(spec))
            old=c.execute("SELECT id,design FROM runs WHERE id=?",(key,)).fetchone()
            if old:
                require(old[1]==design,"REQUEST_CONFLICT")
                return dict(duplicate=True,**info(key,getrun(c,key)))
            if draft["engine"] in R2_ENGINES:
                for prior,body in c.execute("SELECT id,body FROM runs"):
                    prev=json.loads(body)["spec"]
                    if prev["engine"]==draft["engine"] and prev["sha256"]==pin:
                        return dict(duplicate=True,**info(prior,getrun(c,prior)))
            done=c.execute("SELECT id FROM runs WHERE design=?",(design,)).fetchone()
            if done:return dict(duplicate=True,**info(done[0],getrun(c,done[0])))
            require(not jobs.ACTIVE.keys()-{KEY} and not resources.stopping(),"BUSY")
            require(len(QUEUE)<resources.MAX_BATCHES,"QUEUE_FULL")
            row=dict(status="queued",spec=spec,created=int(time.time()))
            c.execute("INSERT INTO runs VALUES(?,?,?,?)",(key,design,row["created"],dump(row)))
        QUEUE[key]=threading.Event()
        if KEY not in jobs.ACTIVE:
            jobs.ACTIVE[KEY]=threading.Event()
            threading.Thread(target=drain,daemon=True,name="v5-fifo").start()
        return info(key,row)

def files(c,key,row):
    if row["spec"].get("dataset_id"):return artifacts.archive(c,key,row,job_dir(key))
    data=(job_dir(key)/"result.json").read_bytes()
    require(sha(data)==row["result_sha256"],"RESULT_HASH")
    spec=row["spec"]
    output={"result.json":data,"run.json":encode(row)}
    if spec["revision"]:
        src=code(c,spec["experiment_id"],spec["revision"])["source"].encode()
        require(sha(src)==spec["sha256"],"SOURCE_CHANGED")
        output["strategy.py"]=src
    else:
        for name,digest in json.loads(data)["actual"].items():
            require(re.fullmatch(r"[\w.-]+\.csv",name),"CSV_NAME")
            b=(job_dir(key)/"output"/name).read_bytes()
            require(sha(b)==digest,"CSV_HASH")
            output["output/"+name]=b
    if spec["engine"] in R2_ENGINES:
        for n,digest in json.loads(data)["evidence"].items():
            require(n in ("terminal.log","input_hashes.json","off_hashes.json","r2_hashes.json","off_diagnostics.json","r2_diagnostics.json"),"BAD_EVIDENCE")
            b=r2.read(job_dir(key)/n)
            require(sha(b)==digest,"EVIDENCE_HASH")
            output[n]=b
    for raw in output.values():archive_push.scan(raw)
    return output
def records():
    if not DB.is_file():return
    with database() as c:
        for key,b in c.execute("SELECT id,body FROM runs ORDER BY rowid"):
            row=json.loads(b)
            if row["spec"].get("dataset_id") and row["status"] in ("failed","cancelled","interrupted"):
                yield "v5/"+key,dict(status=row["status"]),files(c,key,row)
            elif row["status"]=="completed":
                yield "v5/"+key,dict(verified_result_hash=row["result_sha256"]),files(c,key,row)
        for k,b in c.execute("SELECT id,body FROM objects WHERE kind='note'"):
            yield "v5-note/"+k,dict(fingerprint=k),{"note.json":b.encode()}


def action(tool,p):
    if tool in reg.READ|reg.WRITE or (tool=="create_experiment" and p.get("dataset_id")):
        require(reg.enabled(),"REGISTRY_NOT_ENABLED")
    offset=p.get("offset",0)
    eid=p.get("experiment_id")
    rev=p.get("revision")
    key=p.get("job_id")
    if eid is not None:clean(eid)
    if tool=="import_dataset":return reg.enqueue_import(p)
    if tool in reg.READ|reg.WRITE:
        with database(tool in reg.WRITE) as c:return reg.action(c,tool,p)
    if tool=="search_research_files":return cat.search(**p)
    if tool=="read_research_file":return cat.read(**p)
    if tool=="inspect_archive":return cat.read(**p,listing=True)
    if tool=="refresh_catalog":
        items=cat.index()
        invalid=[k for k,v in items.items() if not (cat.S5/v["name"]).is_file() or sha(cat.path(v["name"]).read_bytes())!=v["sha256"]]
        return dict(registered=len(items),invalid=invalid[:30],valid=not invalid)
    if tool=="run_experiment":return start(eid,rev,p["request_id"],p["expected_sha256"])
    if tool=="cancel_experiment":
        with jobs.LOCK:
            require(key in QUEUE,"NOT_ACTIVE")
            QUEUE[key].set()
            return dict(status="cancel_requested")
    if tool=="validate_script":
        with database() as c:src=code(c,eid,rev)
        image=box.image()
        result=box.execute(src["source"],threading.Event(),limit=12,expected=image)
        if result["valid"]:
            with database(True) as c:add(c,"valid",src["sha256"]+"/"+image,result)
        with database() as c:
            d=get(c,"draft",eid)
            if d.get("dataset_id"):
                require(reg.bind(c,d)==d["pins"],"INPUT_CHANGED")
                result["static"]=reg.static(src["source"])
                if d.get("strategy_id"):
                    st=reg.fetch(c,"strategy",d["strategy_id"],d["strategy_revision"])
                    result["imported_static"]=reg.static(reg.blob(st["source_sha256"]).decode("utf-8-sig"))
                result["pins"]=d["pins"]
        return dict(sha256=src["sha256"],image=image,**result)
    with database(tool in WRITE) as c:
        if tool=="list_engines":return cat.page([dict(engine=k,**v) for k,v in engines(c).items()],offset)
        if tool in ("inspect_engine","verify_engine"):
            name=p["engine"]
            item=engines(c).get(name)
            require(item,"ENGINE_NOT_FOUND")
            if name in R2_ENGINES:
                item,_=R2_ENGINES[name].inspect()
                return dict(engine=name,**item)
            if name==anchor.ENGINE:
                with anchor.archive() as z:
                    item["inputs"]={k:len(v) for k,v in json.loads(z.read("input_hashes.json")).items()}
                    item["parameters"]=json.loads(z.read("input_hashes.json"))["parameters"]
                    if tool=="verify_engine":
                        with tempfile.TemporaryDirectory() as tmp:anchor.stage(Path(tmp),z)
                    item["control_metrics"]=[{k:row[k] for k in ("start","final_wealth","max_drawdown_pct","sharpe","closed_trades","r2_exits")}
                        for row in anchor.csv.DictReader(anchor.io.StringIO(z.read("summary.csv").decode("utf-8-sig"))) if row["arm"]=="A_BASE"]
            elif name==BASE:
                if tool=="verify_engine":jobs.snapshot(s6_reader.DB.parents[1],None,threading.Event())
            else:
                item["image"]=box.image()
                if name!=CUSTOM:
                    require(sha(code(c,item["experiment_id"],item["revision"])["source"].encode())==item["pin"],"ENGINE_PIN")
                    require(get(c,"valid",item["pin"]+"/"+item["image"])["valid"],"VALIDATE_FIRST")
            return dict(engine=name,verified=tool=="verify_engine",**item)
        if tool=="register_engine":
            name=p["engine"]
            require(re.fullmatch(r"P[A-Z0-9_]{3,40}",name) and name!=CUSTOM,"ENGINE_ID")
            require(not get(c,"draft",eid).get("plan_id"),"PLAN_FROZEN")
            source=code(c,eid,rev)
            require(get(c,"valid",source["sha256"]+"/"+box.image())["valid"],"VALIDATE_FIRST")
            return add(c,"engine",name,dict(experiment_id=eid,revision=rev,pin=source["sha256"],kind="sandbox"))
        if tool=="create_experiment":
            name=p["engine"]
            require(name in engines(c) and name!=BASE,"USE_LAB_FOR_V112")
            if p.get("dataset_id"):
                require(set(p)<=set("experiment_id engine window hypothesis parameters start end capital dataset_id dataset_revision strategy_id strategy_revision environment_id plan_id plan_revision baseline_job_id".split()),"INVALID_KEYS")
                require(name==CUSTOM or engines(c)[name].get("kind")=="sandbox","FROZEN")
                p=dict(p,window=p["start"]+"/"+p["end"])
                p["pins"]=reg.bind(c,p)
                if p.get("plan_id"):
                    require(name==CUSTOM,"PLAN_ENGINE")
                    plan=reg.fetch(c,"plan",p["plan_id"],p["plan_revision"])
                    text=reg.blob(plan["files"]["runner.py"]).decode()
                    add(c,"code",eid+"/1",dict(source=text,sha256=sha(text.encode())))
            else:
                require(set(p)=={"experiment_id","engine","window","hypothesis","parameters"},"DATASET_REQUIRED")
                require(p["window"] in ((r2.WINDOW,) if name in R2_ENGINES else WINDOWS),"WINDOW")
            require(isinstance(p["parameters"],dict),"PARAMETERS")
            safe_text(dump(p["parameters"]),1800)
            safe_text(p["hypothesis"])
            if name in (anchor.ENGINE,r2.ENGINE,proxy.ENGINE):require(not p["parameters"],"FROZEN")
            add(c,"draft",eid,p)
            if name not in (CUSTOM,anchor.ENGINE,r2.ENGINE,proxy.ENGINE):
                item=engines(c)[name]
                add(c,"code",eid+"/1",code(c,item["experiment_id"],item["revision"]))
            return dict(**p,revision=1 if p.get("plan_id") else 0 if name in (CUSTOM,anchor.ENGINE,r2.ENGINE,proxy.ENGINE) else 1)
        if tool in ("write_research_script","patch_experiment_code"):
            require(get(c,"draft",eid)["engine"] not in (anchor.ENGINE,r2.ENGINE,proxy.ENGINE),"FROZEN")
            require(not get(c,"draft",eid).get("plan_id"),"PLAN_FROZEN")
            prev=p["base_revision"]
            require(type(prev)==int and prev>=0,"REVISION")
            if prev:old=code(c,eid,prev)["source"]
            if tool=="patch_experiment_code":
                require(prev and p["find"] and old.count(p["find"])==1,"PATCH_NOT_UNIQUE")
                source=old.replace(p["find"],p["replacement"])
            else:source=p["source"]
            safe_text(source,65536)
            digest=sha(source.encode())
            add(c,"code",eid+"/"+str(prev+1),dict(source=source,sha256=digest))
            return dict(experiment_id=eid,revision=prev+1,sha256=digest)
        if tool=="read_experiment_code":
            item=code(c,eid,rev)
            return dict(sha256=item["sha256"],**cat.page(item["source"],offset))
        if tool=="diff_experiment_code":
            old=code(c,eid,p["previous"])["source"]
            new=code(c,eid,rev)["source"]
            return cat.page("".join(difflib.unified_diff(old.splitlines(True),new.splitlines(True))),offset)
        if tool=="research_history":
            if p["kind"]=="jobs":return history(c,offset)
            if p["kind"]=="finding":
                rows=[dict(job_id=k,**r["finding"]) for k,b in c.execute("SELECT id,body FROM runs ORDER BY rowid DESC")
                      for r in [json.loads(b)] if "finding" in r]
                return reg.page(rows,offset)
            require(p["kind"] in ("draft","note"),"KIND")
            return cat.page([json.loads(r[0]) for r in c.execute("SELECT body FROM objects WHERE kind=? ORDER BY rowid DESC",(p["kind"],))],offset)
        if tool=="compare_runs":
            require(2<=len(p["job_ids"])<=12,"COUNT")
            rows=[info(k,getrun(c,k)) for k in p["job_ids"]]
            require(all(r["status"]=="completed" for r in rows),"UNFINISHED")
            for r in rows:
                r["delta_vs_first"]={k:v-rows[0]["metrics"][k] for k,v in r["metrics"].items() if k in rows[0]["metrics"]}
            return dict(rows=rows,same_window=len({x["spec"]["window"] for x in rows})==1,
                same_inputs=len({x["spec"].get("inputs") for x in rows})==1,
                same_capital=len({x["spec"].get("capital") for x in rows})==1)
        row=getrun(c,key)
        if tool=="experiment_status":
            return dict(**info(key,row),queue=list(QUEUE),backup=local_archive.status())
        if tool=="record_finding":
            require(row["status"] in ("completed","failed","cancelled","interrupted"),"UNFINISHED")
            for x in ("conclusion","evidence","next_step"):safe_text(p[x],900)
            p=dict(**p,design_sha256=sha(encode(row["spec"])))
            digest=sha(encode(p))
            add(c,"note",digest,p)
            c.commit()
            local_archive.notify()
            return dict(fingerprint=digest,status="saved")
        if tool=="experiment_logs":
            f=job_dir(key)/"terminal.log"
            if not f.is_file():return dict(status=row["status"],rows="",next_offset=None)
            raw=f.read_bytes()[:1048576]
            archive_push.scan(raw)
            return cat.page(raw.decode("utf8","replace"),offset)
        require(row["status"]=="completed" or row["spec"].get("dataset_id") and row["status"] in ("failed","cancelled","interrupted"),"UNFINISHED")
        if tool=="archive_experiment":
            files(c,key,row)
            local_archive.notify()
            return dict(status="sync_requested",job_id=key)
        if tool=="experiment_results":
            output=files(c,key,row)
            member=p["member"]
            require(member in output,"NO_MEMBER")
            return dict(members=sorted(output),sha256=sha(output[member]),**cat.page(output[member].decode("utf-8-sig"),offset))
        raise ValueError("UNKNOWN_TOOL")

def dispatch(tool,params,grant):
    try:
        require(grant=="research.autonomous","CONSENT_REQUIRED")
        with LOCK:
            result=action(tool,params)
            require(len(encode(result))<=120000,"PAGE_TOO_LARGE")
            return result
    except Exception as exc:
        reason=str(exc)
        return dict(error=reason if re.fullmatch("[A-Z][A-Z0-9_]{1,60}",reason) else "V5_INVALID_OR_UNAVAILABLE")
