界面截图。用 Playwright 驱动真实界面截的，不是拼图：

| 文件 | 内容 |
|---|---|
| `chat.png` | 一次完整对话：阶段条（思考→规划→执行→审查→完成）+ 7 个工具卡片 + markdown 表格 + "已通过评审" |
| `approval.png` | HITL 审批卡：`order_create` 中断，订单字段拆成表格，批准 / 拒绝 |
| `welcome.png` | 欢迎页与 4 个能力入口（README 里折叠显示） |

重拍方法（需要后端和前端都起着）：

```bash
./start_local.sh --demo --with-frontend      # 假 ERP + MCP + 后端 + 前端
# 然后用 Playwright 脚本驱动界面：填输入框 → Enter → 等 placeholder 不含"排队" → 截图
```

截图用 1440×960 视口、2× DPR。工具卡片需要右上角"显示工具调用"开关处于打开状态。
