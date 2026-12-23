"""Run model-authored Python only in a pinned, disposable Linux sandbox.
No host output mount. Never fall back to executing Python on Windows.
"""
import json, os, re, subprocess, threading, time, uuid
from pathlib import Path
import resources
from v5_anchor import require

HOME=Path(os.environ["LOCALAPPDATA"])/"KevinQuantV5"
DOCKER=Path(r"C:\Program Files\Docker\Docker\resources\bin\docker.exe")
PIN=HOME/"sandbox.id"
CHECK="""import sys,ast,json,importlib.util
src=sys.stdin.read()
t=ast.parse(src)
compile(t,'experiment.py','exec')
imports=sorted({name for node in ast.walk(t) for name in
    ([v.name.split('.')[0] for v in node.names] if isinstance(node,ast.Import) else
     [(node.module or '').split('.')[0]] if isinstance(node,ast.ImportFrom) else [])})
missing=[m for m in imports if not m or importlib.util.find_spec(m) is None]
print(json.dumps(dict(imports=imports,missing=missing,valid=not missing)))
"""
def docker(*args):
    return [str(DOCKER),"--context","desktop-linux",*args]

def image():
    require(PIN.is_file() and PIN.resolve()==PIN,"BOX_NOT_INSTALLED")
    key=PIN.read_text().strip()
    require(re.fullmatch("sha256:[a-f0-9]{64}",key),"BOX_PIN")
    return key

def execute(source,cancel,folder=None,plan=None,limit=900,log=None,expected=None,artifacts=False):
    cap=16000000 if artifacts else 1048576
    key=image()
    require(not expected or key==expected,"BOX_CHANGED")
    name="kql-"+uuid.uuid4().hex
    args=docker("run","--pull=never","--rm","-i","--name",name,"--network=none","--ipc=private",
                "--read-only","--cap-drop=ALL","--security-opt=no-new-privileges","--pids-limit=48",
                "--memory=1536m","--memory-swap=1536m","--cpus=1","--user=65534:65534",
                "--log-driver=none","--ulimit=nofile=128:128","--ulimit=core=0:0","--ulimit=cpu=900:901",
                "--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=128m,mode=1777","--workdir=/tmp",
                "--env=OPENBLAS_NUM_THREADS=1","--env=HOME=/tmp","--entrypoint=python")
    if folder is not None:
        require(folder.resolve()==folder and "," not in str(folder),"BOX_PATH")
        args+=["--mount",f"type=bind,source={folder},target=/research,readonly",
               "--env=PLAN="+json.dumps(plan,separators=(",",":"))]
    args+=[key,"-I","-B","-"] if folder else [key,"-I","-B","-c",CHECK]
    env={k:v for k,v in os.environ.items() if k.upper() in
         ("SYSTEMROOT","WINDIR","TEMP","TMP","USERPROFILE","LOCALAPPDATA","APPDATA","HOMEDRIVE","HOMEPATH","PATH")}
    proc=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          env=env,creationflags=resources.FLAGS)
    buf=bytearray()
    def drain():
        while len(buf)<=cap:
            part=proc.stdout.read1(8192)
            if not part:return
            buf.extend(part)
    reader=threading.Thread(target=drain,daemon=True)
    reader.start()
    def feed():
        try:
            with proc.stdin as stream:stream.write(source.encode())
        except OSError:pass
    threading.Thread(target=feed,daemon=True).start()
    deadline=time.monotonic()+limit
    tick=0
    try:
        while proc.poll() is None:
            if cancel.wait(.15) or resources.stopping():raise InterruptedError
            if time.monotonic()>=deadline:raise TimeoutError
            require(len(buf)<=cap,"OUTPUT_LIMIT")
            if time.monotonic()>tick:
                require(not resources.reason(resources.measure(False),True),"RESOURCE_LOW")
                tick=time.monotonic()+3
        reader.join(5)
        require(not reader.is_alive() and len(buf)<=cap,"OUTPUT_LIMIT")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
            subprocess.run(docker("rm","-f",name),env=env,stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,timeout=12,creationflags=resources.FLAGS)
        if log:
            body=bytes(buf)
            if artifacts and proc.returncode==0:body=body.rstrip().rpartition(b'\n')[0]
            log.write_bytes(body[:1048576])
    text=buf.decode("utf8","replace").strip()
    if proc.returncode:
        if not folder:return dict(valid=False,diagnostic=text[-1500:])
        raise ValueError("SCRIPT_FAILED")
    try:
        result=json.loads(text.rsplit("\n",1)[-1])
        json.dumps(result,allow_nan=False)
    except (ValueError,IndexError,RecursionError):raise ValueError("RESULT_JSON") from None
    require(type(result)==dict,"RESULT_OBJECT")
    return result

if __name__=="__main__":
    # Local installation only. Pin by immutable image ID, never use a tag during jobs.
    image_id=subprocess.check_output(docker("image","inspect","kevin-research:v5","--format","{{.Id}}"),text=True).strip()
    require(re.fullmatch("sha256:[0-9a-f]{64}",image_id),"IMAGE")
    HOME.mkdir(parents=True,exist_ok=True)
    PIN.write_text(image_id)
    print(image())
