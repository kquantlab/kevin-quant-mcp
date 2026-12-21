"""Local integration test. No credentials, cloud accounts, or user files required."""
import base64, secrets, hashlib, sys, json, logging, tempfile, time, threading, zipfile
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
import fakeredis
from starlette.testclient import TestClient
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/"cloud"),str(root/"worker")]
from app import build
from store import Store
import autonomous
from local_worker import once,execute
import lab, s6_reader, project_files, backtest_jobs
import os,sqlite3
write_mode=os.environ.get('TEST_MEMORY')=='1'
scope="research.read research.memory research.files research.backtest research.lab" if write_mode else "research.read"
logging.disable(logging.CRITICAL)

base="https://sample.vercel.app"
key=secrets.token_hex(32)
callback="https://chatgpt.com/connector/oauth/test_123"
wh={"x-worker-key":key}
redis=fakeredis.FakeRedis(decode_responses=True)
class Fake(Store):
    async def command(self,*args):
        return redis.execute_command(*args)

def new():
    return TestClient(build(base,Fake("https://sample.upstash.io","test",key,base),key),
                      base_url=base,follow_redirects=False)

with new() as c:
    assert c.post("/worker/diagnose").status_code==401
    assert c.post("/worker/diagnose",headers=wh).json()=={"storage":"ok"}
    assert c.post("/worker/pair").status_code==401
    assert c.post("/worker/poll",headers={"x-worker-key":"wrong"}).status_code==401
    headers={"accept":"application/json, text/event-stream"}
    def call(method,params={},status=200):
        r=c.post("/mcp",headers=headers,json=dict(jsonrpc="2.0",id=1,method=method,params=params))
        assert r.status_code==status,r.text[:200]
        if status==200: return r.json()["result"]
    call("tools/list",status=401)
    assert c.get("/.well-known/oauth-protected-resource").json()==c.get("/.well-known/oauth-protected-resource/mcp").json()
    assert c.get("/.well-known/oauth-protected-resource/mcp").json()["resource"]==base+'/mcp'
    assert "research.memory" in c.get("/.well-known/oauth-protected-resource/mcp").json()["scopes_supported"]
    assert c.get("/.well-known/oauth-authorization-server").json()["issuer"]==base
    assert "research.memory" in c.get("/.well-known/oauth-authorization-server").json()["scopes_supported"]
    def register(uri):
        return c.post("/register",json={"redirect_uris":[uri],"token_endpoint_auth_method":"none","grant_types":["authorization_code","refresh_token"],"scope":scope})
    assert register("https://example.org/callback").status_code==400
    r=register(callback)
    assert r.status_code==201,r.text
    cid=r.json()["client_id"]
    verifier=secrets.token_urlsafe(48)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params=dict(client_id=cid,redirect_uri=callback,resource=base+'/mcp')
    r=c.get("/authorize",params=dict(**params,state="test",response_type="code",code_challenge=challenge,code_challenge_method="S256",scope=scope))
    assert r.is_redirect,r.text
    path=r.headers["location"].removeprefix(base)
    page=c.get(path)
    assert page.status_code==200 and page.headers["referrer-policy"]=="same-origin"
    assert "S6 SQLite" in page.text
    assert ("name=memory" in page.text)==write_mode
    pin=c.post("/worker/pair",headers=wh).json()["pin"]
    for origin in ("null","https://example.org",None):
        denied=c.post(path,data={"pin":pin},headers={"Origin":origin} if origin else {})
        assert denied.status_code==403
    assert pin
    def approve(pin):
        return c.post(path,data={"pin":pin,"memory":"yes","files":"yes","backtest":"yes","lab":"yes"},headers={"Origin":base})
    assert approve("wrong").status_code==403
    r=approve(pin)
    assert r.status_code==303,r.text
    assert approve(pin).status_code==403
    code=parse_qs(urlsplit(r.headers["location"]).query)["code"][0]
    def redeem(v):
        return c.post("/token",data=dict(**params,grant_type="authorization_code",code=code,code_verifier=v))
    assert redeem("a"*64).status_code==400
    r=redeem(verifier)
    assert r.status_code==200,r.text
    assert redeem(verifier).status_code==400
    token=r.json()["access_token"]
    headers["Authorization"]="Bearer "+token
    tools=call("tools/list")["tools"]
    assert {t["name"] for t in tools}=={"list_research","inspect_results","read_script"} | s6_reader.TOOLS | project_files.TOOLS | lab.READ | lab.WRITE | autonomous.READ | autonomous.WRITE | backtest_jobs.TOOLS | {"save_research_note","get_research_memory"}
    assert {t["name"] for t in tools if not t["annotations"]["readOnlyHint"]}==lab.WRITE | autonomous.WRITE | {"save_research_note","run_backtest","cancel_job"}
    def use(name,**args):
        r=call("tools/call",dict(name=name,arguments=args))
        if r.get("isError") or "structuredContent" in r:
            return r
        return {"structuredContent":json.loads(r["content"][0]["text"])}

    refresh=r.json()["refresh_token"]
    print("PASS PKCE, DCR, consent, 401, tool discovery")

with new() as c, tempfile.TemporaryDirectory() as tmp:
    assert len(call("tools/list")["tools"])==61
    def renew(rt):
        return c.post("/token",data=dict(grant_type="refresh_token",client_id=cid,refresh_token=rt,resource=base+"/mcp"))
    result=renew(refresh)
    assert result.status_code==200,result.text
    assert renew(refresh).status_code==400
    current=result.json()["refresh_token"]
    assert refresh!=current
    headers["Authorization"]="Bearer "+result.json()["access_token"]
    print("PASS restart, rotation and replay rejection")
    directory=Path(tmp)
    name="v172a_demo_results.zip"
    with zipfile.ZipFile(directory/name,"w") as archive:
        archive.writestr("manifest.json",'{"status":"DEMO"}')
        archive.writestr("../other.csv","forbidden")
    (directory/"v172a_demo.py").write_text("demo secret")
    (directory/"v173a_private.py").write_text("private")
    def post(route,data=None):
        response=c.post("/worker/"+route,json=data,headers=wh)
        assert response.status_code==200,response.status_code
        return response.json()
    stop=threading.Event()
    def service():
        while not stop.wait(.05):
            once(directory,post)
    thread=threading.Thread(target=service,daemon=True)
    thread.start()
    try:
        assert use("list_research",prefix="v17")["structuredContent"]["files"]==[name,"v172a_demo.py"]
        assert use("read_script",filename="v172a_demo.py")["structuredContent"]["text"]=="demo secret"
        assert "DEMO" in use("inspect_results",archive=name,member="manifest.json")["structuredContent"]["text"]
        assert use("read_script",filename="../v172a_demo.py")["structuredContent"]["error"]["code"]=="ACCESS_DENIED"
        assert use("inspect_results",archive=name,member="../other.csv")["isError"]
        fake=Fake("https://sample.upstash.io","test",key,base)
        active=result.json()["access_token"]
        saved=c.portal.call(fake.get,"access",active)
        old={**saved,"subject":"old_v23_session"}
        c.portal.call(fake.put,"access",active,old,120)
        c.portal.call(fake.put,"session","",old["subject"],120)
        assert use("system_status")["isError"]
        assert use("list_research",prefix="v172")["structuredContent"]["files"]==[name,"v172a_demo.py"]
        c.portal.call(fake.put,"access",active,saved,7200)
        c.portal.call(fake.put,"session","",saved["subject"],7200)
        print("PASS V2.3 authorization cannot read S6, legacy files still available")
        import os
        if os.environ.get("S6_REAL_TEST")=="1":
            for tool,args in {
                "system_status":{}, "search_experiments":{"keyword":"E000"},
                "get_experiment":{"experiment_id":"E000"},
                "get_trades":{"experiment_id":"E000","limit":50},
                "get_equity_curve":{"experiment_id":"E000","limit":50},
                "get_research_history":{}, "search_parameters":{"keyword":"capital"},
                "compare_experiments":{"experiment_ids":["E000","E9999999999"]},
                **{t:dict(experiment_id="E000") for t in ("find_similar_experiments","get_research_findings","get_research_decisions")}
            }.items():
                result=use(tool,**args)["structuredContent"]
                assert result.get("source")=="S6 SQLite" and result.get("tool")==tool, result.keys()
                if tool=="system_status": assert result["memory_append_authorized"]==write_mode and result["worker_version"]=="5.0"
                if tool=="compare_experiments": assert result["error"]=="EXPERIMENT_NOT_FOUND"
                else: assert "error" not in result
                if tool=="get_experiment": assert result["summary"]["initial_capital"]==2300 and len(result["artifacts"])==17
                if tool in ("get_trades","get_equity_curve"): assert len(result["rows"])==(21 if tool=="get_trades" else 49)
            print("PASS 11 S6 tools via MCP + simulated queue + local SQLite")
        if not write_mode:
            assert use("lab_history")["isError"]
            assert use("lab_matrix",plans=[],request_id="TEST_DENY")["isError"]
        if write_mode:
            if os.environ.get("LAB_TEST")=="1":
                import shutil
                live=s6_reader.DB
                trial=directory/"trial40"
                lab.jobs.snapshot(live.parents[1],trial,threading.Event())
                shutil.copytree(live.parents[1]/lab.a.RESULT,trial/lab.a.RESULT)
                s6_reader.DB=trial/"database/research.db"
                s6_reader.DB.parent.mkdir()
                with sqlite3.connect(s6_reader.DB) as cp:
                    sqlite3.connect(live.as_uri()+"?mode=ro",uri=True).backup(cp)
                cp.execute("DROP TABLE IF EXISTS lab_runs") # disposable fixture only
                cp.close()
                assert use("system_status")["structuredContent"]["lab_write_authorized"]
                plan=[dict(experiment_id="E001",exposure_pct=0)]
                res=use("lab_start",plans=plan,request_id="MCP_LAB_TEST")["structuredContent"]
                for i in range(60):
                    r=use("lab_report",experiment_id="E001")["structuredContent"]
                    if r["state"]=="completed":break
                    time.sleep(.2)
                assert r["stats"]["losses"]==20,r
                assert use("lab_start",plans=plan,request_id="MCP_LAB_TEST")["structuredContent"]["duplicate"]
                assert use("lab_history")["structuredContent"]["rows"]
                assert use("lab_cancel",batch=res["batch"])["structuredContent"]["status"]=="inactive"
                assert use("lab_restore",experiment_id="E001",revision=999,request_id="BAD_RESTORE")["structuredContent"]["error"]=="NOT_FOUND"
                s6_reader.DB=live
                assert use("lab_capabilities")["structuredContent"]["version"]=="5.0"
                assert use("lab_matrix",plans=[],request_id="DENY_INVALID")["isError"]
                if os.environ.get("S6_REAL_TEST")=="1":
                    assert use("lab_compare",experiment_ids=["E000","E003","E004"])["structuredContent"]["rows"]
                assert use("lab_validate",plans=[dict(experiment_id="E980",start="2021-01-04",end="2025-12-31",capital=12500,exposure_pct=95)])["structuredContent"]["valid"]
                assert use("lab_data_coverage",start="2021-01-04",end="2025-12-31")["structuredContent"]["sessions"]==1255
                print("PASS MCP V4.1 lab E001 and history tools")
            assert use("find_files",project="s5",keyword="demo")["structuredContent"]["total"]==2
            assert use("get_file_hash",project="s5",path="v172a_demo.py")["structuredContent"]["sha256"]==hashlib.sha256(b"demo secret").hexdigest()
            assert use("get_job_status",job_id="0"*32)["structuredContent"]["error"]=="JOB_NOT_FOUND"
            assert use("run_backtest",experiment_id="invalid",request_id="deny_bad")["isError"]
            if os.environ.get("E000_MCP_TEST")=="1":
                import time
                def request(n,**args):
                    out=use(n,**args)
                    assert "structuredContent" in out, out
                    return out["structuredContent"]
                assert request("inspect_project")["total"]>=2
                assert request("list_directory",path="results/E000")["rows"]
                path=request("find_files",keyword="candidate_v112_trades.csv",path="results/E000")["rows"][0]["path"]
                expected="5224ebac2332f130af16592a469712a8ba48f6131f4c2790ad8e8886110a3463"
                assert request("get_file_hash",path=path,expected=expected)["matches"]
                assert use("get_file_hash",path="../database/research.db")["isError"]
                assert use("list_directory",path="database")["isError"]
                print("PASS project listing, search, SHA-256 match, traversal and DB rejection",flush=True)
                backtest_jobs.HOME=directory/"test_jobs"
                # The web test environment may not contain the desktop Python packages.
                from unittest.mock import patch
                with patch.object(sys,"executable",os.environ.get("TEST_DESKTOP_PYTHON",sys.executable)):
                    for cancel in [True,False]:
                        args={"request_id":secrets.token_hex(12)}
                        job=request("run_backtest",**args)["job_id"]
                        assert request("run_backtest",**args)["job_id"]==job
                        for attempt in range(180):
                            state=request("get_job_status",job_id=job)["status"]
                            if state not in ("preparing","running"): break
                            if cancel and state=="running":
                                request("cancel_job",job_id=job)

                                time.sleep(1)
                            else:time.sleep(2)
                        result=request("get_job_output",job_id=job)
                        if cancel:
                            assert state=="cancelled",result
                            print("PASS running process cancelled",flush=True)
                        else:
                            assert state=="completed" and result["matched"]==17 and result["tail"],result
                            print("PASS MCP replay 17/17",result["summary"]["final_wealth"],flush=True)
        else:
            assert use("find_files",keyword="demo")["isError"]
            assert use("run_backtest",request_id="deny_old")["isError"]
        original=s6_reader.DB
        try:
            s6_reader.DB=directory/"synthetic.db"
            with sqlite3.connect(s6_reader.DB) as fixture:
                fixture.executescript("""
                CREATE TABLE experiments(run_id INTEGER PRIMARY KEY,experiment_id TEXT,revision INTEGER);
                INSERT INTO experiments VALUES(1,'E001',1);
                CREATE TABLE research_findings(id INTEGER PRIMARY KEY,run_id INTEGER,finding TEXT,evidence TEXT);
                CREATE TABLE research_decisions(id INTEGER PRIMARY KEY,run_id INTEGER,decision TEXT,revisit_when TEXT);
                """)
            fixture.close()
            note=dict(experiment_id="E001",revision=1,conclusion="实验结论",failure_reason="假设原因",
                      cause_status="hypothesis",next_step="逐笔查证",evidence="summary.csv")
            assert use("get_research_memory")["structuredContent"]["rows"]==[]
            out=use("save_research_note",**note)
            if write_mode:
                assert out["structuredContent"]["status"]=="saved",out
                assert use("save_research_note",**note)["structuredContent"]["status"]=="already_saved"
                mem=use("get_research_memory",keyword="查证")["structuredContent"]["rows"]
                assert len(mem)==1 and all(mem[0][k]==v for k,v in note.items())
                print("PASS note grant, refresh, append, deduplication and retrieval")
            else:
                assert out["isError"]
                print("PASS read-only session denies append")
        finally:
            s6_reader.DB=original
        assert use("start_v172",mode="quick")["isError"]
        print("PASS queue, files, ZIP, traversal rejection, no execution")
    finally:
        stop.set()
        thread.join()
    assert post("revoke")["revoked"]
    call("tools/list",status=401)
    assert renew(current).status_code==400
    print("PASS revoke and restart-safe session control")
