"""Local MCP read-only integration with fake OAuth/Redis and real frozen files. Pass an export directory."""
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
import os
write_mode=True
scope="research.read research.memory research.files research.backtest research.lab" if write_mode else "research.read"
if "--autonomous" in sys.argv:scope+=" research.autonomous"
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
        return c.post(path,data={"pin":pin,"memory":"yes","files":"yes","backtest":"yes","lab":"yes","auto":"yes"},headers={"Origin":base})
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
    assert len(call("tools/list")["tools"])==78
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
    def post(route,data=None):
        response=c.post("/worker/"+route,json=data,headers=wh)
        assert response.status_code==200,response.status_code
        return response.json()
    stop=threading.Event()
    def service():
        while not stop.wait(.05):
            once(directory,post)
    thread=threading.Thread(target=service,daemon=True)

    import check_reports
    out=Path(sys.argv[1]).resolve()
    os.environ["LOCALAPPDATA"]=tmp
    out.mkdir(parents=True,exist_ok=True)
    (out/"tools.json").write_text(json.dumps(tools,indent=2,ensure_ascii=False),encoding="utf8")
    assert c.post("/worker/verify",json="system_status").status_code==401
    assert post("verify","unknown")["error"]["code"]=="INVALID_PROBE"
    if "--autonomous" in sys.argv:
        autonomous.HOME=directory/"lab5"
        autonomous.DB=autonomous.HOME/"test.db"
        if "--registry" in sys.argv:
            import shutil
            autonomous.HOME.mkdir()
            shutil.copyfile(root/"staging/KevinQuantV5/lab.sqlite3",autonomous.DB)
        autonomous.setup()
    thread.start()
    def invoke(tool,**kwargs):
        assert tool in {"lab_report","get_equity_curve","list_directory","lab_history","get_research_memory","lab_compare","lab_validate"}
        reply=use(tool,**kwargs)
        assert not reply.get("isError"),reply
        return reply["structuredContent"]
    try:
        for name in ("system_status","lab_capabilities","budget_status","queue_status","resource_status","lab_history","get_research_memory"):
            probe=post("verify",name)
            assert probe.get("ok") and probe["trace_id"],probe
            response=use(name,**({"experiment_id":"E000"} if name=="get_research_memory" else {}))["structuredContent"]
            assert "error" not in response,response
            print("PASS",name)
        if "--autonomous" in sys.argv:
            assert use("system_status")["structuredContent"]["autonomous_authorized"]
            assert use("list_engines")["structuredContent"]["total"]==5
            assert post("verify","verify_engine")["summary"]["verified"]
            assert post("verify","search_research_files")["summary"]["registered"]
            found=use("search_research_files",keyword="v114a_native")["structuredContent"]["rows"][0]
            assert "native" in use("read_research_file",file_id=found["file_id"])["structuredContent"]["rows"]
            eid="R_TEST_AUTH"
            assert use("create_experiment",experiment_id=eid,engine="PYTHON",hypothesis="test",window="anchor",parameters={})["structuredContent"]["revision"]==0
            script=use("write_research_script",experiment_id=eid,base_revision=0,source="print(123)")["structuredContent"]
            assert use("read_experiment_code",experiment_id=eid,revision=1)["structuredContent"]["sha256"]==script["sha256"]
            print("PASS new V5 scope, tools, registry, manifests, isolated draft")
            if "--registry" in sys.argv:
                for tool,args in [('list_datasets',{}),('list_environments',{}),('list_plans',{}),
                     ('inspect_data_coverage',dict(dataset_id='V151_SNAPSHOT',revision=1,symbol='DHCNL')),
                     ('verify_dataset',dict(dataset_id='V151_SNAPSHOT',revision=1)),
                     ('verify_strategy',dict(strategy_id='V151_B',revision=1)),
                     ('read_strategy_source',dict(strategy_id='V151_B',revision=1)),
                     ('inspect_plan',dict(plan_id='V151_B_R2',revision=1))]:
                    reply=use(tool,**args)['structuredContent']
                    assert 'error' not in reply,reply.get('error')
                    if tool=='verify_dataset':assert reply['checked']==702
                    print('PASS MCP',tool)
                off=json.loads((root/'staging/off.json').read_text())
                assert use('create_experiment',**off)['structuredContent']['revision']==1
                assert use('write_research_script',experiment_id=off['experiment_id'],base_revision=1,source='pass')['structuredContent']['error']['code']=='PLAN_FROZEN'
                print('PASS immutable V151 draft in test DB only')
                for n in ("verify_dataset","verify_strategy","inspect_data_coverage","list_plans","list_environments"):
                    assert post("verify",n)["ok"],n
                print("PASS five registry operator read probes")
            if "--docker" in sys.argv:
                source="import json\nprint(json.dumps({'metrics':{'probe':42}}))"
                patch=use("write_research_script",experiment_id=eid,base_revision=1,source=source)["structuredContent"]
                valid=use("validate_script",experiment_id=eid,revision=2)["structuredContent"]
                assert valid.get("valid"),valid
                launch=use("run_experiment",experiment_id=eid,revision=2,request_id="DOCKER_ONLY_TEST",expected_sha256=patch["sha256"])["structuredContent"]
                assert "job_id" in launch,launch
                for i in range(40):
                    job=use("experiment_status",job_id=launch["job_id"])["structuredContent"]
                    if job.get("status") not in ("running","queued"):break
                assert job.get("metrics")=={"probe":42},job
                print("PASS MCP to isolated Docker, synthetic metrics")
        else:
            assert use("list_engines")["structuredContent"]["error"]["code"]=="SCOPE_REQUIRED"
            print("PASS old token not upgraded")
        invalid=use("get_research_memory",offset=-1)["structuredContent"]["error"]
        assert invalid["code"]=="INVALID_ARGUMENT" and invalid["trace_id"] and invalid["message"]
        for name in ("budget_status","queue_status","resource_status"):
            response=use(name)["structuredContent"]
            assert "error" not in response,response
            print("PASS",name,response)
        assert post("verify","lab_validate")["summary"]["valid"] is True
        if "--audit431" in sys.argv:
            assert all(post("verify","lab_trace_trade")["summary"].values())
            for probe in ("read_script","read_wrapper"):
                assert post("verify",probe)["summary"]["nonempty"]
            q=dict(experiment_id="E018",revision=1,symbol="FSLY",entry_date="2026-04-07")
            def audit_call(tool,**params):
                reply=use(tool,**params)
                assert "structuredContent" in reply,reply
                return reply["structuredContent"]
            d=audit_call("lab_trace_trade",**q)
            assert d.get("reconciled") and d["first_low_touch"]=="2026-04-09" and d["exit_signal_date"]=="2026-04-10",d.get("error",d.get("checks"))
            assert d["explicit_costs"]==5.5 and abs(d["net"]+4772.253077983854)<1e-6
            (out/"fsly.json").write_text(json.dumps(d,indent=2,allow_nan=False),encoding="utf8")
            for filename,key in [(d["source"],"source"),("experiments/E018/r001/experiment.py","wrapper")]:
                file=audit_call("read_script",filename=filename)
                assert file.get("sha256")==d["sha256"][key] and file["text"],file.get("error")
            for path in ("../worker.json","experiments/E018/r002/experiment.py","v172a_nonexistent.py"):
                assert audit_call("read_script",filename=path)["error"]["code"] in {"ACCESS_DENIED","REVISION_NOT_FOUND","ARTIFACT_MISSING"}
            for field,val,error in [("symbol","../FSLY","INVALID_REQUEST"),("revision",999,"REVISION_NOT_FOUND"),("entry_date","2026-04-08","TRADE_NOT_FOUND")]:
                assert audit_call("lab_trace_trade",**{**q,field:val})["error"]["code"]==error
            print("PASS authenticated MCP FSLY, script hash, path, revision and trade guards")
        check_reports.run(invoke,out)
        if "--phase-b" in sys.argv:
            import sqlite3
            from contextlib import closing
            spec=dict(experiment_id="E999998",start="2022-01-03",end="2026-11-27",capital=10000,
                      exposure_pct=95,variant="account_risk_v1",risk_budget_pct=0,risk_basis="v112_signal_close",
                      baseline_experiment_id="E008",baseline_revision=1)
            valid=invoke("lab_validate",plans=[spec])
            assert "error" not in valid and valid.get("valid",True),valid
            original=s6_reader.DB
            clone=directory/"memory-test.db"
            with closing(sqlite3.connect(original.as_uri()+"?mode=ro",uri=True)) as src,closing(sqlite3.connect(clone)) as dst:
                src.backup(dst)
            s6_reader.DB=clone
            note=dict(experiment_id="E008",revision=1,conclusion="isolated test",next_step="none",evidence="offline")
            try:
                for expected in ("saved","already_saved"):
                    saved=use("save_research_note",**note)["structuredContent"]
                    assert saved.get("status")==expected,saved
                row=invoke("get_research_memory",experiment_id="E008",revision=1)["rows"][0]
                assert row["fingerprint"]==saved["fingerprint"]
                print("PASS local MCP Phase B validation and isolated Lab note roundtrip")
            finally:
                s6_reader.DB=original
    finally:
        stop.set()
        thread.join(5)
    print("PASS local authenticated MCP / simulated Redis / real Worker read dispatch")
