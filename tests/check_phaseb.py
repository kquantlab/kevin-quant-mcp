"""Read-only preflight. No strategy, scheduler, archive or database writes."""
import sys,tempfile,threading,subprocess
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import v5_r2_reconstructed as p
import v5_r2 as r
with tempfile.TemporaryDirectory() as td:
    t=Path(td).resolve()
    original=r.inspect()[0]
    cfg,refs=p.inspect(t/"in")
    assert cfg["ready"] and not cfg["original_snapshot_verified"]
    assert cfg["pin"]==p.inspect()[0]["pin"]
    assert r.inspect()[0]==original
    r.gate(refs,refs)
    for n in refs:
        try:r.gate(refs,{**refs,n:refs[n]+b"modified\n"})
        except ValueError as exc:print("blocked",exc)
        else:raise AssertionError
    saved=p.SOURCE
    try:
        p.SOURCE=t/"tampered"
        p.SOURCE.write_bytes(b"tampered")
        try:p.inspect()
        except ValueError as exc:assert str(exc)=="CANDIDATE_HASH"
        else:raise AssertionError
    finally:p.SOURCE=saved
    print("PASS pins and OFF rejection",cfg["pin"])
    r.container("probe",t/"in",t/"probe",t/"log",cfg["image"],threading.Event())
    assert "IMPORT_ONLY_OK" in (t/"log").read_text()
    script="""
import json,hashlib,pathlib,os
root=pathlib.Path('/input')
assert os.statvfs(root).f_flag & os.ST_RDONLY
assert os.getuid()==65534
a=json.loads((root/'input_hashes.json').read_bytes())
assert len(a)==702
rows=0
for n,h in a.items():
    b=(root/'s5/REPLACE'/n).read_bytes()
    assert hashlib.sha256(b).hexdigest()==h
    assert b.startswith(b'Date,open,high,low,close,volume')
    assert (b.count(b'\\n')==1)==(n=='INDV.csv')
    rows+=b.count(b'\\n')-1
assert rows==1613627
print('PASS readonly input, hashes, uid, rows',len(a),rows)
""".replace('REPLACE',r.CACHE)
    subprocess.run(r.box.docker("run","--pull=never","--rm","-i","--network=none","--read-only",
        "--cap-drop=ALL","--security-opt=no-new-privileges","--user=65534:65534","--pids-limit=48",
        "--memory=1536m","--cpus=1","--mount",f"type=bind,source={t/'in'},target=/input,readonly",
        cfg["image"]),input=script.encode(),check=True,timeout=150)
