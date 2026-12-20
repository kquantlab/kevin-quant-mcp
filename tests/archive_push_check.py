"""Offline tests. Replace the single fixed destination with a temporary bare Git repo."""
import subprocess,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"worker"))
import archive_push as p
from local_archive import git,sha,ATTR

def reject(code,fn):
    try:fn()
    except p.Blocked as exc:
        assert str(exc)==code,exc
    else:raise AssertionError("expected "+code)

with tempfile.TemporaryDirectory() as tmp:
    work=Path(tmp)/"source"
    bare=Path(tmp)/"backup.git"
    work.mkdir()
    bare.mkdir()
    git(work,"init","-q","-b","main")
    git(bare,"init","-q","--bare")
    hashes={".gitattributes":sha(ATTR)}
    (work/".gitattributes").write_bytes(ATTR)
    pushes=[]
    def local(*args):
        if args[0] not in ("ls-remote","push"):
            return git(work,*args)
        assert p.URL in args
        if args[0]=="push":
            assert args[-1].endswith(":"+p.REF) and not any(x.startswith(("+","--force")) for x in args)
            pushes.append(args[-1])
        return subprocess.check_output(["git","-c","core.hooksPath="+p.os.devnull,
                    "-c","protocol.allow=never","-c","protocol.file.allow=always",
                    *[str(bare) if x==p.URL else x for x in args]],cwd=work)
    def add(i):
        key=f"memory/note-{i:06}"
        name=key+"/note.md"
        path=work/name
        path.parent.mkdir(parents=True)
        path.write_bytes(b"test")
        hashes[name]=sha(b"test")
        git(work,"add","--",".gitattributes",name)
        git(work,"commit","-qm","Archive "+key)
        return git(work,"rev-parse","HEAD").decode().strip()
    d=dict(id=1,full_name=p.NAME,private=True,visibility="private",permissions=dict(push=True))
    def guard():p.private(d,1)
    first=add(1)
    assert p.replicate(local,first,hashes,guard)["remote_head"]==first
    p.replicate(local,first,hashes,guard)
    assert len(pushes)==1
    second=add(2)
    before=hashes.copy()
    hashes[".gitattributes"]="bad"
    reject("BYTE_MISMATCH",lambda:p.replicate(local,second,hashes,guard))
    hashes=before
    reject("SENSITIVE_CONTENT",lambda:p.scan(b"api_key=" + b"x"*32))
    reject("WRONG_REPOSITORY",lambda:p.private(d,2))
    checks=[]
    def change():
        if checks:d["visibility"]="public"
        checks.append(1)
        guard()
    reject("PRIVATE_REQUIRED",lambda:p.replicate(local,second,hashes,change))
    assert len(pushes)==1
    d["visibility"]="private"
    try:p.replicate(local,second,hashes,lambda:(_ for _ in ()).throw(TimeoutError()))
    except TimeoutError:pass
    assert len(pushes)==1
    assert p.replicate(local,second,hashes,guard)["remote_head"]==second
    assert len(pushes)==2
    assert git(bare,"rev-list","--count",p.REF).strip()==b"2"
    reject("REMOTE_DIVERGED",lambda:p.replicate(local,first,{k:v for k,v in hashes.items() if "000002" not in k},guard))
    assert len(pushes)==2
    (work/"memory/note-000001/note.md").write_bytes(b"change")
    git(work,"commit","-qam","Archive memory/note-000001")
    reject("NON_APPEND_HISTORY",lambda:p.audit(local,git(work,"rev-parse","HEAD").decode().strip(),hashes))
    print("PASS first push, no-op, incremental, public switch, wrong ID, timeout, secret, modified bytes, divergence, non-append history")
