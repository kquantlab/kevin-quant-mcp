"""Owner-only CLI. No remote, credentials or arbitrary paths accepted by MCP."""
import argparse,json,re,subprocess,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import lab

def export(eid,rev,dest):
    row=lab.dispatch("lab_report",experiment_id=eid,revision=rev)
    if rev<1 or row.get("state")!="completed":raise ValueError("missing completed revision")
    payload={k:row[k] for k in ("experiment_id","revision","spec","git_sha","metrics","delta","stats")}
    (dest/"summary.json").write_text(json.dumps(payload,indent=2,allow_nan=False),encoding="utf8")
    lab.git(dest,"init","-q","-b","main")
    lab.git(dest,"add","--","summary.json")
    lab.git(dest,"commit","-qm",f"Research summary {eid} r{rev}")
    return f"HEAD:refs/heads/lab/{eid}/r{rev}"

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("experiment")
    ap.add_argument("revision",type=int)
    ap.add_argument("--private-repo",required=True)
    ap.add_argument("--approve-summary",action="store_true",required=True)
    args=ap.parse_args()
    repo=args.private_repo
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*/[a-zA-Z0-9][a-zA-Z0-9_.-]*",repo):raise ValueError()
    meta=json.loads(subprocess.check_output(["gh","api","--hostname","github.com","repos/"+repo],timeout=20))
    if not meta["private"] or meta["full_name"].lower()!=repo.lower():raise ValueError("private repository required")
    with tempfile.TemporaryDirectory() as d:
        ref=export(args.experiment,args.revision,Path(d))
        subprocess.run(["git","-c","core.hooksPath=NUL","push","https://github.com/"+repo+".git",ref],
                       cwd=d,check=True,timeout=90)

