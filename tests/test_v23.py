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
from local_worker import once,execute
import s6_reader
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
    assert c.get("/.well-known/oauth-authorization-server").json()["issuer"]==base
    def register(uri):
        return c.post("/register",json={"redirect_uris":[uri],"token_endpoint_auth_method":"none","grant_types":["authorization_code","refresh_token"],"scope":"research.read"})
    assert register("https://example.org/callback").status_code==400
    r=register(callback)
    assert r.status_code==201,r.text
    cid=r.json()["client_id"]
    verifier=secrets.token_urlsafe(48)
    challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params=dict(client_id=cid,redirect_uri=callback,resource=base+'/mcp')
    r=c.get("/authorize",params=dict(**params,state="test",response_type="code",code_challenge=challenge,code_challenge_method="S256",scope="research.read"))
    assert r.is_redirect,r.text
    path=r.headers["location"].removeprefix(base)
    page=c.get(path)
    assert page.status_code==200 and page.headers["referrer-policy"]=="same-origin"
    assert "S6 SQLite" in page.text
    pin=c.post("/worker/pair",headers=wh).json()["pin"]
    for origin in ("null","https://example.org",None):
        denied=c.post(path,data={"pin":pin},headers={"Origin":origin} if origin else {})
        assert denied.status_code==403
    assert pin
    def approve(pin):
        return c.post(path,data={"pin":pin},headers={"Origin":base})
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
    assert {t["name"] for t in tools}=={"list_research","inspect_results","read_script"} | s6_reader.TOOLS
    assert all(t["annotations"]["readOnlyHint"] for t in tools)
    def use(name,**args):
        r=call("tools/call",dict(name=name,arguments=args))
        if r.get("isError") or "structuredContent" in r:
            return r
        return {"structuredContent":json.loads(r["content"][0]["text"])}

    refresh=r.json()["refresh_token"]
    print("PASS PKCE, DCR, consent, 401, tool discovery")

with new() as c, tempfile.TemporaryDirectory() as tmp:
    assert len(call("tools/list")["tools"])==14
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
        assert use("read_script",filename="../v172a_demo.py")["isError"]
        assert use("inspect_results",archive=name,member="../other.csv")["isError"]
        fake=Fake("https://sample.upstash.io","test",key,base)
        active=result.json()["access_token"]
        saved=c.portal.call(fake.get,"access",active)
        old={**saved,"subject":"old_v23_session"}
        c.portal.call(fake.put,"access",active,old,120)
        c.portal.call(fake.put,"session","",old["subject"],120)
        assert use("system_status")["isError"]
        assert use("list_research",prefix="v172")["structuredContent"]["files"]==[name,"v172a_demo.py"]
        c.portal.call(fake.put,"access",active,saved,120)
        c.portal.call(fake.put,"session","",saved["subject"],120)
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
                if tool=="compare_experiments": assert result["error"]=="EXPERIMENT_NOT_FOUND"
                else: assert "error" not in result
                if tool=="get_experiment": assert result["summary"]["initial_capital"]==2300 and len(result["artifacts"])==17
                if tool in ("get_trades","get_equity_curve"): assert len(result["rows"])==(21 if tool=="get_trades" else 49)
            print("PASS 11 S6 tools via MCP + simulated queue + local SQLite")
        assert use("start_v172",mode="quick")["isError"]
        print("PASS queue, files, ZIP, traversal rejection, no execution")
    finally:
        stop.set()
        thread.join()
    assert post("revoke")["revoked"]
    call("tools/list",status=401)
    assert renew(current).status_code==400
    print("PASS revoke and restart-safe session control")
