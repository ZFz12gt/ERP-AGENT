# ERP 智能采购助手 — Harness Engineering 架构

> 基于 DeepAgent + LangGraph + MCP 协议的摩托车零部件采购智能助手，严格遵循 **Harness Engineering** 架构思想（Planning → Executing → Review → Result）。

---

## 项目简介

本项目是一个面向摩托车零部件采购管理场景的 **AI Agent 系统**。通过 DeepSeek 模型驱动的智能体，与已部署的 Java ERP 后端进行交互，实现：

- 供应商智能分析（信用评级、供货能力对比）
- 采购订单全生命周期管理（创建/修改/审批）
- 库存预警与出入库管理
- 零部件搜索与供应商关联查询
- 数据可视化图表生成（26 种图表类型）
- 结构化文档输出（Markdown/HTML/CSV/JSON）
- 人工审批流程（HITL — Human-in-the-Loop）

---

## Skills：从说明书变成可执行零件

- `SKILL.md` 可声明 `runtime`（入口脚本、解释器、超时、参数 schema、产物路径）。模型只能选技能和填参数，脚本路径与参数名都来自技能文件；多传未声明参数、类型不符、入口越出技能目录一律拒绝且不执行。输出截断 20,000 字符，返回 `exit_code/success/duration_ms/artifacts`。Docker 模式在容器内执行，LocalShell 模式用当前解释器跑同一脚本。
- 只有 `runtime` 声明合法的技能标 `runnable=true`，模型据此决定 `run_skill` 还是只用文字指导。
- 自检：`python -m evals.skills.lint` 校验 frontmatter、入口文件、正文引用、参数声明与脚本 `--flag` 是否对得上，非 0 退出码可直接进 CI。
- 技能只来自仓库 `src/skills`；写入方全部移除后，用户技能 Store 链路（安装/恢复/同步）一并删除，执行统一走 `run_skill`。

实现与限制见 [Skills 渐进披露说明](docs/PROGRESSIVE_SKILLS.md)。

## 评测与实测结果（2026-11-23）

模型 `deepseek-v4.1-flash`（OpenAI 兼容端点），本地合成样本 + 模拟 ERP，不是线上成功率。

### 业务自动验收 36/36

| 批次 | 覆盖场景 | 通过 | P95 |
|---|---|---:|---:|
| `test-v1` | 单价查询 / 金额计算 / 库存缺口 / 缺数量追问 / 审批通过 / 审批拒绝 | 18/18 | 24.1s |
| `extended-v1` | 关联供应商 / 库存充足 / 刚好够用 / 零库存 / 零件不存在 / 多零件合计 | 18/18 | 16.7s |
| 合计 | 12 类场景 × 3 个参数变体 | **36/36** | 17.8s |

- 141 次模型响应，input 1,096,155 / output 30,689 tokens，缺 usage 的响应 0 次
- 审批前写入 0 次；审批拒绝后写入 0 次；审批通过场景重复订单 0 次
- 判定是确定性的：`judge()` 用 `==` 和正则比对结构化字段、ERP 事件与订单状态，不让模型自评
- 报告由脚本从 `results.jsonl` 生成，不是手写：`python -m evals.business.report` / `expanded_report`

### Skills 渐进披露 A/B（46 条任务，同模型两臂）

| 对照臂 | 选择正确 | system prompt | tokens |
|---|---:|---:|---:|
| full（全量注入正文） | 45/46 | 6,441 字符 | 129,190 |
| index（只给目录 + 按需读取） | 45/46 | 1,430 字符 | **28,516** |

准确率持平，token 约为 1/4.5。两臂错的题不同（report-generator / web-scraper），单模型单轮，不作统计结论。

### 组件回归与记忆

- 沙箱/隔离离线回归 6 项、记忆集成回归 7 项全过（`python -m evals.business.component_metrics`）
- 注入体积与存储条数无关：10/100/300 条合成记忆，注入均为 868 字符（字符数，不是 Token）
- 记忆检索 Recall@5（合成数据，30 条查询，一半只给属性不给 ID）：默认上限 200 下 50/200 条均为 **1.000**；500 条时 93% 已被硬删，R@5 落到 **0.067** —— 瓶颈是容量上限而不是检索算法（把上限放到 500 后 R@5 回到 1.000，MRR 0.983），所以没再叠加 BM25 或语义索引层。数据见 `backend/evals/memory/recall-v1.json`，复现：`python -m evals.memory.run`

### 真实链路实测

- MCP Server 走真实 SSE 加载 **23 个工具** → 主 Agent 37 工具 / 2 子 Agent / 12 中间件
- HITL：`order_create` 中断 → 拒绝后工具未执行且无写入；批准后执行并收尾（`interrupted=false`）
- Docker 加固沙箱：seccomp 等七层参数创建成功，matplotlib 出图 36 KB，下载回宿主机与 `/api/download/{filename}` 字节一致
- MongoDB：后端进程重启后 history 可读，重启前的中断会话可继续 resume

以上均为本地有限样本结果，不代表线上 SLA、真实 ERP 全链路或泛化成功率。

## 技术栈

| 层级 | 技术 | 说明 |
|------|------|------|
| **LLM** | OpenAI 兼容端点（默认 DeepSeek） | 对话、grader、联网搜索共用；实测用 `deepseek-v4.1-flash` |
| **审查路由** | DeepSeek（规则 + 模型两级） | 规则命中即定；模糊请求才调模型，共 Key、关思考、400 token |
| **可观测性** | Langfuse（可选，默认关闭） | 元数据追踪、Token 用量与验收评分；不采集对话正文 |
| **Agent 框架** | DeepAgent + LangGraph | 状态图引擎，支持中断/恢复/子Agent |
| **MCP 协议** | FastMCP + SSE | Agent ↔ ERP 的工具桥接层 |
| **Web 框架** | FastAPI + Uvicorn | SSE 流式响应 |
| **前端** | Next.js 16 + React 19 + TailwindCSS 4 | 流式对话 UI + 中断交互 |
| **数据库** | MongoDB (Motor/Pymongo) | 会话/消息/Store 持久化 |
| **沙箱** | Docker SDK + 7 层安全防护 | 隔离代码执行环境 |
| **图表** | Matplotlib + Pandas | 26 种图表生成 |
| **语言** | Python 3.11+ / TypeScript | 后端 Python，前端 TypeScript |

---

## 系统架构

```
┌─────────────────────────────────────────────────────────────────┐
│                    Frontend (Next.js :3000)                       │
│              SSE 流式对话 + HITL 中断交互 + 历史管理              │
└────────────────────────────┬────────────────────────────────────┘
                             │ HTTP / SSE
┌────────────────────────────▼────────────────────────────────────┐
│              Backend API (FastAPI :8000)                          │
│   chat.py (SSE流) + history.py (会话CRUD) + agent_loader.py      │
│   MongoDBStore + MongoDBSaver (生产级持久化)                      │
└────────────────────────────┬────────────────────────────────────┘
                             │
┌────────────────────────────▼────────────────────────────────────┐
│              Agent Core (DeepAgent)                               │
│  ┌──────────┐ ┌───────────────┐ ┌─────────────┐ ┌────────────┐ │
│  │ LLM      │ │ Composite     │ │ 中间件栈     │ │ 2 子Agent  │ │
│  │ DeepSeek │ │ Backend       │ │ (自定义 +    │ │ analyst    │ │
│  │          │ │ (Docker+Store)│ │ 框架内置)    │ │ order      │ │
│  └──────────┘ └───────────────┘ └─────────────┘ └────────────┘ │
│  ┌─────────────────────────────────────────────────────────────┐│
│  │ Tools: 23 MCP + 14 Custom = 37 个显式工具（默认）             ││
│  │ chart(26种) + web_search + web_fetch + hitl_tools               ││
│  │ + download_sandbox_file + document_generator                  ││
│  │ + read_memory/remember + list_skills/read_skill(_resource)    ││
│  │ + run_skill（仅容器沙箱，或 SKILL_ALLOW_LOCAL_EXECUTION=true） ││
│  └─────────────────────────────────────────────────────────────┘│
└────────────────────────────┬────────────────────────────────────┘
                             │ MCP (SSE)
┌────────────────────────────▼────────────────────────────────────┐
│              MCP Server (FastMCP :9000)                           │
│   suppliers(5) + parts(5) + orders(7) + inventory(6) = 23 tools │
└────────────────────────────┬────────────────────────────────────┘
                             │ HTTP REST
┌────────────────────────────▼────────────────────────────────────┐
│              Java ERP 后端 (:8081)                                │
│              http://localhost:8081（可替换为你的 ERP 地址）         │
└─────────────────────────────────────────────────────────────────┘
```

---

## 核心功能

### 1. Harness 工作流（Planning → Executing → Review → Result）
Agent 严格遵循四阶段工作流：
- **Planning**：分析用户意图，生成任务规划（前端展示 TodoList）
- **Executing**：调用 MCP 工具 / 沙箱执行代码 / 委派子Agent
- **Review**：按需审查执行结果，验证数据完整性（问候、感谢和纯概念问答默认跳过 grader；查询、分析、下单等业务任务自动启用）
- **Result**：结构化输出最终结果

审查策略配置在 `backend/src/agent/harness_config.yaml`。`review.mode` 支持 `auto`（默认）、`always` 和 `never`；`review.strategy` 默认 `hybrid`，也可切换为 `rules` 保留纯规则入口。

#### 混合审查路由

- 明确问候、单一概念定义且没有待办任务时直接跳过；明确复核、业务处理或写操作请求由规则触发。
- 模糊请求由 `review_policy.py` 的 `build_review_router` 调 DeepSeek 做前置判断，输入最近 6 条截断消息及计划、待办摘要，输出 `skip/review/uncertain`、任务类型、简短理由和受限检查项。与主对话共用现有 Key，关闭思考，最多输出 400 token，不自动重试，异步入口总等待上限 8 秒，HTTP 请求也设超时。
- 每次图调用只在入口路由一次，不因 Grader 重做重复路由；超时、格式不合法或 uncertain 保守进入评审。此调用有额外成本，不计入主 Agent 的 ModelCallLimit，单独以次数、超时及输出上限约束。
- 执行结束、Grader 运行前再次检查本轮工具记录：工具错误、多工具/多来源调用、写操作与子任务委派可以升级原先的免审决定。当前是保守信号规则，不宣称能够自动识别所有事实冲突。
- 固定业务底线不可由路由模型改写，模型只选择预定义的计算、来源、约束、比较、产物检查项。图表和完整报告不再作为所有分析任务的强制交付物。
- 调用写入、执行类工具，或委派可能隐藏写操作的子任务后，只进行单轮 Grader 评审，失败不自动重放整轮任务。只读任务保留有限次修改重审。这是评审循环防重放，不代替业务幂等和执行前 HITL。
- `never` 明确关闭自动评审（执行信号也不升级），但不关闭 HITL；调用方显式传入 rubric 时保留其评审标准。
- `review_decision` 保存判断来源和升级信号，写入 Harness trace；内部路由模型输出不作为前端回答流发送。

修改配置后重启后端。需要快速对照旧规则时设置 `strategy: rules`；执行信号升级仍保留。

```bash
cd backend
.venv/Scripts/python.exe -m unittest src.test.test_hybrid_review -v
```

新增 15 项回归测试，覆盖模型路由、超时降级、执行升级、跨轮状态清理、HITL 恢复、写操作防重放和只读任务有限重审。

### 2. Docker 安全沙箱（7 层防护）
```
1. --read-only          文件系统只读
2. --tmpfs              可写区域：/workspace 1g(exec)、/tmp 256m(noexec)、/skills 128m
3. --memory="512m"      内存上限
4. --cpus="1.0"         CPU 上限
5. --network bridge     网络隔离/受限
6. --cap-drop ALL       移除所有 Linux Capability
7. --security-opt       seccomp 系统调用白名单
```
Python 依赖装到 `/workspace/python-packages`（pip 默认阿里云镜像），不写只读根目录。
`/workspace` 必须显式带 `exec`：pip 装进去的 C 扩展（numpy 等）要 mmap，
Docker 给 tmpfs 默认补的 `noexec` 会让它们加载失败。

### 3. 沙箱五态生命周期管理
```
预热池(WARM) → 认领(CLAIMED) → MongoDB缓存(CACHED)
     ↑                              │
     │ 补充预热                      │ 故障/超时
     │                              ↓
  新建(CREATE) ←────────────── 销毁(DESTROY)
```

### 4. HITL 人工审批
- 订单创建/更新触发 `interrupt_on` 中断
- 前端展示审批卡片，用户批准后恢复执行
- 缺少字段时触发信息补充中断

### 5. 子Agent 委派
- **procurement-analyst**：采购分析师（数据分析 + 图表生成）
- **procurement-order**：订单专家（订单 CRUD + 审批流程）

### 6. 项目显式注册的中间件栈
| # | 中间件 | 职责 |
|---|--------|------|
| 1 | SandboxHealthMiddleware | 沙箱健康检查 + 自动重连 |
| 2 | HarnessPhaseMiddleware | 阶段状态机 + 规则与模型混合路由 |
| 3 | ContextInjectionMiddleware | 用户上下文注入（工厂模式隔离） |
| 3.5 | WarmMemoryMiddleware | 注入用户记忆（偏好 + 最近 N 条情节），按 `MEMORY_WARM_CACHE_SECONDS` 缓存 |
| 3.8 | ProgressiveSkillsMiddleware | 技能目录渐进披露（先目录，正文与资源按需读取）+ `run_skill` 执行契约 |
| 4 | SkillsSyncMiddleware | 技能文件夹级增量同步 |
| 5 | MemoryUpdateMiddleware | 偏好合并写入 + 情节摘要归档（写后失效注入缓存） |
| 8 | SandboxCircuitBreakerMiddleware | 沙箱熔断器（三态模型） |
| 9 | SafeRubricMiddleware | 基于框架 RubricMiddleware 审查；写操作后禁止自动重放 |
| 10 | ReviewExecutionGate | 根据本轮工具记录升级评审，after_agent 逆序下先于 Grader 执行 |
| 11 | ModelCallLimitMiddleware | 模型调用次数限制 |
| 12 | ToolCallLimitMiddleware | 工具调用次数限制 |

### 7. 默认 37 个显式注册工具
- **23 个 MCP 工具**：供应商(5) + 零部件(5) + 订单(7) + 库存(6)
- **8 个自定义工具**：generate_chart, web_search, web_fetch, request_order_info, download_sandbox_file, list_sandbox_files, generate_document, generate_table_report
- **2 个记忆工具**：read_memory、remember；`MEMORY_TOOLS_ENABLED=false` 时不注册。
- **4 个技能工具**：list_skills、read_skill、read_skill_resource（渐进披露）+ run_skill（执行声明了 runtime 的技能），技能自检见 `evals/skills/lint.py`。

以上不包含 DeepAgents 自动提供的文件、执行、规划和委派工具，实际可用工具还取决于 MCP 连接与框架配置。

---

## 记忆架构（单层）

记忆只分**常驻注入**与**按需检索**两种使用方式，没有 HOT/WARM/COLD 分层、
没有打分排序、没有双时态和 TTL：

| 内容 | 介质 | 体积目标 | 策略 |
|---|---|---|---|
| 稳定偏好（图表类型/输出格式/货币/语言） | MongoDBStore 中一个偏好文档 | 几百字符 | 每轮注入；抽取走确定性规则 |
| 显式记住的备注（`remember`） | 同一个偏好文档的 `notes` 列表 | 最多 20 条、注入 3 条 | 同 key 覆盖旧值 |
| 最近情节摘要 | `episodic` 命名空间，一会话一条 | 最多 50 条、注入最近 5 条（7 天内） | 超出上限时淘汰最旧 |
| 更早的历史 | 同一个 Store | — | `read_memory` 按需检索（子串/二元组命中，不是 BM25） |

当前会话的消息与工具结果由 LangGraph Checkpointer 管理，不在记忆模块内。

### 命名空间规范

```
("user-preferences", <user_id>)         偏好字典（唯一读入口，注入 system_prompt）
("memories", <user_id>, "episodic")     情节摘要（一会话一条，ep_<thread_id>）
("memories", "org",     "policies")     组织级只读策略（预留，未接入主链路）
```

### 关键实现

| 文件 | 职责 |
|---|---|
| `backend/src/agent/memory/keeper.py` | **唯一读写口**：偏好合并、note 写入、情节归档与淘汰、注入摘要、按需检索 |
| `backend/src/agent/memory/extractor.py` | 偏好抽取与情节摘要（纯规则，零 LLM 调用） |
| `backend/src/agent/memory/namespaces.py` | 命名空间规范 |
| `backend/src/agent/memory/config.py` | 注入窗口、条数上限、缓存秒数 |
| `backend/src/agent/middlewares/warm_memory.py` | 注入摘要（带 TTL 缓存 + 写后失效） |
| `backend/src/agent/middlewares/memory_update.py` | 偏好写入 + 情节归档（`after_agent`） |
| `backend/src/agent/tools/memory_tools.py` | `read_memory` / `remember` |

写入是一次读-改-写，**不是**事务，并发写同一用户仍有覆盖风险；Store I/O 有成本，
所以注入摘要做了缓存，写入侧主动失效。规模扩大后需要的是分页/索引/并发一致性，
不是先上分层。何时升级到分层、升到哪一层，见 `Tutorial/记忆分层取舍-决策记录.md`。

### 验证

```bash
cd backend
.venv/Scripts/python.exe -m src.test.test_memory_layer
.venv/Scripts/python.exe -m unittest src.test.test_memory_integration -v
```

记忆套件 26 项；缺少框架依赖时其中中间件/集成部分会跳过。另有 7 项集成测试要求安装项目 Python 依赖，使用真实 LangGraph、模拟模型和内存 Store，覆盖不同会话独立归档、同步与异步注入、用户隔离、配置、否定表达、旧消息、注入缓存和失败降级。两套均不需要真实模型 Key、MongoDB 或 Docker。

---

## 项目结构

```
ERP-AGENT/
├── backend/                               # Python 后端（后端命令均在此目录执行）
│   ├── .env                               # 本地环境变量（不提交，模板见 .env.example）
│   ├── .venv/                             # 本地虚拟环境（不提交）
│   ├── requirements.txt                   # Python 依赖
│   ├── requirements-observability.txt     # 可选 Langfuse 依赖
│   ├── evals/                             # 评测脚本与报告（business / memory / skills）
│   └── src/
│       ├── agent/                         # Agent 核心
│       │   ├── main_agent.py              # 主入口：create_main_agent() 组装
│       │   ├── config.py                  # 全局配置
│       │   ├── harness.py                 # Harness 阶段状态机
│       │   ├── harness_config.yaml        # 审查策略配置
│       │   ├── review_policy.py           # 审查路由策略（规则 + 模型）
│       │   ├── progressive_skills.py      # 技能渐进披露
│       │   ├── observability.py           # Langfuse 元数据上报
│       │   ├── middleware_config.py       # 子Agent中间件工厂
│       │   ├── backends/                  # Docker 沙箱后端
│       │   │   ├── custom_opensandbox.py  # Docker SDK 封装（30+ 方法）
│       │   │   ├── sandbox_setup.py       # 安全沙箱创建 + 多语言运行时
│       │   │   ├── sandbox_manager.py     # 五态生命周期管理
│       │   │   ├── sandbox_proxy.py       # 代理层（热替换）
│       │   │   └── seccomp.json           # seccomp 安全策略
│       │   ├── middlewares/               # 自定义中间件
│       │   ├── tools/                     # 10 个基础自定义工具 + 2 个记忆工具
│       │   │   ├── document_generator.py  # 文档生成（MD/HTML/CSV/JSON）
│       │   │   ├── download_sandbox_file.py # 沙箱文件下载
│       │   │   ├── chart_generator.py     # 26 种图表
│       │   │   ├── web_fetch.py           # URL抓取 + Skill安装
│       │   │   └── hitl_tools.py          # HITL 人工介入
│       │   ├── subagents/                 # 子Agent（YAML声明式）
│       │   └── memory/                    # 用户记忆（单层）+ 系统提示词
│       │       ├── keeper.py              #   唯一读写口（偏好合并/情节/检索）
│       │       ├── extractor.py           #   偏好抽取 + 情节摘要（零 LLM 调用）
│       │       ├── namespaces.py          #   命名空间规范
│       │       ├── config.py              #   注入窗口与条数上限
│       │       └── prompts.py             #   系统提示词 + 记忆使用规范
│       ├── api_view/                      # FastAPI Web 层
│       │   ├── web_main.py                # 应用入口
│       │   ├── agent_loader.py            # Agent 单例（MongoDB持久化）
│       │   ├── mongodb_store.py           # LangGraph Store（MongoDB实现）
│       │   └── api/                       # 路由（chat + history）
│       ├── mcp_server/                    # MCP 网关（23个ERP工具）
│       ├── skills/                        # 技能文件（文件夹级）
│       ├── test/                          # 单元/回归测试
│       └── download/                      # 生成文件下载目录（不提交）
│
├── frontend/                              # Next.js 前端
│   ├── src/
│   │   ├── app/                           # App Router
│   │   ├── components/                    # UI 组件
│   │   │   ├── chat/                      # 对话区（消息/输入/工具调用/思考动画）
│   │   │   ├── interrupt/                 # HITL 中断交互（审批/补充信息）
│   │   │   ├── sidebar/                   # 侧边栏（历史/搜索）
│   │   │   └── common/                    # 通用组件
│   │   ├── hooks/                         # useChat / useSSE / useHistory
│   │   └── lib/                           # API / SSE解析 / 类型定义
│   └── package.json
│
├── docs/                                  # 设计说明与验收记录
├── .gitignore
└── README.md                              # 项目说明与启动指南
```

> 个人学习教程（`Tutorial/`）、旧环境迁移记录与本地 Agent 约定文件不随仓库发布。

---

## 快速启动

> 已有本地 / 自建 OpenAI 兼容模型（如 `http://127.0.0.1:8317/v1` 的 `deepseek-v4.1-flash`）时，可跳过下面 3~6 步：
>
> ```bash
> ./start_local.sh                                     # 默认 deepseek-v4.1-flash @ 127.0.0.1:8317
> ./start_local.sh qwen3.5-9b http://127.0.0.1:8080/v1  # 换模型 / 换端点
> ./start_local.sh --with-frontend                     # 连前端一起起
> ./start_local.sh --docker                            # 保留 Docker 沙箱（图表/文档生成需要）
> ./start_local.sh --stop                              # 停掉 9000/8000/3000
> ```
>
> 脚本只导出环境变量，不修改 `backend/.env`；上线前先做端点自检（模型名不在 `/v1/models` 里会直接退出）。

### 环境要求

- Python 3.11+
- Node.js 18+
- MongoDB 6.0+
- Docker Desktop（已启动）
- DeepSeek API Key（对话、grader、联网搜索共用）

> 下文以 Windows 原生环境为基准（虚拟环境位于 `backend/.venv`，可执行文件在 `.venv/Scripts/`）。
> 在 WSL / Linux 下只需把 `.venv/Scripts/python.exe` 换成 `.venv/bin/python`，其余命令相同。

### 1. 克隆项目 & 安装依赖

```bash
# 克隆项目
git clone <repo-url>
cd ERP-AGENT

# Python 依赖（后端依赖位于 backend/）
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.txt
# 可选：Langfuse 可观测性
# .venv/Scripts/python.exe -m pip install -r requirements-observability.txt
cd ..
# 前端依赖
cd frontend
npm install
cd ..
```

### 2. 配置环境变量

复制模板并按需修改，**只用在 `backend/` 目录**（`backend/src/agent/env_utils.py` 会加载 `backend/.env`）：

```bash
cd backend
cp .env.example .env   # Windows PowerShell: Copy-Item .env.example .env
```

最少需要填写以下几项（完整选项、记忆、审查路由与 Langfuse 开关见 `backend/.env.example`）：

```bash
# DeepSeek API Key（主对话、grader、联网搜索共用）
DEEPSEEK_API_KEY=sk-your-api-key
LLM_MODEL=deepseek-flash
LLM_BASE_URL=https://api.deepseek.com
WEB_SEARCH_MODEL=deepseek-flash
DEEPSEEK_RESPONSES_URL=https://api.deepseek.com/responses

# MongoDB 连接
MONGODB_URI=mongodb://localhost:27017

# Java ERP 后端地址
# 若没有自己的 ERP 服务，可先保留占位地址，联网搜索和基础对话仍可启动
ERP_BASE_URL=http://localhost:8081

# MCP Server 地址（本地）
MCP_SERVER_URL=http://localhost:9000

# MCP 工具输出预算（一般不用改）
MCP_RESULT_MAX_TOKENS=3000
MCP_RESULT_MAX_CHARS=8000
MCP_MAX_PAGE_SIZE=100

# 沙箱 Docker 镜像
SANDBOX_IMAGE=python:3.11-slim

# 安全沙箱创建失败时是否降级为无防护容器（默认 false = fail-closed，推荐）
SANDBOX_ALLOW_BASIC_FALLBACK=false
```

> `.env` 已列入 `.gitignore`，不要提交真实密钥。

### 3. 启动 MongoDB

```bash
# 确保 MongoDB 正在运行
mongod --dbpath /path/to/data

# 或使用 Docker
docker run -d --name mongodb -p 27017:27017 mongo:6.0
```

### 4. 沙箱容器（后端自动创建，无需手动跑）

`SandboxManager` 会在后端启动时按 `SANDBOX_WARM_POOL_SIZE`（默认 1）创建一个加固容器，
用户首次对话时直接认领，不需要手动 `docker run`。

只想验证 Docker 是否可用时，可以跑：

```bash
# 手动开一个容器自测（不带七层防护，也不会被 SandboxManager 认领）
docker run -d --name erp-sandbox-check -w /workspace python:3.11-slim sleep infinity

# 想验证项目真实的加固参数（七层防护）：
cd backend
.venv/Scripts/python.exe -c "from src.agent.backends.sandbox_setup import create_secure_sandbox; create_secure_sandbox()"
```

> 安全创建失败默认 fail-closed；如果日志出现 `已拒绝降级为无防护容器`，
> 先检查 seccomp/Docker 版本，而不是直接把 `SANDBOX_ALLOW_BASIC_FALLBACK` 改成 true。

### 5. 启动 MCP Server（端口 9000）

```bash
cd backend
.venv/Scripts/python.exe -m src.mcp_server.server_main
```

看到以下输出表示成功：
```
🚀 Starting MCP Server on 0.0.0.0:9000 (SSE transport)
Uvicorn running on http://0.0.0.0:9000
```

### 6. 启动后端 API（端口 8000）

```bash
cd backend
.venv/Scripts/python.exe -m src.api_view.web_main
```

看到以下输出表示成功：
```
AgentLoader initialized
Starting ERP Agent Web Server...
Uvicorn running on http://0.0.0.0:8000
```

### 7. 启动前端（端口 3000）

```bash
cd frontend
npm run dev
```

### 8. 访问应用

浏览器打开 http://localhost:3000 即可使用。

---

## 启动顺序总结

```
MongoDB → Docker沙箱 → MCP Server(:9000) → Backend API(:8000) → Frontend(:3000)
```

> 注意：MCP Server 必须在 Backend API 之前启动，因为 Agent 初始化时会连接 MCP Server 加载 23 个 ERP 工具。

---

## 项目亮点

### 1. 真正的 Harness Engineering 架构
不是简单的 ChatBot，而是严格遵循 **Planning → Executing → Review → Result** 四阶段工作流。前端实时展示每个阶段的状态变化（Phase Bar + TodoList），用户可清晰看到 Agent 的思考和执行过程。

### 2. 生产级 Docker 安全沙箱
7 层安全防护（只读文件系统 + tmpfs + 资源限制 + 网络隔离 + Capability 移除 + seccomp 白名单 + PID 限制），不是玩具级沙箱。支持多语言运行时扩展（Python/Go/Node.js），项目文件完整同步到沙箱实现真正隔离测试。

### 3. 五态沙箱生命周期
预热池 → 认领 → MongoDB 缓存 → 新建 → 销毁。服务重启不丢失用户绑定关系，预热池保证 < 100ms 分配速度，健康检查 + 自动重建故障容器。

### 4. 完整的 HITL 审批流程
订单创建/更新需人工审批，缺少字段时触发信息补充中断。基于 LangGraph 的 interrupt/resume 机制，前端展示审批卡片和信息补充表单。

### 5. 中间件栈
沙箱健康检查、用户上下文注入（工厂模式防串扰）、技能增量同步、工具摘要监控、偏好自动提取、熔断器保护、调用限制。每个中间件都有明确的职责边界。

### 6. MCP 协议解耦
Agent 不直接调用 ERP API，而是通过 MCP Server 提供的 23 个标准化工具交互。MCP 层可独立部署、独立扩展，Agent 侧无需关心 ERP 接口细节。

工具返回同一个信封 `{ok, code, error_type, message, hint, data, meta, artifacts}`（空字段不输出、紧凑序列化），实现在 `backend/src/mcp_server/tool_result.py`：

- **异常三层**：`param` 参数在出站前就被拒绝，不发请求；`business` 透传 ERP 原始错误并附处置建议；`system` 只回可读摘要，traceback 进日志。每层带一句 `hint`，模型据此决定改参数、换策略还是重试。
- **输出预算**：按 3000 token / 8000 字符（中文约 1.5 token/字）控制，超限依次压分页（保留 `total` 供翻页）→ 截超长字段 → 头尾预览，每一级都保证 JSON 可解析。
- **耗时**写结构化日志，不进返回体；分页接口补 `meta.total/returned`，模型才判断得出要不要翻页。

### 7. MongoDB 全链路持久化
- **MongoDBSaver**：LangGraph Checkpointer（会话状态持久化）
- **MongoDBStore**：LangGraph Store（跨会话用户偏好/技能存储）
- **display_messages**：前端展示消息持久化
- **conversations**：会话列表管理

### 8. 子Agent 委派 + YAML 声明式配置
采购分析师和订单专家两个子Agent，通过 YAML 文件声明式配置（工具集、系统提示词、委派规则），主Agent 根据任务类型自动委派。

### 9. SSE 流式协议
完整的 SSE 事件协议：`thinking` → `token` → `tool_start` → `tool_result` → `phase` → `todo_update` → `interrupt` → `done`。前端逐 token 渲染，实时展示工具调用和阶段变化。

### 10. 技能系统（Skills）
文件夹级技能管理（SKILL.md + 脚本 + 依赖），支持安装/同步/恢复。SkillsSyncMiddleware 实现增量同步（SHA256 哈希比对），保留完整目录结构。

模型侧采用三层渐进披露：`ProgressiveSkillsMiddleware` 注入限长元数据目录，`read_skill` 返回选中技能完整正文，`read_skill_resource` 返回指定文本资源。主 Agent 和业务子 Agent 均支持，详见 [实现说明](docs/PROGRESSIVE_SKILLS.md)。

### 11. 记忆治理（单层）
每位用户一个偏好文档 + 一会话一条情节摘要，通过用户命名空间隔离。`MemoryKeeper`
集中处理偏好合并、note 覆盖、情节归档与超额淘汰。并发事务与大规模存储优化仍是后续工作。

### 12. 上下文经济
注入摘要（偏好 + 最近 5 条情节）按 `MEMORY_WARM_CACHE_SECONDS` 缓存，写入侧主动失效，
体积与存储条数无关（实测 10/100/300 条均为 868 字符）；更早的历史由 `read_memory` 按需检索，
用子串/二元组命中排序，不是 BM25，也不做无脑全量注入。偏好抽取使用规则，不额外调用 LLM。

---

## API 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/chat/stream` | SSE 流式对话（请求体含 `message` / `user_id` / `thread_id`） |
| POST | `/api/chat/{thread_id}/resume` | 中断恢复 |
| GET | `/api/chat/{thread_id}/state` | 获取中断状态 |
| GET | `/api/chat/{thread_id}/history` | 获取消息历史 |
| GET | `/api/history?user_id=<user_id>` | 获取会话列表 |
| GET | `/api/history/{thread_id}/messages` | 获取指定会话的展示消息 |
| DELETE | `/api/history/{thread_id}` | 删除会话 |
| GET | `/api/download/{filename}` | 下载生成文件 |
| GET | `/health` | 健康检查 |

SSE 事件：`thinking` / `token` / `phase` / `todo_update` / `tool_start` / `tool_args` / `tool_result` / `tool_end` / `interrupt` / `done`。

---

## 开发说明

评测数据、判定方式与复现命令见上方“评测与实测结果”；业务用例的固定 fixture、判定器与逐题轨迹见
[复现说明](backend/evals/business/README.md) 和 [验收报告](backend/evals/reports/business-test-v1-REPORT.md)。

- 修改 Agent 行为：编辑 `backend/src/agent/memory/prompts.py`（系统提示词）
- 添加新工具：在 `backend/src/agent/tools/` 创建工具文件，在 `main_agent.py` 注册
- 添加新中间件：在 `backend/src/agent/middlewares/` 创建，在 `main_agent.py` 中间件栈中添加
- 修改子Agent：编辑 `backend/src/agent/subagents/configs/*.yaml`
- 运行测试：`cd backend && .venv/Scripts/python.exe -m unittest discover -s src/test -v`
