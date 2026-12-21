"""V5.0 Windows worker. Read-only research and separately approved note append."""
import argparse
import logging
from logging.handlers import RotatingFileHandler

log=logging.getLogger("quant.worker")


def start_logging():
    folder=Path(os.getenv("LOCALAPPDATA",Path.home()))/"KevinQuantV23"/"diagnostics"
    folder.mkdir(parents=True,exist_ok=True)
    handler=RotatingFileHandler(folder/"runtime.log",maxBytes=2000000,backupCount=4,encoding="utf8")
    formatter=logging.Formatter("%(asctime)sZ pid=%(process)d %(message)s")
    formatter.converter=time.gmtime
    handler.setFormatter(formatter)
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.info("starting Worker 5.0")

import json
import os
import re
import time
import urllib.request
import urllib.error
import zipfile
from pathlib import Path

# Worker.ps1 uses python -I, which omits the script directory.
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import s6_reader
import research_memory
import project_files
import backtest_jobs, lab
import report_reader as rr
import local_archive, autonomous

DEFAULT_ROOT=Path.home()/"Documents"/"backtest2"/"stock2"/"s5"/"liquidity250_tests"
NAME=re.compile(r"v(?:16[789]|17[012])a_[a-zA-Z0-9_]+(?:\.py|_results\.zip)")
LIMIT=16_000_000


def catalog(root):
    root=root.resolve(strict=True)
    return {p.name:p for p in sorted(root.glob("v*"),reverse=True)
            if NAME.fullmatch(p.name) and not p.is_symlink() and p.is_file()
            and p.resolve().parent==root and p.stat().st_nlink==1}


def page(text,offset):
    end=offset+12000
    return {"text":text[offset:end],"next_offset":end if end<len(text) else None}


def read(stream):
    data=stream.read(LIMIT+1)
    if len(data)>LIMIT:
        raise ValueError("Oversized")
    return data.decode("utf-8-sig")


def execute(root,tool,args,*,note_grant=False,grant=None):
    if tool in autonomous.READ|autonomous.WRITE:return autonomous.dispatch(tool,args,grant)
    if tool in lab.READ|lab.WRITE:
        if grant!="research.lab":raise ValueError("Consent required")
        return lab.dispatch(tool,**args)
    if tool in project_files.TOOLS and grant=="research.files":
        if tool=="list_directory" and args.get("project","stock")=="stock" and re.fullmatch(r"results/E[0-9]{3,6}",args.get("path","")) and args["path"]!="results/E000":
            return rr.guard(lambda:rr.directory(root,args),args)
        return project_files.dispatch(root,tool,**args)
    if tool in backtest_jobs.TOOLS and grant=="research.backtest":
        return backtest_jobs.dispatch(tool,**args)
    if tool in project_files.TOOLS or tool in backtest_jobs.TOOLS:
        raise ValueError("Permission denied")
    if tool in (research_memory.READ,research_memory.SAVE):
        return research_memory.dispatch(tool,args,note_grant,lab_access=grant=="research.lab")
    if tool in s6_reader.TOOLS:
        data=s6_reader.read(tool,args,include_lab=grant=="research.lab")
        if tool=="system_status":
            data["archive"]=local_archive.status()
            try:data["autonomous"]=autonomous.status()
            except Exception:data["autonomous"]={"status":"unavailable"}
        return data
    if tool=="read_script":
        if type(args.get("offset",0))!=int or not 0<=args.get("offset",0)<=LIMIT:
            return rr.failure(rr.Fault("INVALID_REQUEST"),{})
        name=args.get("filename")
        if not isinstance(name,str) or not NAME.fullmatch(name) or not name.endswith(".py"):
            import stop_audit
            return rr.guard(lambda:stop_audit.script(name,args.get("offset",0),grant),{})
    files=catalog(root)
    offset=args.get("offset",0)
    if type(offset) is not int or not 0<=offset<=LIMIT:
        raise ValueError("Offset")
    if tool=="list_research" and args.keys()<={"prefix"}:
        return {"files":[n for n in files if n.startswith(args.get("prefix","v").lower())]}
    if tool=="read_script" and args.keys()<={"filename","offset"}:
        path=files.get(args["filename"])
        if path is None:return rr.failure(rr.Fault("ARTIFACT_MISSING"),{})
        if path.suffix==".py":
            with path.open("rb") as f:
                return page(read(f),offset)
    if tool=="inspect_results" and args.keys()<={"archive","member","offset"}:
        path=files[args["archive"]]
        if path.suffix!=".zip":
            raise ValueError("Archive")
        member=args.get("member","")
        with zipfile.ZipFile(path) as z:
            names=[n for n in z.namelist() if n.lower().endswith((".json",".csv",".md"))
                   and not n.startswith("/") and ".." not in n.split("/") and "\\" not in n and ":" not in n]
            if not member:
                return page("\n".join(sorted(names,key=lambda n:(n.count("/"),n))),offset)
            if member in names and z.getinfo(member).file_size<=LIMIT:
                with z.open(member) as f:
                    return page(read(f),offset)
    raise ValueError("Not permitted")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def connect(base,key):
    if not re.fullmatch(r"https://[a-z0-9-]+\.vercel\.app",base) or not re.fullmatch("[0-9a-f]{64}",key):
        raise ValueError("Check the production Vercel URL and Worker secret")
    opener=urllib.request.build_opener(NoRedirect())
    def post(action,data=None):
        req=urllib.request.Request(base+"/worker/"+action,json.dumps(data,ensure_ascii=False).encode(),
                                   {"X-Worker-Key":key,"Content-Type":"application/json"})
        try:
            with opener.open(req,timeout=75 if action=="verify" else 18) as res:
                return json.loads(res.read(200000))
        except urllib.error.HTTPError as exc:
            try:
                error=json.loads(exc.read(1024)).get("error","")
            except (ValueError,AttributeError):
                error=""
            if isinstance(error,str) and re.fullmatch(r"redis_[a-z_0-9]{1,32}|unauthorized",error):
                exc.msg=error
            else:
                exc.msg="Check Vercel runtime logs"
            raise
    return post


def once(root,post):
    job=post("poll")
    if not job or job["until"]<=time.time():
        return False
    trace=job.get("trace_id","legacy")
    log.info("received tool=%s trace_id=%s",job["tool"],trace)
    try:
        result=execute(root,job["tool"],job["args"],note_grant=job.get("note_grant",False),grant=job.get("grant"))
        json.dumps(result,allow_nan=False)
        reply={"id":job["id"],"ok":True,"data":result}
    except Exception as exc:
        error=rr.failure(exc,job["args"])
        reply={"id":job["id"],"ok":True,"data":error}
    post("result",reply)
    err=reply["data"].get("error")
    log.info("returned tool=%s trace_id=%s status=%s error_trace=%s",job["tool"],trace,
             err.get("code") if isinstance(err,dict) else ("rejected" if err else "ok"),
             err.get("trace_id") if isinstance(err,dict) else "-")
    return True


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("mode",choices=["run","backup-on","backup-off","verify","pair","diagnose","revoke","check"])
    mode=parser.parse_args().mode
    root=DEFAULT_ROOT
    if mode in {"backup-on","backup-off"}:
        local_archive.archive_push.configure(mode=="backup-on")
        print("Backup preference saved. Restart the Worker to reconcile.")
        return
    if mode=="check":
        print("Eligible files:",len(catalog(root)) if root.is_dir() else 0)
        print("Local stock DB:",s6_reader.DB)
        print("S6:",s6_reader.read("system_status",{}))
        return
    post=connect(os.environ["KEVIN_URL"],os.environ.pop("KEVIN_SECRET"))
    if mode=="verify":
        failed=False
        for tool in ("system_status","lab_capabilities","budget_status","resource_status",
                     "queue_status","lab_history","get_research_memory","lab_validate","lab_trace_trade","read_script","read_wrapper","verify_engine","search_research_files"):
            result=post("verify",tool)
            print(tool,json.dumps(result),flush=True)
            if result.get("ok") and any(v is False for v in result["summary"].values() if tool in
                    ("lab_trace_trade","read_script","read_wrapper","lab_validate","verify_engine","search_research_files")):
                failed=True
            if not result.get("ok"):
                failed=True
                if result["error"]["code"] in {"WORKER_TIMEOUT","SESSION_ENDED"}:break
        return int(failed)
    if mode=="diagnose":
        print("Worker authentication and Redis roundtrip:",post("diagnose")["storage"])
        return
    if mode=="pair":
        pin=post("pair")["pin"]
        print("One-time approval code (15 minutes). Only enter on your own Vercel site:")
        print(pin)
        return
    if mode=="revoke":
        print("Revoked:",post("revoke")["revoked"])
        return
    print("V5.0 Worker running (notes require separate consent); Ctrl+C stops polling.",flush=True)
    stop=Path(os.environ["KEVIN_STOP"])
    start_logging()
    autonomous.setup()
    local_archive.start(allow_backup=True)
    delay=12
    while not stop.exists():
        try:
            worked=once(root,post)
            delay=12
            time.sleep(0.3 if worked else delay)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            log.exception("poll/result failed")
            delay=min(delay*2,60)
            print("Retry in",delay,"seconds. Status:",getattr(exc,"code","network/configuration"),flush=True)
            for _ in range(delay):
                if stop.exists():
                    break
                time.sleep(1)


if __name__=="__main__":
    try:
        raise SystemExit(main())
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"HTTP {exc.code}: {exc.reason}") from None
