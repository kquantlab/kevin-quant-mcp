"""Dedicated Upstash Redis REST database. Never put credentials in URL paths."""
import base64
import hashlib
import json
import re
import httpx2
from cryptography.fernet import Fernet


class Store:
    def __init__(self, url, token, key, base):
        if not re.fullmatch(r"https://[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.upstash\.io", url):
            raise ValueError("Use the Upstash HTTPS REST URL")
        self.url = url
        self.token = token
        self.prefix = "v23:" + hashlib.sha256(base.encode()).hexdigest()[:16] + ":"
        self.box = Fernet(base64.urlsafe_b64encode(hashlib.sha256(("store:"+key).encode()).digest()))

    async def command(self, *args):
        async with httpx2.AsyncClient(timeout=4, follow_redirects=False) as client:
            res = await client.post(self.url, json=list(args),
                                    headers={"Authorization": "Bearer "+self.token})
            if res.status_code != 200 or "error" in res.json():
                raise RuntimeError("Storage unavailable")
            return res.json()["result"]

    def name(self, bucket, key):
        return self.prefix + bucket + ":" + hashlib.sha256(key.encode()).hexdigest()

    async def put(self, bucket, key, value, ttl, unique=False):
        data = self.box.encrypt(json.dumps(value).encode()).decode()
        return await self.command("SET", self.name(bucket,key), data, "EX", ttl,
                                  *(["NX"] if unique else []))

    async def get(self, bucket, key="", take=False):
        data = await self.command("GETDEL" if take else "GET", self.name(bucket,key))
        return None if data is None else json.loads(self.box.decrypt(data.encode()))

    async def delete(self, bucket, key=""):
        await self.command("DEL", self.name(bucket,key))

    async def enqueue(self, job):
        # A bounded, short-lived list. Expired entries are also rejected by the Worker.
        script = ("if redis.call('LLEN',KEYS[1]) >= 8 then return 0 end; "
                  "redis.call('RPUSH',KEYS[1],ARGV[1]); redis.call('EXPIRE',KEYS[1],45); return 1")
        return await self.command("EVAL", script, 1, self.prefix+"jobs",
                                  self.box.encrypt(json.dumps(job).encode()).decode())

    async def pop(self):
        data = await self.command("LPOP", self.prefix+"jobs")
        return None if not data else json.loads(self.box.decrypt(data.encode()))
