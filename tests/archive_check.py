"""No backtests, remote, or changes to the real archive. Disposable, offline Git."""
from pathlib import Path
import sys, tempfile, json, hashlib, os
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import local_archive as a
import zipfile,io
root=a.s6_reader.DB.parents[1]
with tempfile.TemporaryDirectory() as tmp:
    dest=Path(tmp).resolve()
    source=a.snapshot
    def project(_,jobs):
        yield from source(root,jobs)
    a.snapshot=project
    first=a.sync(dest,a.backtest_jobs.HOME)
    print(first,flush=True)
    d=dest/"research-archive"
    assert (d/"E000/r001/manifest.json").exists()
    assert a.sync(dest,a.backtest_jobs.HOME)["new_commits"]==0
    assert not a.git(d,"remote")
    assert not a.git(d,"status","--porcelain")
    a.git(d,"fsck","--full")
    packed=zipfile.ZipFile(io.BytesIO(a.git(d,"archive","--format=zip","HEAD")))
    for path in d.glob("*/*/manifest.json"):
        for name,h in json.loads(path.read_bytes())["sha256"].items():
            assert a.sha(packed.read((path.parent/name).relative_to(d).as_posix()))==h
    changed=d/"E000/r001/manifest.json"
    changed.write_bytes(b"changed")
    try:a.sync(dest,a.backtest_jobs.HOME)
    except ValueError:pass
    else:raise AssertionError("tamper not rejected")
    assert changed.read_bytes()==b"changed"
    print("PASS byte verification, idempotency, integrity, no remote, tamper refusal")
