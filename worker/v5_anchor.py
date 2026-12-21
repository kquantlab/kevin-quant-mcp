"""Pinned offline replay adapter. No caller-controlled path, code, CLI or environment."""
import csv,hashlib,io,json,os,sys,threading,subprocess,zipfile
from pathlib import Path
import resources,s6_reader

ZIP="v172a_market_recovery_reentry_f5bd7056_results.zip"
PIN="5c48b6d219bfccde22213563c4aa7fe7fb7e81f5da0050502cd179f692ff9cc1"
WINDOWS=("anchor","20240102","20250102","20260921")
ENGINE="V172A_A_BASE"
S5=Path.home()/"Documents/backtest2/stock2/s5/liquidity250_tests"
def sha(b):return hashlib.sha256(b).hexdigest()
def require(ok,msg):
    if not ok:raise ValueError(msg)
def archive():
    data=(S5/ZIP).read_bytes()
    require(sha(data)==PIN,"ARCHIVE_PIN")
    return zipfile.ZipFile(io.BytesIO(data))
def base(w):
    require(w in WINDOWS,"WINDOW")
    return f"experiments/{w}/runs/A_BASE/"
def stage(dest,z):
    root=s6_reader.DB.parents[1]
    idx=json.loads(z.read("input_hashes.json"))
    require(len(idx["snapshot"])==705 and len(idx["parameters"])==7,"INPUT_COUNT")
    for rel,key in idx["snapshot"].items():
        p=root/("data" if "/" in rel else "baseline/V112_H30")/rel
        require(p.resolve()==p and p.is_relative_to(root),"PATH")
        raw=p.read_bytes()
        require(sha(raw)==key,"INPUT_PIN")
        target=dest/"s5"/rel
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(raw)
    (dest/"parameters").mkdir()
    for name,key in idx["parameters"].items():
        raw=z.read("parameters/"+name)
        require(sha(raw)==key,"PARAMETER_PIN")
        (dest/"parameters"/name).write_bytes(raw)
def compare(z,w,out):
    prefix=base(w)
    expected={n[len(prefix):]:sha(z.read(n)) for n in z.namelist() if n.startswith(prefix) and n.endswith(".csv")}
    actual={p.name:sha(p.read_bytes()) for p in out.glob("*.csv")}
    diff=[n for n in sorted(expected.keys()|actual.keys()) if expected.get(n)!=actual.get(n)]
    ctx=json.loads((out/"recovery_native_context.json").read_bytes())
    old=json.loads(z.read(prefix+"recovery_native_context.json"))
    checks={k:ctx[k]==old[k] for k in ("requested","loaded","cache_hashes","cache_errors","network_attempts")}
    require(not ctx["network_attempts"],"NETWORK")
    with (out/"fresh_start_summary.csv").open(encoding="utf-8-sig",newline="") as f:
        row=next(csv.DictReader(f))
    metrics={k:float(row[k]) for k in ("initial_capital","final_wealth","total_return_pct","max_drawdown_pct","sharpe","cagr_pct")}
    return dict(window=w,metrics=metrics,archive=PIN,checks=checks,expected=expected,actual=actual,different=diff,
                identical=not diff and all(checks.values()),engine=sha(z.read(prefix+"engine.py")),relocated=sha((out/"engine.py").read_bytes()))
def run(dest,w,cancel):
    dest=dest.resolve()
    out=dest/"output"
    out.mkdir()
    with archive() as z:
        prefix=base(w)
        stage(dest,z)
        src=z.read(prefix+"engine.py").decode("utf-8-sig").replace("\r\n","\n").replace("\r","\n").splitlines(True)
        for i,k,p in [(50,"S5_IMPORT_DIR",dest/"s5"),(61,"SCRIPT_DIR",out)]:
            require(src[i].startswith(k+" = Path("),"RELOCATION")
            src[i]=f"{k} = Path({str(p)!r})\n"
        script=out/"engine.py"
        script.write_bytes("".join(src).encode())
        args=json.loads(z.read(prefix+"command.json"))[3:]
        for k in ("--candidate-thresholds","--day2-cutoffs","--universe-json"):
            i=args.index(k)+1
            args[i]=str(dest/"parameters"/Path(args[i]).name)
        env={k:v for k,v in os.environ.items() if k.upper() in ("PATH","SYSTEMROOT","TEMP","TMP","APPDATA","LOCALAPPDATA","USERPROFILE","WINDIR")}
        ori=json.loads(z.read(prefix+"research_environment.json"))
        env.update({k:v for k,v in ori.items() if k.startswith(("V114_","V150_","V151_"))})
        env.update(REC_RUN_DIR=str(out),REC_UNIVERSE_JSON=str(dest/"parameters/new_loading_scope.json"),
                   MPLBACKEND="Agg",MPLCONFIGDIR=str(dest/"mpl"),OPENBLAS_NUM_THREADS="1",PYTHONIOENCODING="utf-8")
        resources.admit(cancel,extra=dest)
        with (dest/"terminal.log").open("xb") as log:
            proc=subprocess.Popen([sys.executable,"-B",str(script),*args],cwd=dest/"s5",env=env,stdout=log,stderr=subprocess.STDOUT,creationflags=resources.FLAGS)
            resources.supervise(proc,cancel,3600,dest)
        result=compare(z,w,out)
        (dest/"parity.json").write_text(json.dumps(result,indent=2))
        return result

if __name__=="__main__":
    for w in WINDOWS:
        folder=Path(sys.argv[1])/w
        folder.mkdir(parents=True)
        print("START",w,flush=True)
        result=run(folder,w,threading.Event())
        print(w,result["metrics"],result["different"],result["checks"],flush=True)
