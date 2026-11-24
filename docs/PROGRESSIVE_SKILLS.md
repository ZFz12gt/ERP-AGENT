# Skills 按需渐进披露

## 目标与实施方案

旧的 `_load_skills_prompt` 会将所有 SKILL.md 和其他 Markdown 正文预先拼入系统提示；沙箱中虽然有技能文件，模型上下文却没有做到按需加载。

本次按以下方案落地：

1. 将技能发现与正文读取拆分，首次只提供元数据。
2. 提供选中技能正文、指定参考资源两类只读工具。
3. 在主 Agent 和配置的业务子 Agent 中接入动态目录，绑定服务端确定的用户身份。
4. 保留物理文件同步和恢复，单独测试提示边界、动态更新和隔离。

## 调用链

```text
用户请求 / 子任务委派
  → 每次模型调用前刷新目录（ID、名称、描述）
  → 模型判断是否需要技能
      ├─ 不需要：直接回答或使用业务工具
      └─ 需要：read_skill(skill_id)
                 → 选中技能完整正文作为工具结果返回
                 → 需要具体引用时 read_skill_resource(skill_id, path)
                 → 大文件按 next_offset 继续读取
                 → 技能声明了 runtime 时用 run_skill(skill_id, params) 执行
                 → 其余情况使用已有业务工具/沙箱完成任务
```

`list_skills(query, offset, limit)` 支持目录搜索和翻页。ID 形如 `builtin/procurement/web-scraper/SKILL.md`；只能使用目录里出现过的 ID，其他来源（例如 `user/...`）一律拒绝。

## 执行契约（run_skill）

只做披露还不够：模型原来读完正文后自己拼 `python .../scraper.py` 命令，路径、参数名、超时、输出长度都没有边界。现在技能自己声明可执行入口：

```yaml
runtime:
  entry: scraper.py        # 唯一允许执行的脚本
  timeout: 90              # 进程硬超时
  params:
    url: {type: string, required: true}
  artifacts: [/output/scraped.json]
```

- 脚本路径、解释器、参数名都来自技能文件，工具参数只能提供参数**值**，并且先过类型校验；多传未声明的参数直接失败，不执行。
- 输出截断到 20,000 字符，返回 `exit_code / success / duration_ms / artifacts`。
- 目录中只有声明合法 `runtime` 的技能带 `runnable=true`。
- 执行路径：有容器沙箱就在容器内跑；**沙箱不可用时默认拒绝执行**（本机执行等于把宿主权限、`.env` 里的 Key 交给技能代码），`run_skill` 会提示改用 `read_skill`。本地演示确实要跑脚本，才显式设 `SKILL_ALLOW_LOCAL_EXECUTION=true`，此时用当前解释器跑同一脚本，`/output`、`/workspace` 映射到本机临时目录。

## 实现与兼容

- `backend/src/agent/progressive_skills.py`：目录发现、frontmatter 解析、读取工具、中间件及子 Agent 接入。
- `backend/src/agent/main_agent.py`：替换全量正文注入，注册四个工具（`list_skills`、`read_skill`、`read_skill_resource`、`run_skill`）并注入执行器；`skills=None` 避免与框架内置加载器重复运行。
- 技能只来自仓库里的 `src/skills`，没有第二个装载源：用户技能 Store、安装工具、重建后恢复链路已整体删除（没有写入方，留着只会空转）。
- 目录每次模型调用前重新发现，同一缓存 Session 也能看到持久化技能的安装、修改和删除。异步模型调用中的同步发现在线程中执行。
- 只有 frontmatter 的名称与描述进入目录，不会从正文截取摘要。独立 Markdown 只有显式 description 且同目录没有 SKILL.md 时才视作旧格式技能。
- SkillsSyncMiddleware / 沙箱健康与熔断负责物理文件与可用性。本文的按需加载指进入模型上下文的时机，不是“只有选中技能才下载文件”。

## 边界与限制

- 目录最多 8,000 字符；单个技能正文最多 64 KiB，超限明确失败而非截断正文；文本资源最多 1 MiB，每次最多返回 16,000 字符（默认 12,000）。这些是字符/字节限制，不是 token 限制。
- 用户目录分页扫描最多 2,000 条持久化文件记录；超限会提示目录可能不完整。每次刷新有文件/Store I/O 开销，尚未做大规模目录吞吐基准。
- 禁止绝对路径、`..`、隐藏路径、符号链接及跨嵌套技能目录读取；只允许指定文本扩展名，并拒绝常见密钥文件名。文件过滤不是任意内容的秘密检测，不能把密钥放入技能文档。
- 技能是低信任参考资料；读取工具只读，不执行脚本。只有带合法 `runtime` 声明的技能能被 `run_skill` 执行，且脚本路径和参数名都不接受工具输入。原有订单审批与工具授权仍有效。技能可见性不是独立细粒度权限系统。
- “先正文、后资源”由提示引导，不是强制状态机；已知资源可以直接读取。也不能保证模型每次都选对技能，应结合真实任务继续评估选择质量。
- 已读正文作为 ToolMessage 保留在当前历史中，由现有上下文压缩机制处理，不会自动逐轮驱逐。没有新增技能结果缓存，因此重复读取仍会产生工具结果和上下文开销。
- 读取内容来自仓库里的技能文件。返回的 `execution_path` 在 Docker 模式下是预期同步位置，不代表这个工具已经确认物理文件同步成功。
- 删除/更新会改变下一次目录及读取结果，但不会抹除已经进入对话历史的旧内容。

## 测试与测量

在 `backend/` 目录运行（Windows：`.venv/Scripts/python.exe`，WSL/Linux：`.venv/bin/python`）：

```bash
cd backend
.venv/Scripts/python.exe -m unittest src.test.test_progressive_skills src.test.test_sandbox_lifecycle src.test.test_hybrid_review src.test.test_memory_integration -q
.venv/Scripts/python.exe -m src.test.test_memory_layer

# 技能自检（frontmatter / runtime 入口 / 正文引用的文件是否真实存在）
.venv/Scripts/python.exe -m evals.skills.lint
# 披露成本与选择准确率对照实验（--budget-only 不调用模型）
.venv/Scripts/python.exe -m evals.skills.run --limit 5```

本次结果：`python -m unittest discover -s src/test` 全部通过（7 项跳过），其中 `test_progressive_skills` 19 项，5 项覆盖 `run_skill`（参数白名单、越界拒绝、真实子进程跑通产物落盘）。覆盖真实 LangChain 同步/异步图、DeepAgents 主 Agent 委派到子 Agent 后按需读取、三层内容进入提示的时机、中文路径、分页及路径拒绝。

图执行使用脚本化模型和内存 Store；本次未运行真实模型、MongoDB、Docker 的端到端组合，因此测试证明链路与边界，不证明线上技能选择准确率。

`evals/skills/run.py --budget-only` 读取当前 `src/skills` 实测：全量注入 6,606 字符，只给目录 1,418 字符（省 79%）。

准确率对照（全部 46 条任务：8 个技能各 3~5 条 + 9 条负例；OpenAI 兼容端点，单次运行）：

| 臂 | 选对技能 | system 字符 | tokens | 耗时 |
|---|---:|---:|---:|---:|
| full（全量注入） | 45/46 | 6,441 | 129,190 | 78,628ms |
| index（只给目录） | 45/46 | 1,430 | **28,516** | 76,206ms |

两臂准确率持平，token 约为 1/4.5。两臂错的题不同：full 错 `report-generator`（答成 `procurement-analysis`），
index 错 `web-scraper`（答成 `web-content-fetcher`）。“全量注入会把工具名当技能”是上一个模型上的现象，
换模型后不成立，因此只写“省 token、准确率不降”，不写“准确率提升”。

```bash
.venv/Scripts/python.exe -m evals.skills.run --base-url <端点地址> --model <模型名>
.venv/Scripts/python.exe -m evals.skills.run            # 或用项目 DeepSeek 配置（需 DEEPSEEK_API_KEY）
.venv/Scripts/python.exe -m evals.skills.run --limit 5  # 小样本冒烟
```

口径限制：46 条任务、单一模型、单轮无重试、temperature=0。能说的是“省下 79% 系统提示与约 4.7 倍 token，46 条任务上选择质量没下降”，不当成泛化精度声明。

## 启动后的人工验收

重启后端以加载新代码；不需要新增 Key 或修改数据库结构。

1. 问“你好”，查看首轮模型输入中仅有技能目录，没有全量技能正文。
2. 要求“先列出与采购相关的技能，然后读取合适技能，按需要查看其引用文件”，检查工具调用依次按需发生。
3. 对带 `runnable=true` 的技能调用 `run_skill`，确认参数按 schema 校验、产物路径回传。
4. 触发子任务，确认子 Agent 拥有相同的读取工具；不要要求它预读全部技能。

本次开发分支为 `codex/progressive-skills`，改造前基线标签为本地开发记录。需要对照时用单独 worktree 检出基线，不要用强制重置覆盖当前工作。
