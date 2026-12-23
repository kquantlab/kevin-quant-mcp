"""Fixed V114A replay. No Python, paths, flags or dates supplied by remote clients."""
import csv, io, json, os, re, subprocess, tempfile, time, uuid, zipfile
from pathlib import Path
import v5_box as box
from v5_anchor import S5, sha, require

ENGINE="V114A_R2"
WINDOW="20200102_20261009"
ROOT=box.HOME/"V114A_R2"
CACHE="momentum_rs_top5_v12_broad_discovery_results/cache"
ARCHIVE="v114a_original_complete_archive.zip"
V112="v112_original_full_engine.py"
V114="v114a_native_rebalance.py"
TOP="top5_v12_broad_discovery_liquidity250.py"
PARAM="v43_candidate_v112_treasury_frontier_results/"
PINS={
 ARCHIVE:"b220c92034ce84891403e418cf2ad2550a581b6c30fed00cec4a0570d206f5e3",
 V112:"fc60be47137cc9f3dc0a40a5a087fd868d26cdb87596067c23b471d1ec6614f8",
 V114:"9ac8d9809705510c0571ce30f2a8fb03072a267c12b9004cb71ea4acf03935bf",
 TOP:"c0be320d5ba8ce39579721c618e618a313e48f6b5d5f84f789999189496b7593",
 "frozen_original_candidate_thresholds.csv":"69113c50cbf65db4df8767746c5b26b02b9cfd8ca7187a0632b224db0fdcc70d",
 "frozen_original_day2_cutoffs.csv":"4ef4a0a5851b33b835676817b2944bf91979f74262d4b8c64d598a83d9bacf21",
 "2026-07-19.csv":"4188acff9962c9b75d84cc2efc5b71f48ff722979929105069da5bb2681093c5",
 "2026-07-25.csv":"9fa21fca5964ff16cd6567c6d09ef9baffbf8b0fc8e3000f614feab2fdf51f4d"}
WEALTH="candidate_h30_wealth.csv"
TRADES="candidate_v112_trades.csv"
TARGET="438555.2299370526"
OFF="307146.4468102716"
def encode(x):return json.dumps(x,sort_keys=True,separators=(",",":")).encode()
def read(p):
    require(p.is_file() and p.resolve()==p,"MISSING_OR_REDIRECTED_INPUT")
    return p.read_bytes()
def put(p,b):
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("xb") as f:f.write(b)
def rows(b):
    return list(csv.reader(io.StringIO(b.decode("utf-8-sig"),newline="")))
def load(dest=None):
    for n,pin in PINS.items():
        if n==TOP:src,out=S5.parent/n,"s5/"+n
        elif n.startswith("2026-"):
            out="s5/broad_discovery/snapshots/"+n
            src=S5.parent.parent/out
        else:src,out=S5/(PARAM+n if n.startswith("frozen_") else n),n
        b=read(src)
        require(sha(b)==pin,"FIXED_INPUT_CHANGED")
        if dest:put(dest/out,b)
        if n==ARCHIVE:archive=b
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        require(json.loads(z.read("manifest.json"))["source_sha256"]==PINS[V112],"WRONG_SOURCE")
        refs={n:z.read("off/"+n) for n in (WEALTH,TRADES)}
        wealth=rows(refs[WEALTH])
        require(len(wealth)==1703 and wealth[-1][wealth[0].index("total_wealth")]==OFF and len(rows(refs[TRADES]))==403,"BAD_REFERENCE")
        names=set(re.findall(rb"\[\d+/701\] (\S+)",z.read("off/run.log")))
        require(len(names)==701,"SYMBOL_COUNT")
        return refs,sorted([n.decode()+".csv" for n in names]+["QQQ.csv"])
def snapshot(folder,names,dest=None):
    hashes={}
    for n in names:
        b=read(folder/n)
        if n=="QQQ.csv":require(b.strip().splitlines()[-1][:10]==b"2026-10-16","QQQ_DATE_MISMATCH")
        hashes[n]=sha(b)
        if dest:put(dest/"s5"/CACHE/n,b)
    return hashes
def provision(folder):
    # Explicit operator action. Never select a nearby cache automatically.
    _,names=load()
    require(not (ROOT/"prices").exists(),"ALREADY_PINNED")
    ROOT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        stage=Path(temp)/"bundle"
        hashes=snapshot(folder,names,stage)
        put(stage/"hashes.json",encode(hashes))
        stage.rename(ROOT/"prices")
def inspect(dest=None):
    refs,names=load(dest)
    fp=ROOT/"prices"/"hashes.json"
    item=dict(kind="frozen_replay",windows=[WINDOW],start="2020-01-02",end="2026-10-09",
              capital=10000,exposure_pct=95,h30_pct=30,research_only=True,inputs=PINS,
              expected_files=len(names),off_reference={k:sha(v) for k,v in refs.items()},
              ready=False,verified=False,pin=None,reason="ORIGINAL_PRICE_SNAPSHOT_REQUIRED")
    if not fp.exists():return item,refs
    raw=read(fp)
    require(encode(snapshot(fp.parent/"s5"/CACHE,names,dest))==raw,"PRICE_HASH")
    image=box.image()
    item.update(image=image,price_manifest_sha256=sha(raw),adapter=sha(read(Path(__file__).resolve())))
    item.update(pin=sha(encode(item)),ready=True,verified=True,reason=None)
    return item,refs

def gate(refs,actual):
    for name in (WEALTH,TRADES):
        # Full headers, order and every field, including precision. Ignore only BOM and line endings.
        require(rows(actual[name])==rows(refs[name]),"OFF_WEALTH_MISMATCH" if name==WEALTH else "OFF_TRADES_MISMATCH")

BOOT=r"""
import os,sys,types,runpy
from pathlib import Path
root=Path('/input')
work=Path('/tmp/run')
work.mkdir()
os.chdir(work)
Path(r'C:\Users\Admin\Documents\backtest2\stock2\s5').symlink_to(root/'s5',target_is_directory=True)
for p in root.glob('frozen_*.csv'):Path(p.name).symlink_to(p)
# The daily CLI needs no plotting or network libraries. Any fallback download invalidates the run.
def deny(*args,**kwargs):
    Path('/output/download_attempt').touch()
    raise RuntimeError('OFFLINE')
for mod in ('matplotlib','matplotlib.pyplot','yfinance'):sys.modules[mod]=types.ModuleType(mod)
sys.modules['matplotlib'].pyplot=sys.modules['matplotlib.pyplot']
sys.modules['yfinance'].download=deny
wrapper=runpy.run_path(str(root/'v114a_native_rebalance.py'))
source=wrapper['patch_source']((root/'v112_original_full_engine.py').read_text(encoding='utf-8-sig'))
script=work/'_v114a_native_engine_generated.py'
script.write_text(source,encoding='utf8')
compile(source,str(script),'exec')
import hashlib
print('generated_sha256',hashlib.sha256(script.read_bytes()).hexdigest(),flush=True)
mode=sys.argv[1]
if mode=='probe':
    sys.path.insert(0,str(root/'s5'))
    import top5_v12_broad_discovery_liquidity250
    print('IMPORT_ONLY_OK')
    sys.exit(0)
assert mode in ('off','r2')
os.environ.update(V114_MODE=mode,V114_COOLDOWN='20',V114_MAX_WEIGHT='0.25',V114_REBALANCE_TARGET='0.2')
(work/'fresh_start_live_parity_20200102_h30_results').symlink_to('/output',target_is_directory=True)
sys.argv=[str(script),'--start','2020-01-02','--end','2026-10-09','--capital','10000.0','--max-exposure','0.95','--execution-mode','daily','--no-refresh-cache']
runpy.run_path(str(script),run_name='__main__')
"""

def container(mode,inputs,out,log,image,cancel):
    require(mode in ("probe","off","r2") and not cancel.is_set(),"CANCELLED")
    out.mkdir()
    name="r2-"+uuid.uuid4().hex
    args=box.docker("run","--pull=never","--rm","-i","--name",name,"--network=none",
        "--read-only","--cap-drop=ALL","--security-opt=no-new-privileges","--pids-limit=48",
        "--memory=4g","--memory-swap=4g","--cpus=1","--user=65534:65534","--log-driver=none",
        "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=256m,mode=1777","--workdir=/tmp",
        "--env=OPENBLAS_NUM_THREADS=1","--env=PYTHONHASHSEED=0",
        "--mount",f"type=bind,source={inputs},target=/input,readonly",
        "--mount",f"type=bind,source={out},target=/output","--entrypoint=python",image,"-B","-u","-",mode)
    with log.open("ab") as stream:
        stream.write(("\n"+mode+"\n").encode());stream.flush()
        with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=stream,stderr=subprocess.STDOUT) as p:
            try:
                p.stdin.write(BOOT.encode());p.stdin.close()
                until=time.monotonic()+3600
                while p.poll() is None:
                    if cancel.wait(.3):raise InterruptedError
                    require(time.monotonic()<until,"TIMEOUT")
            finally:
                if p.poll() is None:
                    p.kill()
                    subprocess.run(box.docker("rm","-f",name),capture_output=True,timeout=30)
        require(not (out/"download_attempt").exists(),"PRICE_DOWNLOAD_BLOCKED")
        require(p.returncode==0,"DOCKER_FAILED")

def run(folder,spec,cancel):
    out=folder/"output"
    out.mkdir()
    log=folder/"terminal.log"
    hashes={}
    with tempfile.TemporaryDirectory() as td:
        inputs=Path(td).resolve()
        item,refs=inspect(inputs)
        require(item["ready"] and item["pin"]==spec["sha256"],"INPUT_PIN")
        manifest=read(ROOT/"prices/hashes.json")
        require(sha(manifest)==item["price_manifest_sha256"],"PRICE_HASH")
        put(folder/"input_hashes.json",manifest)
        evidence=["terminal.log","input_hashes.json","off_hashes.json","r2_hashes.json"]
        for mode in ("off","r2"):
            if cancel.is_set():raise InterruptedError
            raw=folder/mode
            container(mode,inputs,raw,log,item["image"],cancel)
            data={p.name:read(p) for p in raw.iterdir() if p.suffix==".csv"}
            for n,b in data.items():
                require(re.fullmatch(r"[\w.-]+\.csv",n),"CSV_NAME")
                key=mode+"_"+n
                put(out/key,b)
                hashes[key]=sha(b)
            diag=mode+"_diagnostics.json"
            put(folder/diag,read(raw/"v114_diagnostics.json"))
            evidence.append(diag)
            put(folder/(mode+"_hashes.json"),encode({k:v for k,v in hashes.items() if k.startswith(mode+"_")}))
            summary=next(csv.DictReader(io.StringIO(data["fresh_start_summary.csv"].decode("utf-8-sig"))))
            require(summary["actual_start"]=="2020-01-02" and summary["actual_end"]=="2026-10-09"
                and float(summary["initial_capital"])==10000 and float(summary["max_stock_exposure_pct"])==95
                and float(summary["h30_harvest_rate_pct"])==30,"WRONG_WINDOW")
            if mode=="off":
                gate(refs,data)
                require(summary["final_wealth"]==OFF,"OFF_SUMMARY")
                with log.open("ab") as f:f.write(b"OFF PASS 1702 rows 402 trades\n")
            else:
                curve=rows(data[WEALTH])
                require(curve[-1][curve[0].index("total_wealth")]==summary["final_wealth"],"R2_RECONCILIATION")
        metrics={k:float(summary[k]) for k in ("initial_capital","final_wealth","total_return_pct","max_drawdown_pct","cagr_pct","sharpe")}
        return dict(metrics=metrics,actual=hashes,inputs=item,off_rows=1702,off_trades=402,
            off_exact=True,r2_target=TARGET,target_matched=summary["final_wealth"]==TARGET,
            evidence={n:sha(read(folder/n)) for n in evidence})

if __name__=="__main__":
    import argparse
    cli=argparse.ArgumentParser()
    cli.add_argument("--pin-original-cache",type=Path)
    opt=cli.parse_args()
    if opt.pin_original_cache:provision(opt.pin_original_cache.resolve())
    print(json.dumps(inspect()[0],indent=2))

