---
name: web-content-fetcher
description: HTML转Markdown技能 - 将网页内容转换为结构化Markdown文本
scope: procurement
version: 1.1.0
runtime:
  entry: fetcher.py
  interpreter: python
  timeout: 90
  params:
    url:
      type: string
      required: true
      description: 目标网页 URL
    output:
      type: string
      default: /output/content.md
    max_length:
      type: integer
      default: 8000
      description: 最大输出字符数，对应命令行 --max-length
  artifacts:
    - /output/content.md
---

# HTML转Markdown技能

## 概述
将抓取的HTML网页内容转换为结构化的Markdown格式，便于Agent理解和引用。
本技能声明了 runtime 入口，因此目录中 `runnable=true`。

## 使用方式
调用 `run_skill`，参数按 schema 传：

```json
{"skill_id": "builtin/procurement/web-content-fetcher/SKILL.md",
 "params": {"url": "https://example.com/quote"}}
```

等效命令行（仅供排查）：
```bash
python <skill_dir>/fetcher.py --url <target_url> --output /output/content.md
```

## 参数说明
| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `url` | string | 是 | 目标网页URL |
| `output` | string | 否 | 输出Markdown路径，默认 /output/content.md |
| `max_length` | integer | 否 | 最大输出字符数，默认 8000 |

## 输出格式
纯Markdown文本，保留：
- 标题层级 (h1-h6)
- 列表 (ul/ol)
- 表格
- 链接
- 加粗/斜体

去除：
- 导航栏、页脚
- 广告区块
- 脚本/样式
- 冗余空白

## 依赖
- requests
- beautifulsoup4
- markdownify

## 配合使用
1. 先用 `web_search` 找到目标URL
2. 用本技能转换为Markdown
3. Agent直接阅读Markdown内容进行分析
