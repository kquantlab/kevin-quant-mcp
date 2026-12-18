# Kevin Quant Research V2.3

个人美股研究的只读 MCP。Vercel 提供固定 HTTPS 入口，Windows Worker 主动出站领取任务，研究目录不对公网开放。代码不调用模型 API。旧版 V2.2 在原电脑上独立保留，两个版本不共享授权。

**首次部署看 [V23.md](../V23.md)**。Vercel Root Directory 选 `cloud`，Framework Preset 选 FastAPI，使用生产域名加 `/mcp`。不要使用整个仓库作为部署目录。

| 目录 | 内容 |
|---|---|
| cloud | OAuth、MCP 和加密 Redis 任务队列 |
| worker | 仅在本机使用的 Windows 程序 |
| tests | 合成数据测试，无需云账户 |

仅提供 list_research、read_script、inspect_results。没有 Shell、任意路径访问、策略修改、回测执行或券商接口。固定地址可复用，令牌有期限，ChatGPT 客户端是否自动续期需要上线验证。
