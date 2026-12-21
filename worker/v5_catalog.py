"""Explicit content-addressed research catalog. Only the operator can add files."""
import io, json, re, stat, zipfile
from pathlib import Path
from v5_anchor import S5,ZIP,PIN,sha,require
from v5_box import HOME
import archive_push

CAT=HOME/"catalog.json"
TEXT={".csv",".json",".md",".py",".txt"}
def index():
    require(CAT.is_file() and CAT.resolve()==CAT,"CATALOG_NOT_INSTALLED")
    return json.loads(CAT.read_text(encoding="utf8"))
def path(name):
    require(re.fullmatch(r"[a-zA-Z0-9_.-]+",name) and Path(name).suffix.lower() in TEXT|{".zip"},"BAD_NAME")
    p=S5/name
    require(p.resolve()==p and p.is_file() and p.stat().st_nlink==1 and p.stat().st_size<=150_000_000,"CATALOG_PATH")
    return p
def install(names):
    items=index() if CAT.exists() else {}
    for name in names:
        b=path(name).read_bytes()
        key=sha(name.encode()+b"\0"+b)
        if name==ZIP:require(sha(b)==PIN,"V172_PIN")
        items[key]=dict(file_id=key,name=name,sha256=sha(b),size=len(b))
    HOME.mkdir(parents=True,exist_ok=True)
    tmp=CAT.with_suffix(".new")
    tmp.write_text(json.dumps(items,sort_keys=True),encoding="utf8")
    tmp.replace(CAT)
    return len(items)
def page(data,offset):
    require(type(offset)==int and 0<=offset<=len(data),"OFFSET")
    end=offset+(10000 if isinstance(data,str) else 25)
    return dict(rows=data[offset:end],total=len(data),next_offset=end if end<len(data) else None)
def allowed(info):
    return (not info.is_dir() and info.file_size<=16000000 and not info.flag_bits&1
        and info.file_size<=max(info.compress_size,1)*300 and not stat.S_ISLNK(info.external_attr>>16)
        and len(info.filename)<240 and re.fullmatch(r"[\w./() -]+",info.filename)
        and not info.filename.startswith("/") and all(x and not x.startswith(".") for x in info.filename.split("/"))
        and Path(info.filename).suffix.lower() in TEXT
        and not re.search("secret|credential|password|token|private_key",info.filename,re.I))
def read(file_id,member="",offset=0,listing=False):
    item=index().get(file_id)
    require(item,"NOT_REGISTERED")
    p=path(item["name"])
    raw=p.read_bytes()
    require(sha(raw)==item["sha256"],"CATALOG_CHANGED")
    if p.suffix==".zip":
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            members={i.filename:i for i in z.infolist() if allowed(i)}
            require(len(z.infolist())<=10000 and len(set(z.namelist()))==len(z.namelist()),"UNSAFE_ZIP")
            if listing:return dict(**item,**page(sorted(members),offset))
            require(member in members,"BAD_MEMBER")
            with z.open(members[member]) as f:raw=f.read(16000001)
    else:require(not member and not listing,"BAD_MEMBER")
    require(len(raw)<=16000000 and b"\0" not in raw,"BAD_TEXT")
    archive_push.scan(raw)
    return dict(**item,member=member,content_sha256=sha(raw),**page(raw.decode("utf-8-sig"),offset))
def search(keyword="",offset=0):
    return page(sorted((x for x in index().values() if keyword.lower() in x["name"].lower()),key=lambda x:x["name"]),offset)
if __name__=="__main__":
    import sys
    names=sys.argv[1:] or ["v114a_native_rebalance.py","v114a_original_complete_archive.zip",
        "v114a_full_fresh_data_replay_97025078_results.zip","v172a_market_recovery_reentry.py",ZIP,
        "v144b1_deterministic_execution_fix.py","v144b1fix_daily_r2_results.zip","v147d_execution_exposure_results.zip",
        "v148_original_r2_reconstruction_attempt2_results.zip","v148_original_r2_reconstruction_attempt3_results.zip",
        "v150a_r2_economic_validity_94849573_results.zip","v151_r2_execution_causality_d59c5d38_results.zip",
        "v160_strict_pit_calibration_8008839e_results.zip","v167a_long_history_compare_c8ff749b_results.zip",
        "v168a_400k_gap_16c99642_results.zip","v169a_parameter_factor_d8ff555f_results.zip",
        "v170a_fresh_start_validation_8dbdbd83_results.zip","v171a_parameter_robustness_ca8fb2da_results.zip"]
    print("Registered",install(names))
