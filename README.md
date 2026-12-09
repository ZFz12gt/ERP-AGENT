# ERP 智能采购助手

[![CI](https://github.com/ZFz12gt/ERP-AGENT/actions/workflows/ci.yml/badge.svg)](https://github.com/ZFz12gt/ERP-AGENT/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](backend/requirements.txt)
[![Next.js 16](https://img.shields.io/badge/Next.js-16-black.svg)](frontend/package.json)
[![tests](<https://img.shields.io/badge/tests-158%20passed-brightgreen.svg>)](backend/src/test)

基于 DeepAgent + LangGraph + MCP 的摩托车零部件采购 Agent。按 Harness Engineering 的
**Planning → Executing → Review → Result** 组织执行，前端实时展示阶段、待办、工具调用与审批中断。

| 一次完整对话：阶段条 + 工具卡片 + 评审通过 | HITL 人工审批：中断、校验字段、批准/拒绝 |
|---|---|
| <img src="docs/images/chat.png" width="460"> | <img src="docs/images/approval.png" width="460"> |

<details>
<summary>欢迎页 / 能力入口</summary>

<img src="docs/images/welcome.png" width="880">
</details>

## 功能

- 供应商查询/分析、零部件检索、库存预警与出入库、采购订单全生命周期
- 订单创建/修改/状态变更走 HITL 人工审批；缺字段时弹补充信息表单
- 26 种图表、Markdown/HTML/CSV/JSON 文档、沙箱文件下载
- 子Agent 委派（采购分析 / 订单）；用户记忆（稳定偏好 + 情节摘要）
- 技能渐进披露：目录先入上下文，正文/资源按需读取，声明了 `runtime` 的技能可在沙箱内受控执行
- MongoDB 持久化；无 MongoDB 时可显式降级为本地 JSON + 内存

## 技术栈

| 层       | 技术                                                                                   |
| -------- | -------------------------------------------------------------------------------------- |
| LLM      | OpenAI 兼容端点，默认 DeepSeek（`ChatDeepSeek`，主 Agent 开思考，grader/路由关思考） |
| Agent    | DeepAgent 0.7.x + LangGraph 1.2+（中断/恢复、子Agent、checkpoint）                     |
| 工具协议 | FastMCP + SSE，23 个 ERP 工具，统一返回信封                                            |
| Web      | FastAPI + Uvicorn，SSE 流式响应                                                        |
| 前端     | Next.js 16 + React 19 + TailwindCSS 4                                                  |
| 存储     | MongoDB（Motor/PyMongo）+ LangGraph MongoDBSaver / MongoDBStore                        |
| 沙箱     | Docker SDK，只读根文件系统 + tmpfs + seccomp 等加固                                    |
| 图表     | Matplotlib + Pandas                                                                    |

## 架构

```
Next.js :3000 ──HTTP/SSE──> FastAPI :8000
                            ├─ chat.py（SSE）· history.py（会话 CRUD）· agent_loader.py（多用户会话）
                            ├─ MongoStorage / MongoDBSaver / MongoDBStore
                            └─ DeepAgent（1 主 + 2 子 Agent，12 个中间件）
                                  ├─ CompositeBackend：Docker 沙箱（默认）+ /memories/ → Store
                                  ├─ 37 个显式工具：23 MCP + 14 自定义
                                  └─ MCP Client ──SSE──> FastMCP :9000 ──REST──> Java ERP :8081
```

## 核心机制

### Harness 工作流与审查

- 阶段（`phase`）、计划（`plan`）、评审结果（`review_result`）是 graph state 字段，由
  `HarnessPhaseMiddleware` / `ReviewExecutionGate` 写入，随 checkpoint 持久化，并通过 SSE
  `phase` / `todo_update` / `review_result` 下发，不是前端猜测。
- 审查配置在 `backend/src/agent/harness_config.yaml`：`review.mode`（auto/always/never）、
  `review.strategy`（hybrid/rules）、`max_iterations`、`model`。
- 混合路由只路由一次：明确问候/纯概念问答跳过；明确复核/业务/写操作由规则触发；模糊请求才调
  DeepSeek（最近 6 条消息 + 计划摘要，关思考、最多 400 token、8 秒超时、不重试），
  超时、格式非法或 `uncertain` 一律保守进入评审。
- 执行结束后、grader 运行前，按本轮工具记录升级免审决定：工具错误、多工具/多来源、写操作、
  子任务委派。写操作或委派后只做单轮 grader，失败不重放整轮；只读任务保留有限次重审。
- `never` 关闭自动评审但不关闭 HITL；调用方显式传入 rubric 时保留其标准。

### 中间件栈（`create_main_agent` 注册顺序）

| #  | 中间件                          | 职责                                         |
| -- | ------------------------------- | -------------------------------------------- |
| 1  | SandboxHealthMiddleware         | 沙箱健康检查 + 重建 + 文件回填               |
| 2  | HarnessPhaseMiddleware          | 阶段状态机 + 规则/模型混合路由 + rubric 注入 |
| 3  | ContextInjectionMiddleware      | 用户上下文注入                               |
| 4  | WarmMemoryMiddleware            | 注入偏好 + 最近 N 条情节（带缓存，写入失效） |
| 5  | ProgressiveSkillsMiddleware     | 技能目录（元数据）渐进披露                   |
| 6  | SkillsSyncMiddleware            | 技能文件到沙箱的增量同步                     |
| 7  | MemoryUpdateMiddleware          | 偏好合并 + 情节归档（`after_agent`）       |
| 8  | SandboxCircuitBreakerMiddleware | 沙箱熔断（连续失败后暂停重建）               |
| 9  | SafeRubricMiddleware            | 基于框架 RubricMiddleware 的 grader 评审     |
| 10 | ReviewExecutionGate             | 按工具记录升级评审（逆序先于 grader 执行）   |
| 11 | ModelCallLimitMiddleware        | 模型调用上限（默认 50）                      |
| 12 | ToolCallLimitMiddleware         | 工具调用上限（默认 30）                      |

DeepAgents 还会自动加入文件系统、Todo、子Agent、摘要压缩等内置中间件。

### 工具（默认 37 个显式注册）

- **23 个 MCP 工具**：供应商 5 / 零部件 5 / 订单 7 / 库存 6
- **8 个自定义工具**：`generate_chart`、`web_search`、`web_fetch`、`request_order_info`、
  `download_sandbox_file`、`list_sandbox_files`、`generate_document`、`generate_table_report`
- **2 个记忆工具**：`read_memory`、`remember`（`MEMORY_TOOLS_ENABLED=false` 时不注册）
- **4 个技能工具**：`list_skills`、`read_skill`、`read_skill_resource`、`run_skill`

以上不含框架自动提供的文件/执行/规划/委派工具。MCP 工具在首次构建 Agent 时经 SSE 加载并缓存 5 分钟。

工具返回统一信封 `{ok, code, error_type, message, hint, data, meta, artifacts}`（空字段不输出），
实现在 `backend/src/mcp_server/tool_result.py`：

- 错误分 `param`（参数错，模型自己改）/ `business`（ERP 拒绝）/ `system`（链路异常）三层，各带 `hint`
- 输出预算 3000 token / 8000 字符：先压分页，再截字段，最后头尾预览，每层都保证 JSON 可解析
- 耗时只进日志；分页接口在 `meta` 给 `total/returned`

### Docker 安全沙箱

```
1. --read-only          根文件系统只读
2. --tmpfs              /workspace 1g(exec，pip 扩展到此处) /tmp 256m(noexec) /skills 128m
3. --memory/--cpus      512m / 1.0 CPU
4. --pids-limit         256
5. --network            bridge（可配 none）
6. --cap-drop ALL       只补 CHOWN/SETUID/SETGID/DAC_OVERRIDE
7. --security-opt       seccomp 白名单 + no-new-privileges
```

创建失败默认 fail-closed（`SANDBOX_ALLOW_BASIC_FALLBACK=false`）。生命周期为五态
（WARM → CLAIMED → CACHED，或 CREATING → DESTROYED）：后端启动时按
`SANDBOX_WARM_POOL_SIZE`（默认 1）预热，用户→容器映射写入 MongoDB，重启可恢复，
空闲 30 分钟回收，健康检查失败自动重建。

### HITL 人工审批

`order_create`、`order_update`、`order_update_status` 触发 `interrupt_on` 中断；前端审批卡
批准/拒绝后调 `POST /api/chat/{thread_id}/resume` 恢复。`request_order_info` 负责缺字段追问。
子Agent YAML 声明了审批的工具会被启动审计，未包含在 `INTERRUPT_ON_TOOLS` 时打 ERROR 日志。

### 子Agent

`backend/src/agent/subagents/configs/` 下 YAML 声明工具集、提示词、输出与委派协议：

- `procurement-analyst`：数据分析 + 图表
- `procurement-order`：订单创建/修改/状态变更

### 记忆（单层）

| 内容                                | 存储                                              | 上限/策略                                               |
| ----------------------------------- | ------------------------------------------------- | ------------------------------------------------------- |
| 稳定偏好（输出格式/图表/货币/语言） | `("user-preferences", user_id)`                 | 每轮注入；规则抽取，零 LLM 调用                         |
| 显式备注（`remember`）            | 同一偏好文档的 `notes`                          | 最多 20 条，注入 3 条，同 key 覆盖                      |
| 情节摘要                            | `("memories", user_id, "episodic")`，一会话一条 | 每人最多 200 条，注入最近 5 条（7 天内，单条 160 字符） |
| 更早历史                            | 同一 Store                                        | `read_memory` 按需检索（子串/二元组命中，非 BM25）    |

注入文本按 `MEMORY_WARM_CACHE_SECONDS`（默认 60s）缓存、写入即失效，体积与存储条数无关。
写入是一次读-改-写，不是事务。当前会话状态由 checkpointer 管理，与记忆模块无关。
实现：`memory/keeper.py`（唯一读写口）、`extractor.py`、`namespaces.py`、`config.py`，
中间件 `middlewares/warm_memory.py` / `memory_update.py`，工具 `tools/memory_tools.py`。

### Skills

技能只来自仓库 `backend/src/skills`（8 个，其中 `web-scraper`、`web-content-fetcher` 声明了
`runtime`）。模型先看到限长元数据目录，再用 `read_skill` / `read_skill_resource` 按需读取正文与资源；
`run_skill` 只接受技能声明的入口和参数名，路径/解释器/超时来自技能文件，调用方只能填值：

```yaml
runtime:
  entry: scraper.py
  interpreter: python
  timeout: 90
  params:
    url: {type: string, required: true}
  artifacts: [/output/scraped.json]
```

无容器沙箱时默认拒绝执行；本地演示需显式 `SKILL_ALLOW_LOCAL_EXECUTION=true`（脚本将拥有宿主权限）。
自检：`python -m evals.skills.lint`。细节见 [docs/PROGRESSIVE_SKILLS.md](docs/PROGRESSIVE_SKILLS.md)。

### 持久化

| 数据                                                | 实现             | 位置                                                                    |
| --------------------------------------------------- | ---------------- | ----------------------------------------------------------------------- |
| 会话列表 / 展示消息 / 阶段 trace                    | `MongoStorage` | `erp_agent.conversations` / `display_messages` / `harness_traces` |
| Graph checkpoint（消息、todos、phase、file 状态等） | `MongoDBSaver` | `checkpointing_db.checkpoints` / `checkpoint_writes`                |
| 跨会话 Store（偏好、情节、`/memories/` 文件）     | `MongoDBStore` | `erp_agent.langgraph_store`                                           |

MongoDB 连不上时默认启动失败，避免静默降级；设置 `STORAGE_ALLOW_LOCAL_FALLBACK=true` 后
会话/消息落 `backend/.data/state.json`，checkpointer 与 Store 退化为内存（重启即丢）。

## API

| 方法   | 路径                                  | 说明                                                                     |
| ------ | ------------------------------------- | ------------------------------------------------------------------------ |
| POST   | `/api/chat/stream`                  | SSE 流式对话（`message` / `user_id` / `username` / `thread_id`） |
| POST   | `/api/chat/{thread_id}/resume`      | 中断恢复（`resume.decisions`）                                         |
| GET    | `/api/chat/{thread_id}/state`       | 是否处于中断                                                             |
| GET    | `/api/chat/{thread_id}/history`     | 展示消息历史                                                             |
| GET    | `/api/history?user_id=`             | 会话列表                                                                 |
| GET    | `/api/history/{thread_id}/messages` | 指定会话消息                                                             |
| DELETE | `/api/history/{thread_id}`          | 删除会话                                                                 |
| GET    | `/api/download/{filename}`          | 下载生成文件                                                             |
| GET    | `/health`                           | 健康检查                                                                 |

SSE 事件：`thinking`、`token`、`phase`、`todo_update`、`tool_start`、`tool_args`、`tool_result`、
`tool_end`、`review_result`、`interrupt`、`done`、`error`。

## 快速启动

### 一键脚本（bash，Windows Git Bash / WSL 可用）

```bash
./start_local.sh                                     # 用 backend/.env 的模型；无 .env 则官方 deepseek-flash
./start_local.sh qwen3.5-9b http://127.0.0.1:8080/v1  # 换模型/端点（自建、代理都行）
./start_local.sh --demo --with-frontend              # 假 ERP + 后端 + 前端，无需真实 ERP
./start_local.sh --with-frontend                     # 连前端一起起
./start_local.sh --docker                            # 打开 Docker 沙箱（图表/文档需要）
./start_local.sh --stop                              # 停 9000/8000/3000/8081
```

脚本先自检端点与模型名，只导出环境变量，不改 `backend/.env`。默认 `warm_pool=0`（不起沙箱）。
`--demo` 起的是 `demo/mock_erp.py`：虚构的火花塞/刹车片供应商与库存，只实现工具真正调用的那几个接口，
用于在没有 ERP 后端的环境跑通「查询 → 分析 → 审批 → 下单」。

配置来源优先级：命令行参数 > `LLM_MODEL`/`LLM_BASE_URL` > `backend/.env` > 官方默认；
Key 取 `DEEPSEEK_API_KEY` > `backend/.env`。官方端点会自动设 `LLM_THINKING=0`（它不认识 thinking 参数）。

### 手动启动

环境：Python 3.11+、Node.js 18+、MongoDB 6.0+（或允许本地降级）、Docker Desktop（沙箱/图表需要）。

```bash
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt   # WSL/Linux: .venv/bin/python
cp .env.example .env                                          # 填 DEEPSEEK_API_KEY 等
```

```bash
# 1) MongoDB（或设置 STORAGE_ALLOW_LOCAL_FALLBACK=true 用本地文件）
docker run -d --name mongodb -p 27017:27017 mongo:6.0

# 2) MCP Server（:9000）
cd backend && .venv/Scripts/python.exe -m src.mcp_server.server_main

# 3) 后端（:8000，启动时初始化存储并预热沙箱）
cd backend && .venv/Scripts/python.exe -m src.api_view.web_main

# 4) 前端（:3000）
cd frontend && npm install && npm run dev
```

MCP Server 要先于**第一条对话**就绪：Agent 在首次请求时构建，此时才加载 23 个 MCP 工具。
详见 `backend/.env.example`（记忆窗口、MCP 输出预算、沙箱、Langfuse 等开关）。

## 评测（本地实测）

模型 `deepseek-v4.1-flash`（OpenAI 兼容端点）+ 模拟 ERP，非线上成功率。

| 项目            | 结果                                                                                                  | 口径                                                                                |
| --------------- | ----------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| 业务验收 36/36  | test-v1 18/18、extended-v1 18/18，12 类场景 × 3 个参数变体                                           | 141 次模型响应，input 1,096,155 / output 30,689 tokens，缺 usage 0；审批前写入 0 次 |
| Skills 渐进披露 | full 与 index 均 45/46；system prompt 6,441 → 1,430 字符，tokens 129,190 → 28,516                   | 46 条任务，单模型单轮                                                               |
| 记忆注入        | 10/100/300 条记忆注入均为 868 字符                                                                    | 字符数，不是 token                                                                  |
| 记忆检索 R@5    | 默认上限 200：50/200 条为 1.000；500 条只剩 200 条，R@5 0.067；上限放到 500 后回到 1.000（MRR 0.983） | 合成数据 30 条查询                                                                  |

报告由脚本从 `results.jsonl` 生成，判定用字段/事件精确比对，不让模型自评。
**原始数据随仓库发布**（`backend/evals/**/results/`：dataset / manifest / results.jsonl / summary，
无密钥、无真实客户数据），报告可用 `python -m evals.business.report` 等命令从数据重新生成，不花额度。
索引见 [evals/README.md](backend/evals/README.md)，业务口径见
[业务评测说明](backend/evals/business/README.md)、
[验收报告](backend/evals/reports/business-test-v1-REPORT.md)、
[扩展报告](backend/evals/reports/EXPANDED_REPORT.md)。

## 测试

```bash
cd backend
.venv/Scripts/python.exe -m unittest discover -s src/test -v    # 单元/回归（不需要真实模型/Mongo/Docker）
.venv/Scripts/python.exe -m evals.skills.lint                   # 技能自检
.venv/Scripts/python.exe -m evals.skills.run --budget-only      # 披露成本
.venv/Scripts/python.exe -m evals.memory.run                    # 记忆检索
.venv/Scripts/python.exe -m evals.business.run --out <新目录>    # 业务验收（需 Key，目录必须不存在）
```

## 目录结构

```
backend/
├─ requirements.txt / requirements-observability.txt
├─ evals/                  # business / memory / skills / observability 脚本与报告
└─ src/
   ├─ agent/               # 组装、Harness、审查策略、技能披露、可观测性
   │  ├─ main_agent.py     # create_main_agent()
   │  ├─ config.py         # LLM/沙箱/调用上限/HITL 工具
   │  ├─ harness_config.yaml
   │  ├─ backends/         # Docker 沙箱、五态管理、代理
   │  ├─ middlewares/      # 自定义中间件
   │  ├─ tools/            # 图表/文档/搜索/HITL/记忆/MCP 客户端
   │  ├─ subagents/        # YAML 子Agent
   │  └─ memory/           # 记忆读写口 + 系统提示词
   ├─ api_view/            # FastAPI、存储适配、MongoDB Store
   ├─ mcp_server/          # 23 个 ERP 工具 + 返回信封
   ├─ skills/              # 技能文件
   └─ test/                # 158 个单元/回归测试，不需要真实模型/Mongo/Docker
frontend/src/              # app / components / hooks / lib
demo/mock_erp.py           # 演示用假 ERP（虚构数据，仅用于本地跑通链路）
docs/                      # 可观测性、技能等专题说明
.github/workflows/ci.yml   # 后端单测 + 前端构建
```

## 开发指引

- 改系统提示词：`backend/src/agent/memory/prompts.py`；运行时记忆手册：同目录 `AGENTS.md`
- 加工具：`backend/src/agent/tools/` 新建并在 `main_agent.py` 注册
- 加/改中间件：`backend/src/agent/middlewares/`，在 `main_agent.py` 中间件栈插入（顺序有意义）
- 改子Agent：`backend/src/agent/subagents/configs/*.yaml`
- 改审查策略：`backend/src/agent/harness_config.yaml` + `review_policy.py`，改后重启后端
- 文档：`docs/`；接口/字段细节以代码为准

## 局限

- 评测用的是本地模拟 ERP，数字不代表线上成功率
- 记忆写入是读-改-写，不是事务；多实例并发下可能丢更新
- 记忆检索是子串/二元组匹配，不是 BM25 或向量检索
- 子 Agent 只有 2 个（采购分析 / 订单），按需再加
- `web_search` 依赖端点的 Responses API `web_search` 工具，官方 DeepSeek 未开放

## License

[MIT](LICENSE)
