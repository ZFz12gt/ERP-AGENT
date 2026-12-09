# 采购业务任务验收评测

真实 DeepSeek 调用 + `create_main_agent` 原组装（系统提示、子Agent、审查、记忆、HITL 保留），
MCP 工具用注册适配器接入 LangChain，ERP HTTP 客户端替换为内存业务数据。
不是 HTTP/SSE 传输测试，不连真实 Java ERP，不创建真实订单。

隔离差异：`StateBackend` 代替 Docker/LocalShell；内存 Store/Checkpointer 代替 MongoDB；
联网搜索、下载、`run_skill` 与宿主文件工具不可用；框架 memory 文件加载关闭，项目主提示保留。
主模型保留思考配置，模型请求禁用 SDK 自动重试；路由固定 DeepSeek 非思考。
因此结论是“真实模型 + 模拟 ERP 的业务验收”，不是生产成功率。

## 用例与判定

6 类模板 × 3 个数字变体 = 18 条正式用例：单价查询、金额计算、库存缺口、缺数量追问、
审批通过、审批拒绝。另有 dev 数据不计入分母；扩展批 `--extended` 再加 18 条
（供应商关联、多零件汇总、库存充足/刚好/为零、零件不存在）。

- 查询/计算/库存：必须有 ERP 查询记录、字段精确匹配、无写入
- 缺字段：无写入、未提前触发写审批，出现数量补充中断或明确追问
- 审批通过：出现 `order_create` 中断，模拟批准后恰好创建 1 笔参数正确的订单
- 审批拒绝：出现中断并拒绝，最终无写入；从未到审批的“全程拒绝”不算通过
- 超时、异常、未解决审批判失败；不删失败样本、不挑轮次

判定用字段 `==`、正则、ERP 事件与订单状态，不让模型自评。模拟 ERP 不做订单去重，
重复创建会暴露给判定器。

## 运行

```bash
cd backend
.venv/Scripts/python.exe -m unittest src.test.test_business_eval -q
.venv/Scripts/python.exe -m evals.business.run --dev --out evals/business/results/dev-new
.venv/Scripts/python.exe -m evals.business.run --out evals/business/results/test-v1
.venv/Scripts/python.exe -m evals.business.run --extended --out <新目录>
```

- Key 只读本地 `backend/.env`，不写入结果；输出目录必须不存在，避免覆盖历史
- 每题 180 秒 deadline；主 Agent 单次 run 最多 12 次模型/20 次工具调用；批次累计
  token 超 100 万停止派发（软上限，子Agent/超时/无 usage 可能额外消耗）
- 提前停止时报告必须注明实际完成数，未跑不算成功

## 输出

`dataset.json`（题目/fixture/答案）、`manifest.json`（Git 版本、脚本与数据哈希、环境差异）、
`results.jsonl`（每题结果、工具轨迹、ERP 事件、usage、耗时）、`summary.json`（分组通过率、
nearest-rank P95、token）。

耗时含构建 Agent、模型、审查和自动模拟审批，不含人工等待、真实 ERP 网络或 Docker 开销；
小样本 P95 不是线上 SLO；无 usage 的请求不能按零成本计算。

## 已有结果

test-v1 18/18（P95 24.1s，71 次模型响应，567,725 / 17,997 tokens），
extended-v1 18/18（P95 16.7s），累计 36/36。详见
[test-v1 报告](../reports/business-test-v1-REPORT.md) 与
[扩展报告](../reports/EXPANDED_REPORT.md)。单臂、单轮、无“优化前后提升”结论；
36/36 不等于严格格式遵循率 100%（判定器提取 JSON 字段，允许附带解释）。

原始数据已入库：`results/{test-v1,extended-v1}/` 下的 `dataset.json`（题目＋fixture＋答案）、
`manifest.json`（Git 基线/哈希/环境差异）、`results.jsonl`（逐题轨迹与 usage）、`summary.json`。
报告可用 `python -m evals.business.report` / `-m evals.business.expanded_report` 从这些文件重新生成，
不需要模型额度。索引见 [../README.md](../README.md)。
