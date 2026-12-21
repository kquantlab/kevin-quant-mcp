"""Local operator only. Register existing, verified replay results without re-execution."""
from pathlib import Path
import json,sys,time,shutil
import autonomous as lab
import v5_anchor as anchor
from v5_anchor import sha,require

def ingest(root):
    lab.setup()
    with anchor.archive() as z,lab.database(True) as c:
        for w in anchor.WINDOWS:
            src=root/w
            p=src/"output"
            check=anchor.compare(z,w,p)
            require(check["identical"] and len(check["actual"])==26,"PARITY_FAILED")
            require(check==json.loads((src/"parity.json").read_bytes()),"PARITY_FILE")
            eid="R_BASE_"+w.upper()
            key=sha(("control_"+anchor.PIN+w).encode())[:32]
            draft=dict(experiment_id=eid,engine=anchor.ENGINE,window=w,hypothesis="Frozen V172A A_BASE parity only",parameters={})
            lab.add(c,"draft",eid,draft)
            spec=dict(**draft,revision=0,sha256=anchor.PIN,image=None,inputs=anchor.PIN)
            folder=lab.job_dir(key)
            (folder/"output").mkdir(exist_ok=True,parents=True)
            def save(path,raw):
                if path.exists():require(path.read_bytes()==raw,"NO_OVERWRITE")
                else:
                    with path.open("xb") as f:f.write(raw)
            for n,digest in check["actual"].items():
                raw=(p/n).read_bytes()
                require(sha(raw)==digest,"ARTIFACT_HASH")
                save(folder/"output"/n,raw)
            save(folder/"terminal.log",(src/"terminal.log").read_bytes())
            save(folder/"result.json",lab.encode(check))
            row=dict(status="completed",spec=spec,metrics=check["metrics"],created=int((src/"parity.json").stat().st_mtime),
                     result_sha256=sha(lab.encode(check)))
            c.execute("INSERT OR IGNORE INTO runs VALUES(?,?,?,?)",(key,sha(lab.encode(spec)),row["created"],lab.dump(row)))
            require(lab.getrun(c,key)==row,"EXISTING_RUN")
            lab.files(c,key,row)
            print(eid,key,check["metrics"]["final_wealth"])
if __name__=="__main__":
    ingest(Path(sys.argv[1]).resolve())
