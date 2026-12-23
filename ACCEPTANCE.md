# ChatGPT 验收指令

仅在管理员批准研究目录与归档边界、本机完成注册、云端与本地版本一致、ChatGPT 刷新工具后使用。未启用时应返回 REGISTRY_NOT_ENABLED，旧连接若没有新工具应直接停止。

```text
请只使用 Kevin Quant Research V5.0 MCP。执行生产只读验收。不要使用 ChatGPT 文件库、历史消息、其他工具或本地替代数据。

不得创建实验、提交任务、写笔记、注册或刷新目录、执行代码、推送、修改数据或操作实盘。工具缺失或失败请报告真实错误码、trace_id（如有）并停止，不能推算缺失结果。

依次调用
1. system_status()，queue_status()，resource_status()，确认授权及服务状态。
2. list_engines(offset=0)，确认原有 V112_H30_V5、V172A_A_BASE、V114A_R2、V114A_R2_RECONSTRUCTED、PYTHON。
3. list_environments()，记录真实 image ID。
4. search_research_files(keyword="v151_r2_execution_causality")，inspect_archive(file_id=上一步实际结果)，确认历史 ZIP 存在。
5. list_datasets(offset=0)，search_datasets(keyword="V151")，inspect_dataset(dataset_id="V151_SNAPSHOT",revision=1,offset=0)。
6. verify_dataset(dataset_id="V151_SNAPSHOT",revision=1)，必须 verified=true 且 checked=702。不得逐个调用 get_file_hash。
7. inspect_data_coverage(dataset_id="V151_SNAPSHOT",revision=1,symbol="DHCNL")，read_dataset(dataset_id="V151_SNAPSHOT",revision=1,symbol="DHCNL",offset=0)。确认8行历史数据。不要补行情。
8. list_strategies()，inspect_strategy(strategy_id="V151_B",revision=1)，verify_strategy(strategy_id="V151_B",revision=1)，read_strategy_source(strategy_id="V151_B",revision=1,offset=0)。预期7个文件，主源码 SHA256 为 cd0f1cf6b1635e4f1f8cb9d8f8c4bf9b15bb55264fb563ea3e9983a54ecd1e36。
9. list_plans()，inspect_plan(plan_id="V151_B_OFF",revision=1)，inspect_plan(plan_id="V151_B_R2",revision=1)。两份计划的 pins.data、pins.strategy、pins.environment 应与实际对象相同。R2 的 requires 必须精确等于 OFF 的 fingerprint。分别核对区间 2020-01-02 至 2026-10-09、本金 10000、最大敞口95%、H30 30%、B_open_exposure。
10. OFF 的 expected 应覆盖 1702 行资金、413 行平仓、836 行现金、422 行执行以及1行单次摘要。历史 v151_summary.csv 的 OFF 215594.10419449516 与资金曲线 215594.10419449513 分列。R2 汇总 405818.2365938668。以上是历史目标，不能当作本次复现结果。
11. research_history(kind="jobs",offset=0)，research_history(kind="finding",offset=0)，research_history(kind="note",offset=0)，get_research_memory(experiment_id="E000")，lab_history()。需要时按 next_offset 继续。只汇报计数和是否可读，不披露笔记正文。
12. 如状态有归档字段，分别报告本地归档、私有仓库验证、远端 SHA 和时间。没有证据则标注未验证，不得为验证而主动上传。

输出各工具实际状态，区分历史证据、只读权限、写入及执行未测、历史基准未运行。完成后停止。
```
