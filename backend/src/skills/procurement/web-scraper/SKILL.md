---
name: web-scraper
description: 网页抓取技能 - 抓取指定URL的网页内容，输出标题/正文/表格/链接 JSON
scope: procurement
version: 1.1.0
runtime:
  entry: scraper.py
  interpreter: python
  timeout: 90
  params:
    url:
      type: string
      required: true
      description: 目标网页 URL
    output:
      type: string
      default: /output/scraped.json
    selector:
      type: string
      default: body
    timeout:
      type: integer
      default: 30
  artifacts:
    - /output/scraped.json
---

# 网页抓取技能

## 概述
在沙箱环境中执行网页抓取，获取供应商报价页面、行业资讯等公开网页内容。
本技能声明了 runtime 入口，因此目录中 `runnable=true`。

## 使用方式
调用 `run_skill`，参数按下方 schema 传（不要自己拼 `python` 命令，也不要猜参数名）：

```json
{"skill_id": "builtin/procurement/web-scraper/SKILL.md",
 "params": {"url": "https://example.com/quote"}}
```

返回 `{success, exit_code, output, artifacts, duration_ms}`。`artifacts` 指向 `/output/` 下的结果文件，
用 `download_sandbox_file` 取回到 `/output/` 之外或直接引用其路径；不要用 `read_skill_resource`
读它（该工具只能读技能目录内的参考文件）。

脚本本身被调用的等效命令行（仅供排查，不要手工执行）：
```bash
python <skill_dir>/scraper.py --url <target_url> --output /output/scraped.json
```

## 参数说明
| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `url` | string | 是 | 目标网页URL |
| `output` | string | 否 | 输出JSON路径，默认 /output/scraped.json |
| `selector` | string | 否 | CSS选择器，默认 body |
| `timeout` | integer | 否 | 超时秒数，默认 30 |

## 输出格式
```json
{
  "url": "https://...",
  "title": "页面标题",
  "content": "提取的文本内容",
  "tables": [["表头1", "表头2"], ["数据1", "数据2"]],
  "links": [{"text": "链接文字", "href": "https://..."}],
  "scraped_at": "2024-01-01T00:00:00"
}
```

## 依赖
- requests
- beautifulsoup4
- lxml

## 注意事项
- 仅在沙箱内执行，不影响宿主机
- 遵守 robots.txt 规则
- 单次请求超时由 `timeout` 参数控制，进程整体超时由 runtime.timeout 硬限制
- 仅抓取公开可访问页面
