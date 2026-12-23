# Kevin Quant Research V5.0 通用研究平台

## 范围与运行状态
本地开发版。云端未部署，生产开关关闭。S6 与 V5 是分开的 SQLite 文件。没有升级订阅、新建云资源或调用付费模型。既有 Vercel、Redis、GitHub、Docker 的用量与许可证仍由使用者管理。此次没有主动 Git Push 或实盘操作。

## 链路与根因
原 cloud/app.py 由定名函数生成工具列表，经已有 OAuth、会话检查、加密请求队列转到 local_worker.execute。V5 的 autonomous.action 直接按引擎分支。原 PYTHON 使用 prepare_inputs 固定挂载 V172A 的 s5、parameters、control。旧 register_engine 只保存脚本 Revision 指针。V114A 两个专用分支各自准备输入。v5_catalog 只能读取操作者固定的文件 ID 并校验整个归档；授权结果 ZIP 不等于已授权相邻的行情目录。旧 records 只打包已完成任务和笔记，普通脚本只传回最后一行 JSON。失败证据需要手工恢复。

新路径沿用现有授权、Redis 传输、SQLite 对象、V5 FIFO、Docker 和 private archive。策略不再成为 Worker 的 Python 模块。研究者用 PYTHON 选择数据集与可选策略、写脚本、验证并按哈希入队。Worker 从本地内容寻址存储核对 Revision 与全部输入，临时只读挂载目录，收取受限结果后在宿主逐表比较，记录成功或失败，唤醒旧本地归档器。无通用 shell、任意主机路径或网络接口。每轮研究仍需要客户端发起调用与有效授权，无后台无限自循环。

## 接口与数据约定
实际 MCP tools/list 结果在交付目录 evidence/tools.json，包含78项的 inputSchema 和 annotations。扩展前61项保留。新增17项如下。

- 数据集 list_datasets、search_datasets、inspect_dataset、inspect_data_coverage、verify_dataset、read_dataset、import_dataset。
- 策略 list_strategies、inspect_strategy、read_strategy_source、import_strategy、verify_strategy、diff_strategy。
- 计划及环境 list_environments、list_plans、inspect_plan、register_plan。
- create_experiment 保留旧必填参数，Registry 设置 engine=PYTHON、window=custom、dataset_id、dataset_revision、environment_id、start、end、capital、parameters，可加 strategy_id、strategy_revision、plan_id、plan_revision、baseline_job_id。日期和资本是传递给脚本的配置，普通脚本是否遵守需要审查。带计划的脚本绑定 Revision 1，禁止改写。
- write_research_script、patch_experiment_code、validate_script、register_engine、run_experiment、experiment_status、experiment_logs、experiment_results、compare_runs、research_history、record_finding 复用。验证返回静态线索和指纹。失败可通过 experiment_results(member="run.json") 获取证据列表。research_history(kind="finding") 返回执行摘要，kind="note" 是另行追加的研究记录。比较报告同时显示输入与本金是否一致。
- import_dataset 仅接受已登记 ZIP，prefix 指向 OHLCV 目录，hash_member 为 JSON 文件名到 SHA-256 的映射，键为 X.csv 等，字段 Date,open,high,low,close,volume。导入只复制，拒绝混名、非递增日期和哈希不符。2 MB 以上使用后台导入，重复同一请求轮询。成功清单持久化，未完成导入重启后需再次提交。通用上传不认证原始身份，adjustment 是提供者声明。历史身份需独立佐证。最多3000份、总250 MB，文件上限16 MB，受目录150 MB和压缩比限制。
- import_strategy.sources 是目标相对名到 {file_id,member} 的映射。独立源码 member 为空。允许 .py/.csv/.json/.txt，最多48个、50 MB，已有目录白名单与请求大小仍生效。完整历史目录、未登记 ZIP、新依赖包或网络数据源仍需管理员审核。策略导入不自动推断所有隐式依赖。
- 可选严格计划由验证过的普通实验代码和已授权 ZIP 的成员映射生成。register_plan.members 形如 {"equity.csv":"baseline/equity.csv"}。可指定 requires_plan 与 requires_revision，前置必须同数据与环境。后续入队时必须提供已完成且产物哈希仍匹配的 baseline_job_id。当前严格 CSV 比较保留列、行序、每个字段原始文本与精度，忽略编码 BOM、行尾和等价 CSV 引号。无收益容差。只允许指定计划，并不证明用户脚本的经济真实性。未绑定的普通 Python 研究不会获得基准认证。
- 研究脚本读取环境 PLAN、/research/data、可选 /research/strategy。脚本负责调用副本或实现独立策略，结果写 /tmp/out/metrics.json（1至40个有限数值指标），建议 equity.csv、trades.csv、cash.csv、execution.csv。可选 finding.json 仅含 conclusion、evidence、next_step，标记为脚本自述。没有研究结论时保留待审查状态，不生成虚构归因。人工结论通过 record_finding 追加。文件平铺，UTF-8，最多48个、单个8 MB、合计12 MB、传输16 MB、日志最多1 MiB。异常退出尽量保留已写的小文件。超时、进程被杀或超过上限时不能保证取回 tmpfs。既有失败任务未改写或自动补档。
- 旧引擎沿用原有参数和归档约定。V5 默认仍是原有模式，生产主机未写 registry.enabled。

## 可信度和边界
Docker 固定 sha256 镜像，--pull=never、无网络、非 root、只读根与输入、无宿主输出挂载、无 socket、无主机环境密钥，1 CPU、1536 MiB、48 PID、128 MiB tmpfs、默认900秒。新路径使用 libseccomp 禁止 execve/execveat，缺库失败关闭。无 Python 宿主执行回退。用户脚本仍能读取同次实验的所有输入，研究期不是数据可见性隔离。可信结果须独立核实，研究资料可能随私有归档离开本机。未对历史专用容器放宽权限。

静态检查只提示源码行。检测未来 shift、居中窗口、反向填充、时间、PIT、复权、退市、样本外、交易成本、整数股、敞口、现金及止损跳空线索。运行证据按有对应字段的 CSV 统计信号/成交顺序、现金恒等和连续性、股数与成本、敞口范围。相同交易日是待核查项。无法证明时点股票池、幸存者偏差、真实复权、调参独立性、止损成交顺序和实盘有效性。脚本可自行生成结果，受控计划与一般自述必须区分。未实现独立数据商验证或实盘执行。

## V151 证据
recipes/stage.py 仅在隔离 staging 下准备四个对象和内容文件。recipes/v151.py 是研究层计划文件，绝不在主机直接运行。V151 历史 ZIP 的原生源码哈希和 manifest 一致。702 文件与 OFF、R2 两份历史 cache_hashes 均匹配。1,608,030 行，2015-01-02 至 2026-10-09。11 份空表保留。对照 QQQ，文件首末之间共465个相对缺日，不能直接推断数据错误。701只请求、689只加载，另含 QQQ。DHCNL 只有8行，不能满足63日动量，v151_native_engine.py 785–826 dropna 后为空，876–885 跳过，off/run.log 第214行确认。没有补值或联网。原始仅指 V151 存档，复权来源未知，不认证其他历史版本。

四个登记对象为 V151_SNAPSHOT、V151_B、V151_B_OFF、V151_B_R2，均为 Revision 1。控制计划严格比较资金、交易、现金、执行审计和 fresh_start_summary.csv。历史总体汇总 OFF 215594.10419449516，资金曲线末行 215594.10419449513。R2 汇总 405818.2365938668。参数、Top5 和股票池采用本次登记哈希，未找到可独立证明全部依赖原始字节的同时期哈希。历史 Python 3.10.11 Windows，当前 Linux Python 3.11.18；NumPy 2.2.6、pandas 2.3.3 一致。计划使用容器内路径映射、不可用的绘图和下载占位模块，任何下载请求失败。只做编译与输入检查，不保证运行顺利。未启动历史 OFF 或 R2。

## 数据库、归档和回滚
不改 S6 表结构。V5 lab.sqlite3 复用 objects 的 dataset、strategy、plan 类型，保留 runs 和 note。内容文件存为 objects/<sha256>。测试在内存副本重复登记后回滚。生产未迁移。旧自动归档只在正常 Worker 启用时工作。沿用 archive_push 的私有仓库确认和追加检查。测试只写临时本地仓库，未验证 GitHub 远端状态、配额或权限。敏感内容检测会阻止归档；不是全量防泄漏保证。行情本体不进 Git。生产启用前须批准授权目录及允许归档的内容，检查本地 Worker 启动即触发的旧同步机制。

发布前需复核原工作树中未跟踪的 v5_r2.py、v5_r2_reconstructed.py 和本地修改。不可盲目 git add。管理员批准后在停机空队列、备份 SQLite 和对象存储的前提下，只按 staging 清单验证并追加四个对象和缺失内容，不可整库覆盖。由管理员显式开启 Registry 后统一更新 MCP 工具清单。此次没有部署、刷新连接、重启 Worker 或开启权限。
回滚优先关闭本机 Registry 开关并停止提交新任务，待队列空闲后保留所有新对象及证据。使用随附改造前副本恢复代码，云端如已发布则切回先前部署。不要 git reset 或删除历史。出现新研究记录后需保留新版归档读取器或隔离旧自动同步，旧版不能验证新格式的归档。
