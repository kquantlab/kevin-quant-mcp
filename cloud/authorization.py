"""Single-owner OAuth provider for the Python MCP SDK's PKCE and DCR routes."""
import secrets
import re
import time
from urllib.parse import urlencode
from starlette.responses import HTMLResponse, RedirectResponse, PlainTextResponse
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, RefreshToken,
    AuthorizeError, RegistrationError, TokenError, AuthorizationParams)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions

SCOPE = "research.read"
MEMORY = "research.memory"
FILES = "research.files"
LAB = "research.lab"
AUTO = "research.autonomous"
RUN = "research.backtest"
CALLBACK = re.compile(r"https://chatgpt\.com/(?:connector/oauth/[a-zA-Z0-9_-]+|connector_platform_oauth_redirect)")
HEADERS = {"Cache-Control":"no-store", "Referrer-Policy":"same-origin",
           "Content-Security-Policy":"default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
           "X-Frame-Options":"DENY", "X-Content-Type-Options":"nosniff"}
ACCESS, REFRESH = 7200, 90*86400


def secret():
    return secrets.token_urlsafe(32)


def deny():
    return PlainTextResponse("Invalid or expired. Run Pair again and reconnect.",403,headers=HEADERS)


class Owner:
    def __init__(self, base, db):
        self.base, self.db = base, db
        self.resource = base + "/mcp"
        self.settings = AuthSettings(issuer_url=base, resource_server_url=self.resource,
            required_scopes=[SCOPE], validate_token_resource=True,
            revocation_options=RevocationOptions(enabled=True),
            client_registration_options=ClientRegistrationOptions(enabled=True,
                valid_scopes=[SCOPE,MEMORY,FILES,RUN,LAB,AUTO], default_scopes=[SCOPE,MEMORY,FILES,RUN,LAB,AUTO]))

    async def get_client(self, client_id):
        item = await self.db.get("client",client_id)
        return OAuthClientInformationFull.model_validate(item) if item else None

    async def register_client(self, client_info):
        if not client_info.redirect_uris or not all(CALLBACK.fullmatch(str(u)) for u in client_info.redirect_uris):
            raise RegistrationError(error="invalid_redirect_uri")
        await self.db.put("client",client_info.client_id,client_info.model_dump(mode="json"),REFRESH+86400)

    async def authorize(self, client, params):
        if (not params.state or params.resource not in (None,self.resource)
            or set(params.scopes or [])-{SCOPE,MEMORY,FILES,RUN,LAB,AUTO} or not CALLBACK.fullmatch(str(params.redirect_uri))):
            raise AuthorizeError(error="access_denied")
        key = secret()
        await self.db.put("pending25",key,[client.client_id,params.model_dump(mode="json")],600)
        return self.base+"/consent?request="+key

    async def consent(self, request):
        key = request.query_params.get("request","")
        pending=await self.db.get("pending25",key) if key else None
        if not pending:
            return deny()
        requested=MEMORY in (pending[1].get("scopes") or [])
        if request.method=="GET":
            option=('<label><input type=checkbox name=memory value=yes>允许追加 S6 研究笔记，包括结论、失败原因、后续计划与证据。不能修改回测或删除记录。</label><br>'
                    if requested else "")
            for scope,name,desc in [(FILES,"files","允许列出和校验 Stock 与 S5 指定研究目录的文件名和 SHA-256，可读取冻结 V112 主脚本及已完成实验的 experiment.py"),
                                    (AUTO,"auto","V5 独立研究：读取并导入授权行情和策略、登记验证计划、创建和修订 Python、在断网 Docker 沙箱运行。源码、结果、失败证据及研究笔记将按本机设置自动归档至私有 GitHub。"),
                                    (LAB,"lab","允许查询实验、追踪历史成交与冻结日线、批量提交最多 12 个指定日期和本金的实验、生成受限代码、离线回测与归因、追加实验记忆、创建本地 Git 版本及取消批次。写操作须同时勾选回测和记忆。"),
                                    (RUN,"backtest","允许启动、查看和取消本机冻结 E000 回测，读取任务日志及汇总")]:
                if scope in (pending[1].get("scopes") or []):
                    option+=f'<label><input type=checkbox name={name} value=yes>{desc}</label><br>'
            option+="<p>不勾选新增权限时只开放原有查询。请按需勾选。</p>"
            return HTMLResponse("""<!doctype html><meta charset=utf-8><title>Kevin Quant V5.0</title>
            <h2>授权 ChatGPT 访问美股研究</h2>
            <p>可读取 V167A 至 V172A 源码与 ZIP 内报告，以及 S6 SQLite 的实验参数、回测结果、交易、资金曲线、研究发现和决策。数据经 Vercel 和加密存储的 Redis 转发。</p>
            <p>访问令牌 2 小时，允许时按 90 天滚动续期。新授权会替换旧授权。</p>
            <p>请核对域名，只在自己发起的连接中输入 Pair 生成的临时码。不要输入永久密钥。</p>
            <form method=post><input name=pin type=password autocomplete=off required maxlength=64>
            """ + option + """<button>确认以上授权</button></form>""",headers=HEADERS)
        if request.headers.get("origin") != self.base:
            return deny()
        form = await request.form()
        pin = form.get("pin")
        writable = requested and form.get("memory")=="yes"
        if not isinstance(pin,str) or not 20<=len(pin)<=64:
            return deny()
        generation = await self.db.get("pair",pin,take=True)
        if not generation or generation != await self.db.get("generation"):
            return deny()
        entry = await self.db.get("pending25",key,take=True)
        if not entry:
            return deny()
        cid, raw = entry
        p = AuthorizationParams.model_validate(raw)
        approved=[SCOPE,MEMORY] if writable else [SCOPE]
        for scope,name in [(FILES,"files"),(RUN,"backtest"),(LAB,"lab"),(AUTO,"auto")]:
            if scope in (p.scopes or []) and form.get(name)=="yes":
                approved.append(scope)
        code = AuthorizationCode(code=secret(),client_id=cid,scopes=approved,
            expires_at=time.time()+90,resource=self.resource,subject=("s6:notes:" if writable else "s6:")+secret(),code_challenge=p.code_challenge,
            redirect_uri=p.redirect_uri,redirect_uri_provided_explicitly=p.redirect_uri_provided_explicitly)
        await self.db.put("code",code.code,code.model_dump(mode="json"),90)
        await self.db.put("session","",code.subject,REFRESH+ACCESS)
        return RedirectResponse(str(p.redirect_uri)+"?"+urlencode(dict(code=code.code,state=p.state,iss=self.base)),303,
                                headers={**HEADERS,"Referrer-Policy":"no-referrer"})

    async def load_authorization_code(self, client, authorization_code):
        data = await self.db.get("code", authorization_code)
        return AuthorizationCode.model_validate(data) if data else None

    async def exchange_authorization_code(self, client, authorization_code):
        return await self.issue(client,authorization_code,"code",authorization_code.code)

    async def load_refresh_token(self, client, refresh_token):
        data = await self.db.get("refresh",refresh_token)
        return RefreshToken.model_validate(data) if data else None

    async def exchange_refresh_token(self,client,refresh_token,scopes):
        if SCOPE not in scopes or not set(scopes)<=set(refresh_token.scopes):
            raise TokenError(error="invalid_scope")
        return await self.issue(client,refresh_token.model_copy(update={"scopes":list(scopes)}),"refresh",refresh_token.token)

    async def issue(self,client,grant,bucket,key):
        if (grant.client_id!=client.client_id or grant.resource!=self.resource
            or not grant.subject or grant.subject!=await self.db.get("session")
            or not await self.db.get(bucket,key,take=True)):
            raise TokenError(error="invalid_grant")
        fields = dict(client_id=client.client_id,scopes=grant.scopes,subject=grant.subject,resource=self.resource)
        access = AccessToken(token=secret(),expires_at=int(time.time())+ACCESS,**fields)
        await self.db.put("access",access.token,access.model_dump(mode="json"),ACCESS)
        refresh = None
        if "refresh_token" in client.grant_types:
            refresh = secret()
            rt = RefreshToken(token=refresh,expires_at=int(time.time())+REFRESH,**fields)
            await self.db.put("refresh",refresh,rt.model_dump(mode="json"),REFRESH)
            # Only extend existing records. Never restore a revoked session.
            for kind,k,ttl in [("client",client.client_id,REFRESH+86400),("session","",REFRESH+ACCESS)]:
                await self.db.command("EXPIRE",self.db.name(kind,k),ttl)
        return OAuthToken(access_token=access.token,expires_in=ACCESS,refresh_token=refresh,scope=" ".join(grant.scopes))

    async def load_access_token(self,token):
        data = await self.db.get("access",token)
        if data and data["expires_at"]>time.time() and data["subject"]==await self.db.get("session"):
            return AccessToken.model_validate(data)
        return None

    async def revoke_token(self,token):
        await self.db.delete("access" if isinstance(token, AccessToken) else "refresh",token.token)
