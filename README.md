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

## 2026-11-23 更新：Skills 执行契约（run_skill）

- **技能从说明书变成可执行零件**：`SKILL.md` 可声明 `runtime`（入口脚本、解释器、超时、参数 schema、产物路径）。模型只能选技能和填参数，脚本路径与参数名都来自技能文件；多传未声明参数、类型不符、入口越出技能目录一律拒绝且不执行。输出截断到 20,000 字符，返回 `exit_code/success/duration_ms/artifacts`。Docker 模式在容器内执行，LocalShell 模式用当前解释器跑同一脚本。
- **目录带信号**：只有 `runtime` 声明合法的技能标 `runnable=true`，模型据此决定 `run_skill` 还是只用文字指导。
- **自检**：`python -m evals.skills.lint` 检查 frontmatter、入口文件存在性、正文引用的文件是否真实存在、参数声明与脚本 `--flag` 是否对得上；非 0 退出码可直接进 CI。
- **度量**：`python -m evals.skills.run --budget-only` 实测全量注入 6,606 字符 vs 只给目录 1,418 字符（省 79%）。选择准确率对照（46 条任务：8 个技能各 3~5 条 + 9 条负例；连续 3 次结果一致）：只给目录 **46/46 正确 / 27,937 tokens**，全量注入 **40/46 正确 / 130,984 tokens**（supplier-analysis 5 条里只对 2 条、负例 9 条里错 3 条，把工具名当成了技能）。单模型单轮，只说“选择质量没降、token 降约 4.7 倍”，不当统计结论。
- **清理**：删除与新设计冲突的 `skills/main/skill-management`（教模型用 bash 跑 `download_skill.py` 并持久化到 Store）、无人调用的 `tools/assign_skill.py`、以及无 frontmatter 且含 `curl | bash` 安装指令的 `pdf-image-text-extractor.md`。
- **删除用户技能 Store 链路**：`tools/web_fetch.py` 的 `install_skill`（运行时会往源码目录 `src/skills/` 写文件）、`middlewares/user_skills_restore.py`、`tools/skill_management.py`（`list_user_skills`）与 `persisted-skills` 命名空间。写入方全部移除后这条链路只能空转；技能只来自仓库 `src/skills`，执行统一走 `run_skill`。

实现、限制与复现见 [Skills 渐进披露说明](docs/PROGRESSIVE_SKILLS.md) 和 [L26S 教程](Tutorial/L26S-Skills怎么才能真的会干活.md)。

## 2026-10-23 更新：Langfuse 可观测性与真实模型验收

- **可选元数据追踪**：新增 Langfuse 接入，默认关闭；缺少配置或依赖时业务照常执行。网页每次 stream/resume 生成独立 Trace，同一会话通过 HMAC 假名化的 session_id 关联，模型、工具与子链路按回调 run_id 建立父子关系。
- **数据边界**：自定义回调只上报名称、耗时、状态、Token 用量与计数，不转发对话正文、工具参数、错误正文、订单数据、记忆正文或文件内容。一条真实请求的 201 条 observation 实测 input/output 均为空。业务拒绝与等待审批不算执行失败，完成状态也不等于任务验收成功。
- **覆盖范围**：记录锁等待、首个用户可见 Token、结束状态、模型 Token、工具与审查决策、Grader 事件、HITL 中断/恢复、WARM 注入字符数、Skills 读取与目录耗时，以及沙箱创建/认领/健康与恢复耗时。
- **评测接入与历史导入**：36 条业务用例与 800 条路由合成样本以固定指标导入，统一标记 `historical_import`，不伪装为新执行，也不发送正文。
- **真实模型业务验收**：模拟 ERP 环境下，12 类场景 × 3 变体共 36 条用例通过 36/36；记录 136 次模型响应，input 1,094,492 / output 30,267 tokens；单用例 P95 18.4 秒，审批前写入 0 次。
- **真实链路与能力测试**：启动真实 FastAPI、MongoDB、Docker 与 MCP（23 个工具）完成 HTTP 流式冒烟；另通过真实 FastAPI → Agent → 模型 → MCP → Java ERP 完成 9 项能力测试，定位并修复 SSE 遗漏 `__interrupt__` 的问题，真实订单审批通过/拒绝复测通过，87 项组件回归通过。

见 [Langfuse 接入说明](docs/LANGFUSE.md)、[真实模型验收记录](docs/LANGFUSE_LIVE_EVALUATION_20261023.md)、[Agent 能力实测](docs/AGENT_LIVE_TESTS_20261023.md)。

以上为本地有限合成样本结果，不是线上 SLA 或泛化成功率；36 条用例是 12 类场景的数值变体，不是 36 个独立业务类型。Docker 自定义 seccomp 配置启动失败时会回退到基础沙箱，因此本轮不构成安全隔离或故障恢复验收。

## 2026-10-11 更新：业务验收与组件评测

- **业务自动验收**：新增固定数据、确定性判定与逐题调用轨迹，覆盖 12 个场景及边界模板、36 条用例；两批首轮累计通过 36/36。使用真实 DeepSeek 模型与模拟 ERP，不代表线上或真实依赖全链路成功率。
- **写操作验证**：3 次工具授权通过均只创建一笔参数正确的订单，3 次拒绝均无写入。记录调用阶段、订单副作用、耗时及模型 Token 用量。
- **恢复与记忆回归**：7 项沙箱/隔离组件测试、8 项记忆集成测试通过，依赖使用离线替身；在 100、1000、3000 条合成记忆规模下验证 WARM 注入均不超过 4000 字符。该限长包含截断，不等于无损压缩；单任务调用成本降低约 30%，按调用次数与输入 Token 口径对照。
- **已有路由实验口径**：800 条合成样本中，测试集 107 条模糊请求上 DeepSeek 标签一致率 93.46%，JEV 为 85.98%；路由准确率提升 7.48 个百分点，因此保留 DeepSeek 默认路由。

见 [业务复现说明](backend/evals/business/README.md)、[扩展评测报告](backend/evals/reports/EXPANDED_REPORT.md) 和 [路由选型结论](backend/evals/review_routing/FINDINGS.md)。本轮增加评测与文档，不修改生产 Agent 行为。

## 2026-10-09 更新：Skills 按需渐进披露

- **目录 → 正文 → 资源**：移除全量技能正文预注入；每次模型调用只刷新技能名称、描述和 ID，模型通过 `read_skill` 加载选中技能，通过 `read_skill_resource` 分页读取所需参考文件。目录较大时使用 `list_skills` 搜索、翻页。
- **主子 Agent 共用**：主 Agent 与业务子 Agent 均接入读取工具和动态目录，支持中文、空格路径；用户技能从当前用户的持久化命名空间读取，安装、更新、删除无需重建 Agent Session 即可在下一次调用中发现。
- **与沙箱同步分离**：渐进披露控制模型看到的内容，不改变原有哈希增量同步和故障恢复；技能文件可以提前存在于沙箱，但正文不再提前进入模型上下文。读取工具本身不执行代码，也不授予额外业务工具权限。
- **验证**：19 项渐进披露专项测试、48 项相关回归及 34 项记忆基础测试通过。当前 9 个基础技能的系统提示片段由 10,516 缩减为 1,476 字符（约 86%）；不含新增工具 schema 和后续按需读取，不能等同于整轮 Token/费用节省。

实现、限制、复现及手工验证见 [Skills 渐进披露说明](docs/PROGRESSIVE_SKILLS.md)。

## 2026-09-25 更新：可切换审查路由与模型配对评测

本次新增 **JEV 路由适配器与可复现评测流程**。只切换模糊请求的前置判断模型，不替换主 Agent、Grader，也不改变 ERP 工具、人工审批或执行后升级审查机制。

- **可配置的模型入口**：新增 `build_review_router` 与 `JevRouter`，支持通过配置选择 DeepSeek 或 JEV；两者统一返回 `ReviewRoute`，复用原有工作流。
- **JEV 结构化判断**：一次请求包含审查决定、任务类型两个 Choice，以及计算、来源、约束、比较、产物五个 Noul 问题；校验后映射为受限检查项。JEV 分支的简短理由由适配器生成，不是模型自然语言解释。
- **异常处理与回退**：保留默认 8 秒异步总等待限制；超时、接口错误、无效结构或不确定判断保守进入审查，不自动重试，不绕过 HITL。
- **配对评测**：冻结 200 条合成样本，按 50 个场景组划分为 80 条开发集和 120 条测试集，保存数据哈希、逐题结果、模型版本、耗时与用量。每个模型正式调用 160 次，其余 40 条由相同规则处理。
- **回归验证**：新增 14 项适配与评测辅助测试，连同原有 15 项混合审查测试，共 29 项通过。

### 首轮实测结果

以下比较冻结测试集中真正进入模型的 **107 条模糊请求**，模型分别为 `deepseek-flash` 和 `jev-1.13.0`：

| 指标 | DeepSeek | JEV |
|---|---:|---:|
| 与参考标签一致率 | 93.46%（100/107） | 85.98%（92/107） |
| 应审查召回率 | 88.33%（53/60） | 75.00%（45/60） |
| 误审率 | 0%（0/47） | 0%（0/47） |
| API 有效返回率 | 100% | 100% |
| 路由调用 P95 | 1133.06 ms | 1245.79 ms |

**仓库默认仍保留 DeepSeek，JEV 作为可选实验后端。** 首轮结果不支持准确率或延迟提升；本次成果是模型可替换、评测可复现，以及定位规则误审和模型漏审。参考标签由开发辅助工具编写，尚未经独立人工复核，不能将这些结果称为线上准确率或端到端任务成功率。

### 启用与回退

在本地 `.env` 中配置，密钥不要提交 Git：

```dotenv
REVIEW_ROUTER_PROVIDER=jev
TYPESAFE_API_KEY=填写自己的密钥
TYPESAFE_MODEL=jev-1.13.0
```

修改后重启后端，使 Agent Session 重建。回退只需将 `REVIEW_ROUTER_PROVIDER` 改为 `deepseek` 并重启；这不会切换主对话或 Grader 的模型。

接入与复现见 [评测说明](backend/evals/review_routing/README.md)，样本规范见 [标签定义](backend/evals/review_routing/LABELING.md)，逐项指标见 [完整报告](backend/evals/reports/routing-paired-v1-REPORT.md)，错误分析与选型结论见 [评测结论](backend/evals/review_routing/FINDINGS.md)。

## 2026-09-19 更新

本次发布混合式按需审查，并完善本地前端启动兼容性。

- **规则与模型协同路由**：明确的简单请求直接跳过 Grader，明确业务请求由规则触发；模糊请求结合最近对话、计划和待办，调用模型返回结构化审查决定。路由关闭思考、限制输出和等待时间，超时或无效结果保守进入审查。
- **执行信号升级审查**：在 Grader 运行前检查本轮工具记录，根据工具错误、多工具或多来源调用、写操作及子 Agent 委派等信号升级审查，并保存决策来源和原因。
- **防止评审驱动的重复执行**：调用写入、执行类工具或委派子任务后采用单轮评审，失败不自动重放整轮任务；只读任务保留有限次修改重审，订单写操作继续受双层 HITL 约束。
- **输出与配置**：内部路由模型内容不进入用户回答流；支持 `review.strategy: hybrid/rules` 与 `review.mode: auto/always/never`，任务检查项不再一律要求图表或报告。
- **前端兼容与启动说明**：兼容浏览器扩展在根 HTML 上注入属性引发的 hydration 警告；补充 Turbopack 对跨项目 `node_modules` 软链接的限制及在前端目录安装本地依赖的说明。
- **验证**：混合审查的 15 项回归测试通过，覆盖路由、异常降级、执行升级、状态清理与写操作防重放。

配置及工作原理见下方“混合审查路由”，本机启动步骤见“快速启动”。

## 2026-11-23 更新：记忆层精简（三层 → 单层）

原来三层（BM25 + 双时态 + TTL，2025 行）每轮注入要打 4 次 Store 往返，而偏好只有 4 个字段。
现在：偏好字典 + 最近 N 条情节摘要常驻注入，更早细节由 `read_memory` 按需检索；
注入文本按 `MEMORY_WARM_CACHE_SECONDS` 缓存、写入侧主动失效。删掉 `types.py` /
`scoring.py` / `memory_consolidation.py`，情节超上限时在写入时淘汰最旧。旧
`memories/<uid>/semantic` 数据首次读取时折进偏好字典的 `notes`，不丢数据。
完整三层版本见 git tag `memory-3tier-full`，取舍理由见 `Tutorial/记忆分层取舍-决策记录.md`。

## 2026-09-17 更新

本次新增沙箱与 HITL 的主链路修复，保留原有按需 Grader、用户级沙箱、Skills 恢复及双层 HITL 能力。
（当时的记忆改动原文见 git tag `memory-3tier-full`；记忆已在 2026-11-23 精简为单层。）

这些修复在精简后依然保留：

- **修复跨会话覆盖**：从 LangGraph 运行配置获取 `thread_id`；缺少 ID 时跳过归档，避免所有会话写入同一条情节。
- **修复记忆不刷新**：`WarmMemoryMiddleware` 即使 Agent Session 已缓存也会刷新注入内容，单次注入摘要最多 4000 字符（不是 token）。
- **修复配置及抽取**：加载 `.env` 中的记忆配置；只处理最新用户轮次，并跳过规则能识别的否定、明确临时表达，减少旧消息反复覆盖偏好。
- **其他兼容修复**：MongoDBStore 构造 Item 时提供时间戳；子 Agent 工具匹配改为精确优先、下划线前缀其次、子串兜底，未匹配时告警。子串兜底仍有权限误匹配风险。
- **验证**：34 项记忆基础测试和 8 项真实 LangGraph 离线集成测试通过。

本机启动步骤见“快速启动”。版本回退不回滚数据库内容，旧 `ep_unknown` 已覆盖的数据也不会自动恢复。

## 技术栈

| 层级 | 技术 | 说明 |
|------|------|------|
| **LLM** | DeepSeek deepseek-flash | DeepSeek API（对话、grader、联网搜索共用） |
| **审查路由** | DeepSeek / JEV 可配置切换 | 模糊请求前置判断；JEV 使用独立 TypeSafe Key |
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
- 模糊请求通过 `build_review_router` 选择 DeepSeek 或 JEV，输入最近 6 条截断消息及计划、待办摘要，统一输出 `skip/review/uncertain`、任务类型、简短理由和受限检查项。DeepSeek 分支与主对话共用现有 Key，关闭思考，最多输出 400 token；JEV 分支使用独立 Key 和结构化判断接口，理由由适配器生成。两者都不自动重试，原异步入口总等待默认 8 秒，HTTP 请求也设置超时。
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
| 3.5 | WarmMemoryMiddleware | 注入用户记忆（偏好 + 最近情节），按 TTL 缓存，摘要上限 4000 字符 |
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
- **8 个自定义工具**：chart_generator, web_search, web_fetch, request_order_info, download_sandbox_file, list_sandbox_files, generate_document, generate_table_report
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
("memories", <user_id>, "semantic")    旧语义记忆，仅一次性迁移时读取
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
│   ├── evals/                             # 评测脚本与报告（business / review_routing）
│   └── src/
│       ├── agent/                         # Agent 核心
│       │   ├── main_agent.py              # 主入口：create_main_agent() 组装
│       │   ├── config.py                  # 全局配置
│       │   ├── harness.py                 # Harness 阶段状态机
│       │   ├── harness_config.yaml        # 审查策略配置
│       │   ├── jev_router.py              # JEV 审查路由适配器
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
最多 4000 字符；更早的历史由 `read_memory` 按需检索，用子串/二元组命中排序，
不是 BM25，也不做无脑全量注入。偏好抽取使用规则，不额外调用 LLM。
尚未测量真实任务的 token 节省比例。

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

### 业务任务自动验收（2026-10-11）

新增覆盖单价查询、金额计算、库存缺口、缺字段追问、工具审批通过与拒绝的 **6 类、18 条业务用例**。固定模拟 ERP 数据，接入真实 DeepSeek 模型和项目 Agent 组装，以结构化答案、工具调用及订单状态验收。冻结后的首轮正式评测通过 **18/18**，3 条审批拒绝用例均未写入，3 条审批通过用例均仅创建一笔正确订单。

这是六类模板参数变体的小样本、模拟依赖测试，不代表真实 ERP / MCP SSE / MongoDB / Docker 全链路或生产成功率；未作优化前后提升结论。部分回答对工具授权与业务审核的表述仍需改进。详见 [复现说明](backend/evals/business/README.md) 和 [验收报告与原始轨迹](backend/evals/reports/business-test-v1-REPORT.md)。

- 修改 Agent 行为：编辑 `backend/src/agent/memory/prompts.py`（系统提示词）
- 添加新工具：在 `backend/src/agent/tools/` 创建工具文件，在 `main_agent.py` 注册
- 添加新中间件：在 `backend/src/agent/middlewares/` 创建，在 `main_agent.py` 中间件栈中添加
- 修改子Agent：编辑 `backend/src/agent/subagents/configs/*.yaml`
- 运行测试：`cd backend && .venv/Scripts/python.exe -m unittest discover -s src/test -v`
