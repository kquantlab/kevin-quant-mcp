"""One offline E000 job per Worker. Never executes a client-supplied path or command."""
import csv, hashlib, json, os, re, shutil, subprocess, sys, threading, time
from pathlib import Path
from tempfile import TemporaryDirectory
import s6_reader, resources

PIN="df3b38455e3cb7ed67fb18cc82f13efd405e3607e3216b9ca5da743ea82a1d86"
HOME=Path(os.environ.get("LOCALAPPDATA",Path.home()))/"KevinQuantV23"/"jobs"
TOOLS={"run_backtest","get_job_status","get_job_output","cancel_job"}
LOCK=threading.RLock()
ACTIVE={}
OWNER=os.urandom(12).hex()

def snapshot(root,stage,cancel,*,capture=None):
    b=root/"baseline/V112_H30"
    files=[root/"run_frozen.py",root/"reports/E000_files.csv",*b.glob("*.py"),
           *(b/"frozen_v112").glob("*.csv"),*(root/"data").rglob("*.csv")]
    h=hashlib.sha256()
    for src in sorted(files,key=lambda p:p.as_posix()):
        if cancel.is_set():raise InterruptedError()
        rel=src.relative_to(root)
        if src.resolve()!=root.resolve()/rel or src.stat().st_size>16000000:
            raise ValueError("unsafe input")
        data=src.read_bytes()
        if capture is not None and rel.as_posix() in capture:capture[rel.as_posix()]=data
        h.update(rel.as_posix().encode()+b'\0'+hashlib.sha256(data).digest())
        if stage is None:continue
        dest=stage/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(data)
    if h.hexdigest()!=PIN:raise ValueError("input mismatch")
    if stage is not None:(stage/"logs").mkdir()

def update(folder,status,**extra):
    with LOCK:
        data=dict(job_id=folder.name,experiment_id="E000",status=status,updated_utc=int(time.time()),**extra)
        tmp=folder/"status.tmp"
        tmp.write_text(json.dumps(data),encoding="utf8")
        tmp.replace(folder/"status.json")
        return data

def worker(folder,cancel):
    try:
        resources.admit(cancel,extra=folder)
        with TemporaryDirectory(prefix="quant25_") as tmp:
            stage=Path(tmp)
            snapshot(s6_reader.DB.parents[1],stage,cancel)
            if cancel.is_set():raise InterruptedError()
            env={k:v for k,v in os.environ.items() if k.upper() in
                 ("SYSTEMROOT","WINDIR","PATH","TEMP","TMP","LOCALAPPDATA","APPDATA","USERPROFILE","HOMEDRIVE","HOMEPATH")}
            env.update(MPLBACKEND="Agg",MPLCONFIGDIR=str(stage/"mpl"),OPENBLAS_NUM_THREADS="1")
            resources.admit(cancel,extra=folder)
            update(folder,"running")
            with (folder/"terminal.log").open("wb") as log:
                with subprocess.Popen([sys.executable,"-I","-B","-u","-X","utf8","run_frozen.py"],
                        cwd=stage,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                        creationflags=resources.FLAGS) as proc:
                    resources.supervise(proc,cancel,resources.LEGACY_TIMEOUT,folder)
            result=stage/"results/E000/fresh_start_live_parity_20260921_h30_results"
            with (stage/"reports/E000_files.csv").open(encoding="utf-8-sig",newline="") as f:
                expected={x["file"]:x["sha256_S6"] for x in csv.DictReader(f)}
            actual={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in result.glob("*.csv")}
            changed=sorted(k for k in expected.keys()|actual.keys() if expected.get(k)!=actual.get(k))
            with (result/"fresh_start_summary.csv").open(encoding="utf-8-sig") as f:
                summary=next(csv.DictReader(f))
            shutil.copytree(result,folder/"results")
            with LOCK:
                if cancel.is_set():raise InterruptedError()
                update(folder,"mismatch" if changed else "completed",different=changed,
                       matched=sum(actual.get(k)==v for k,v in expected.items()),summary=summary)
            if not changed:
                import local_archive
                local_archive.notify()
    except InterruptedError:update(folder,"cancelled")
    except resources.GuardError as exc:update(folder,"failed",reason=str(exc))
    except Exception as exc:
        update(folder,"failed",reason={TimeoutError:"timeout",ValueError:"input_check_failed",
               RuntimeError:"engine_failed"}.get(type(exc),"local_io_error"))
    finally:
        with LOCK:ACTIVE.pop(folder.name,None)

def status(folder):
    data=json.loads((folder/"status.json").read_text(encoding="utf8"))
    if data["status"] in ("preparing","running") and folder.name not in ACTIVE:
        data["status"]="interrupted"
    return data

def dispatch(tool,job_id="",experiment_id="E000",request_id="",lines=30):
    if experiment_id!="E000" or tool not in TOOLS:raise ValueError()
    with LOCK:
        if tool=="run_backtest":
            if not re.fullmatch("[a-zA-Z0-9_-]{8,64}",request_id):raise ValueError()
            key=hashlib.sha256(("E000:"+request_id).encode()).hexdigest()[:32]
            folder=HOME/key
            if folder.exists():return status(folder)
            if ACTIVE:return {"error":"BUSY","active_job_id":next(iter(ACTIVE))}
            folder.mkdir(parents=True)
            event=threading.Event()
            data=update(folder,"preparing")
            ACTIVE[key]=event
            threading.Thread(target=worker,args=(folder,event),daemon=False).start()
            return data
        if not re.fullmatch("[a-f0-9]{32}",job_id):raise ValueError()
        folder=HOME/job_id
        if not (folder/"status.json").is_file():return {"error":"JOB_NOT_FOUND"}
        data=status(folder)
        if tool=="cancel_job" and data["status"] in ("preparing","running"):
            ACTIVE[job_id].set()
            return {"job_id":job_id,"status":"cancelling"}
        if tool=="get_job_output":
            if type(lines)!=int or not 1<=lines<=80:raise ValueError()
            log=folder/"terminal.log"
            data["tail"]=""
            if log.exists():
                with log.open("rb") as f:
                    f.seek(max(0,os.fstat(f.fileno()).st_size-16000))
                    tail=f.read().decode("utf8","replace")
                tail=re.sub(r"(?i)[a-z]:[\\/][^\r\n]*","[local path]",tail)
                data["tail"]="\n".join(tail.splitlines()[-lines:])[-8000:]
        return data
