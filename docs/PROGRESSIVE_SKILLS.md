# Skills 渐进披露与受控执行

目标：技能正文不预先塞进系统提示，只给元数据目录；模型选中后再读正文/资源，需要执行时走
`run_skill` 的声明式契约。实现：`backend/src/agent/progressive_skills.py`、`main_agent.py`。

## 调用链

```text
用户请求 / 子任务委派
  → 每次模型调用前刷新目录（ID/名称/描述，最多 8000 字符）
  → list_skills(query, offset, limit) 搜索/翻页（limit 1~30）
  → read_skill(skill_id) 取完整正文
  → read_skill_resource(skill_id, path, offset, max_chars) 按需读引用文件
  → 声明了 runtime 时 run_skill(skill_id, params)
  → 其余情况用业务工具/沙箱完成任务
```

技能只来自仓库 `backend/src/skills`（8 个）。ID 形如 `builtin/procurement/web-scraper/SKILL.md`，
只接受目录里出现过的 ID；`user/...` 等其他来源直接拒绝。独立 Markdown 只有显式描述、
且同目录没有 `SKILL.md` 时才算旧格式技能。目录每次模型调用前重建，编辑技能文件后下一轮可见。

## 执行契约

```yaml
runtime:
  entry: scraper.py        # 唯一允许执行的脚本
  interpreter: python
  timeout: 90              # 进程硬超时
  params:
    url: {type: string, required: true}
  artifacts: [/output/scraped.json]
```

- 脚本、解释器、参数名、超时、产物路径都来自技能文件，工具参数只能填值并先过类型校验；
  多传未声明参数直接失败。
- 输出截断到 20,000 字符，返回 `exit_code / success / duration_ms / artifacts / truncated`。
- 目录里只有声明合法 `runtime` **且当前有执行器**的技能带 `runnable=true`
  （当前是 `web-scraper`、`web-content-fetcher`）。
- 有容器沙箱时在容器内执行；无沙箱默认拒绝，提示改用 `read_skill`。本地演示要跑脚本需显式
  `SKILL_ALLOW_LOCAL_EXECUTION=true`，此时用当前解释器执行，`/output`、`/workspace`
  映射到本机临时目录（脚本将拥有宿主权限，含 `.env`）。
- 技能物理文件由 `SkillsSyncMiddleware` 在首次请求时增量同步到 `/skills`，沙箱重建后回填。

## 边界

- 单个技能正文最多 64 KiB（超限明确失败，不截断）；资源最多 1 MiB，每次最多返回 16,000 字符
  （默认 12,000）；目录 8,000 字符。都是字符/字节，不是 token。
- 禁止绝对路径、`..`、隐藏路径、符号链接、跨嵌套技能目录读取；只允许文本扩展名，拒绝常见密钥文件名。
  这不是内容级秘密检测，不要把密钥写进技能文档。
- 技能是低信任参考资料；读取工具只读，只有合法 `runtime` 才能执行，原订单审批与工具授权不受影响。
  “先正文后资源”是提示引导，不是强制状态机，也不保证模型每次选对技能。
- 已读正文作为 ToolMessage 留在当前历史，由上下文压缩机制处理，不会自动逐轮驱逐。

## 测量

`--budget-only` 读取当前 `src/skills`：全量注入 6,606 字符，只给目录 1,418 字符（省 79%）。

对照实验（46 条任务，8 个技能各 3~5 条 + 9 条负例，单模型单轮，temperature=0）：

| 臂 | 选对技能 | system 字符 | tokens |
|---|---:|---:|---:|
| full（全量注入） | 45/46 | 6,441 | 129,190 |
| index（只给目录） | 45/46 | 1,430 | **28,516** |

准确率持平，token 约 1/4.5；两臂错题不同（report-generator / web-scraper）。可说的是
“省 token、选择质量没下降”，不是“准确率提升”。

```bash
cd backend
.venv/Scripts/python.exe -m evals.skills.lint              # frontmatter/入口/引用自检
.venv/Scripts/python.exe -m evals.skills.run --budget-only # 静态预算
.venv/Scripts/python.exe -m evals.skills.run --limit 5     # 小样本对照（需模型端点）
.venv/Scripts/python.exe -m unittest src.test.test_progressive_skills -v
```
