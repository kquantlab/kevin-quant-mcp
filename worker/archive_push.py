"""Private, fast-forward-only GitHub replication for the local archive."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import urllib.request
import zipfile

NAME = "kquantlab/kevin-quant-stock"
URL = "https://github.com/" + NAME + ".git"
REF = "refs/heads/research-archive"
CONFIG = Path(os.getenv("LOCALAPPDATA",Path.home()))/"KevinQuantV23"/"archive-private.json"
SECRET = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----|gh[pousr]_[\w]{25,}|github_pat_[\w]{30,}|"
                    rb"sk-[\w-]{25,}|AKIA[A-Z0-9]{16}|(?:ibkr|account)[ _-]*(?:id|number)?[\"': =,]+[UDF]\d{6,}|"
                    rb"(?:password|api[_-]?key|worker_secret|access_token|authorization|redis_rest_token)"
                    rb"""["']?\s*[:=]\s*["']?(?:bearer\s+)?[A-Za-z0-9_./+=-]{8,}""",re.I)


class Blocked(Exception):
    pass


def require(ok,code):
    if not ok:
        raise Blocked(code)


def scan(data):
    require(not SECRET.search(data),"SENSITIVE_CONTENT")


def run(folder,*args,objects=None,stdin=None):
    # An isolated bare repository prevents hooks, URL rewrites and extra refspecs
    # from the working copy. Only the OS credential helper is enabled.
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(("GIT_","KEVIN_","GCM_"))}
    env.update(GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM="1",GIT_TERMINAL_PROMPT="0",
               GIT_NO_REPLACE_OBJECTS="1",GCM_INTERACTIVE="never",GIT_ALLOW_PROTOCOL="https")
    if objects:
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"]=str(objects)
    p=subprocess.run(["git","-c","credential.helper=manager","-c","http.followRedirects=false",
                      "-c","core.hooksPath="+os.devnull,*args],cwd=folder,env=env,input=stdin,
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180)
    require(p.returncode==0,"GIT_"+args[0].upper().replace("-","_")+"_FAILED")
    return p.stdout


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None


def metadata(folder):
    creds=run(folder,"credential","fill",stdin=("url="+URL+"\n\n").encode())
    token=dict(x.split(b"=",1) for x in creds.splitlines() if b"=" in x)[b"password"].decode()
    request=urllib.request.Request("https://api.github.com/repos/"+NAME,
            headers={"Authorization":"Bearer "+token,"Cache-Control":"no-cache","User-Agent":"KevinArchive"})
    with urllib.request.build_opener(NoRedirect).open(request,timeout=20) as response:
        return json.load(response)


def private(data,repo_id):
    require(type(repo_id) is int and data.get("id")==repo_id and data.get("full_name")==NAME,"WRONG_REPOSITORY")
    require(data.get("private") is True and data.get("visibility")=="private","PRIVATE_REQUIRED")
    require(data.get("permissions",{}).get("push") is True and not data.get("archived"),"PUSH_DENIED")


def configure(enable):
    if not enable:
        CONFIG.write_text('{"enabled":false}',encoding="utf8")
        return
    with tempfile.TemporaryDirectory() as tmp:
        data=metadata(tmp)
        private(data,data.get("id"))
    CONFIG.parent.mkdir(parents=True,exist_ok=True)
    CONFIG.write_text(json.dumps(dict(enabled=True,id=data["id"],repository=NAME)),encoding="utf8")


def configured():
    if CONFIG.exists():
        config=json.loads(CONFIG.read_text(encoding="utf8"))
        if config.get("enabled") is True:
            require(config["repository"]==NAME and type(config["id"]) is int,"CONFIG_INVALID")
            return config["id"]
    return None


def audit(git,head,expected):
    # Every commit must only add files. A deleted secret in an ancestor must
    # never be sent even when the tip looks safe.
    require(re.fullmatch("[0-9a-f]{40}",head),"BAD_HEAD")
    history=git("log","--no-renames","--root","--name-status","--format=commit:%P%n%B",head)
    scan(history)
    seen=set()
    for line in history.decode().splitlines():
        if not line:continue
        if line.startswith("commit:"):
            require(len(line[7:].split())<=1,"MERGE_HISTORY")
        elif line.startswith("Archive "):
            require(re.fullmatch(r"Archive (?:E\d+/r\d+(?: [0-9a-f]{10})?|memory/note-\d+|replays/[0-9a-f]{32}|v5/[0-9a-f]{32}|v5-note/[a-f0-9]{64})",line),"BAD_SUBJECT")
        else:
            require(line.startswith("A\t") and line[2:] not in seen,"NON_APPEND_HISTORY")
            seen.add(line[2:])
    require(seen==set(expected),"UNEXPECTED_FILE")
    tree=git("ls-tree","-r",head).splitlines()
    require(len(tree)==len(expected) and all(x.startswith(b"100644 blob ") for x in tree),"UNSAFE_TREE")
    with zipfile.ZipFile(io.BytesIO(git("archive","--format=zip",head))) as z:
        require({x.filename for x in z.infolist() if not x.is_dir()}==seen,"TREE_MISMATCH")
        for name,digest in expected.items():
            data=z.read(name)
            require(hashlib.sha256(data).hexdigest()==digest,"BYTE_MISMATCH")
            scan(data)


def replicate(git,head,expected,guard):
    audit(git,head,expected)
    def remote():
        lines=git("ls-remote","--heads",URL,REF).splitlines()
        if not lines:return None
        require(len(lines)==1 and lines[0].split()[1]==REF.encode(),"REMOTE_REF")
        return lines[0].split()[0].decode()
    guard()
    old=remote()
    if old!=head:
        if old:
            require(old.encode() in git("rev-list",head).splitlines(),"REMOTE_DIVERGED")
        guard()
        git("push","--no-follow-tags",URL,head+":"+REF)
        require(remote()==head,"REMOTE_MISMATCH")
    guard()
    return dict(remote_head=head,branch="research-archive",verified_private=True)


def publish(dest,head,expected,repo_id):
    with tempfile.TemporaryDirectory() as tmp:
        run(tmp,"init","--bare","-q")
        def git(*args):
            return run(tmp,*args,objects=dest/".git"/"objects")
        def guard():
            require(configured()==repo_id,"DISABLED")
            private(metadata(tmp),repo_id)
        return replicate(git,head,expected,guard)
