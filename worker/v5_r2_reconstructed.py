"""Phase B proxy only. Never install or resolve data in the original replay directory."""
import csv,io,re,tempfile,subprocess
from pathlib import Path
import v5_r2 as frozen
from v5_r2 import read,put,require,sha,encode,box,WINDOW,WEALTH,TRADES,OFF,TARGET,rows

ENGINE="V114A_R2_RECONSTRUCTED"
ROOT=box.HOME/ENGINE
SOURCE=ROOT/"PhaseB_UNVERIFIED.parquet"
PIN="612184fece4d8c185b91e71922e45e32101f7c0900fa56619d0bc215b99cf7b6"
EXPECTED_ROWS=1613627
FIELDS=["open","high","low","close","volume"]

def stage(blob,names,dest):
    import pyarrow.parquet as pq
    source=pq.ParquetFile(io.BytesIO(blob))
    require(source.num_row_groups==701 and source.metadata.num_rows==EXPECTED_ROWS,"CANDIDATE_SHAPE")
    remaining=set(names)
    hashes={}
    for i in range(source.num_row_groups):
        frame=source.read_row_group(i).to_pandas()
        n=frame.symbol.iloc[0]+".csv"
        require(n in remaining and frame.symbol.eq(n[:-4]).all(),"CANDIDATE_SYMBOL")
        require(frame.date.is_monotonic_increasing and frame.date.is_unique and
                frame.date.iloc[0]>="2015-01-02" and frame.date.iloc[-1]<="2026-10-09","CANDIDATE_DATE")
        remaining.remove(n)
        raw=frame.set_index("date")[FIELDS].to_csv(index_label="Date",lineterminator="\n").encode()
        put(dest/"s5"/frozen.CACHE/n,raw)
        hashes[n]=sha(raw)
    require(remaining=={"INDV.csv"},"CANDIDATE_COVERAGE")
    # Header only: no invented bars, no subsequent November bar and no network fallback.
    empty=b"Date,open,high,low,close,volume\n"
    put(dest/"s5"/frozen.CACHE/"INDV.csv",empty)
    hashes["INDV.csv"]=sha(empty)
    return encode(hashes)

def inspect(dest=None):
    refs,names=frozen.load(dest)
    info=dict(kind="reconstructed_replay",windows=[WINDOW],start="2020-01-02",end="2026-10-09",
              capital=10000,exposure_pct=95,h30_pct=30,research_only=True,
              original_snapshot_verified=False,data_source="Phase B UNVERIFIED",source_sha256=PIN,
              populated_symbols=701,empty_symbols=["INDV"],rows=EXPECTED_ROWS,top5_residual_rows=120,
              off_gate="exact ordered CSV fields",off_days=1702,off_trades=402,
              off_reference={k:sha(v) for k,v in refs.items()},inputs=frozen.PINS,
              off_validation="NOT_RUN_BY_INSPECTION",network="none",revision=0)
    if not SOURCE.is_file():
        return dict(**info,ready=False,verified=False,pin=None,reason="CANDIDATE_MISSING"),refs
    blob=read(SOURCE)
    require(sha(blob)==PIN,"CANDIDATE_HASH")
    image=box.image()
    try:
        found=subprocess.run(box.docker("image","inspect","--format","{{.Id}}",image),
                             capture_output=True,timeout=6,check=True).stdout.decode().strip()
        require(found==image,"IMAGE_CHANGED")
    except (OSError,subprocess.SubprocessError):
        return dict(**info,ready=False,verified=False,pin=None,reason="DOCKER_OR_IMAGE_UNAVAILABLE"),refs
    info.update(image=image,adapter=sha(read(Path(__file__).resolve())),
                frozen_adapter=sha(read(Path(frozen.__file__).resolve())))
    pin=sha(encode(info))
    if dest:
        manifest=stage(blob,names,dest)
        put(dest/"input_hashes.json",manifest)
        info["price_manifest_sha256"]=sha(manifest)
    return dict(**info,pin=pin,ready=True,verified=True,verification_scope="pinned inputs only"),refs

def run(folder,spec,cancel):
    require(spec["engine"]==ENGINE and spec["window"]==WINDOW and spec["revision"]==0 and not spec["parameters"],"FROZEN")
    if cancel.is_set():raise InterruptedError
    log=folder/"terminal.log"
    put(log,b"Phase B reconstructed; original snapshot unverified. Strict OFF gate before R2.\n")
    hashes={}
    with tempfile.TemporaryDirectory(prefix="phaseB_") as td:
        inputs=Path(td).resolve()
        info,refs=inspect(inputs)
        require(info["ready"] and spec["sha256"]==info["pin"] and spec["image"]==info["image"],"INPUT_PIN")
        put(folder/"input_hashes.json",read(inputs/"input_hashes.json"))
        evidence=["terminal.log","input_hashes.json"]
        for mode in ("off","r2"):
            if cancel.is_set():raise InterruptedError
            raw=folder/mode
            frozen.container(mode,inputs,raw,log,info["image"],cancel)
            data={p.name:read(p) for p in raw.iterdir() if p.suffix==".csv"}
            for n,b in data.items():
                require(re.fullmatch(r"[\w.-]+\.csv",n),"CSV_NAME")
                key=mode+"_"+n
                put(folder/"output"/key,b)
                hashes[key]=sha(b)
            diag=mode+"_diagnostics.json"
            put(folder/diag,read(raw/"v114_diagnostics.json"))
            put(folder/(mode+"_hashes.json"),encode({n:v for n,v in hashes.items() if n.startswith(mode+"_")}))
            evidence.extend([diag,mode+"_hashes.json"])
            summary=next(csv.DictReader(io.StringIO(data["fresh_start_summary.csv"].decode("utf-8-sig"))))
            require(summary["actual_start"]=="2020-01-02" and summary["actual_end"]=="2026-10-09"
                and float(summary["initial_capital"])==10000 and float(summary["max_stock_exposure_pct"])==95
                and float(summary["h30_harvest_rate_pct"])==30,"WRONG_WINDOW")
            if mode=="off":
                try:
                    frozen.gate(refs,data)
                    require(summary["final_wealth"]==OFF,"OFF_SUMMARY")
                except (ValueError,KeyError):
                    with log.open("ab") as f:f.write(b"OFF mismatch; R2 blocked\n")
                    raise
                with log.open("ab") as f:f.write(b"OFF PASS 1702 rows 402 trades\n")
            else:
                curve=rows(data[WEALTH])
                require(curve[-1][curve[0].index("total_wealth")]==summary["final_wealth"],"R2_RECONCILIATION")
        metrics={k:float(summary[k]) for k in ("initial_capital","final_wealth","total_return_pct","max_drawdown_pct","cagr_pct","sharpe")}
        return dict(metrics=metrics,actual=hashes,inputs=info,off_rows=1702,off_trades=402,
                    off_exact=True,r2_target=TARGET,target_matched=summary["final_wealth"]==TARGET,
                    evidence={n:sha(read(folder/n)) for n in evidence})
