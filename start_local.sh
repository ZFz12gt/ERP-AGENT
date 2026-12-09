#!/usr/bin/env bash
# 启动 ERP-AGENT（MCP Server + 后端 + 可选前端/假 ERP）
#
#   ./start_local.sh                                  用 backend/.env 里的模型（没 .env 则官方 deepseek-chat）
#   ./start_local.sh deepseek-chat https://api.deepseek.com  显式指定模型/端点
#   ./start_local.sh qwen3.5-9b http://127.0.0.1:8080/v1   自建/代理的 OpenAI 兼容端点
#   ./start_local.sh --demo                           同时起假 ERP(8081)，无需真实 ERP 后端
#   ./start_local.sh --with-frontend                  同时起前端(3000)
#   ./start_local.sh --docker                         保留 Docker 沙箱（否则 warm_pool=0）
#   ./start_local.sh --stop                           停掉 9000/8000/3000/8081
#
# Key 来源优先级：$DEEPSEEK_API_KEY > $API_KEY > backend/.env
# 模型/端点优先级：命令行参数 > $LLM_MODEL/$LLM_BASE_URL > backend/.env > 官方 deepseek-chat
# 官方 DeepSeek 不认识 thinking 扩展参数，脚本按端点自动设 LLM_THINKING（可用同名环境变量覆盖）
# 只导出环境变量，不改 backend/.env（env_utils.load_dotenv 用 override=False）
# MongoDB 建议先起：`docker run -d -p 27017:27017 mongo:6.0`

set -u

MODEL="${LLM_MODEL:-}"
BASE_URL="${LLM_BASE_URL:-}"
API_KEY="${API_KEY:-}"
WITH_FRONTEND=0
DEMO=0
WARM_POOL=0
ACTION=start
POS=()

while [ $# -gt 0 ]; do
  case "$1" in
    --stop) ACTION=stop ;;
    --with-frontend) WITH_FRONTEND=1 ;;
    --demo) DEMO=1 ;;
    --docker) WARM_POOL=1 ;;
    -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
    -*) echo "未知参数: $1"; exit 2 ;;
    *) POS+=("$1") ;;
  esac
  shift
done

[ ${#POS[@]} -ge 1 ] && MODEL="${POS[0]}"
[ ${#POS[@]} -ge 2 ] && BASE_URL="${POS[1]}"

ROOT="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$ROOT/backend"
LOGS="$BACKEND/.logs"
mkdir -p "$LOGS"

# backend/.env 只读（不写回）；参数/环境变量 > .env > 官方端点兜底
env_val() {
  [ -f "$BACKEND/.env" ] || return 0
  sed -n "s/^$1=//p" "$BACKEND/.env" | head -1 | tr -d '\r' | tr -d '"'
}

MODEL="${MODEL:-$(env_val LLM_MODEL)}"
MODEL="${MODEL:-deepseek-chat}"
BASE_URL="${BASE_URL:-$(env_val LLM_BASE_URL)}"
BASE_URL="${BASE_URL:-https://api.deepseek.com}"
API_KEY="${DEEPSEEK_API_KEY:-$API_KEY}"
API_KEY="${API_KEY:-$(env_val DEEPSEEK_API_KEY)}"

# 端点是否支持 thinking 扩展参数：官方 DeepSeek 不支持（会报未知参数）。
LLM_THINKING="${LLM_THINKING:-$(env_val LLM_THINKING)}"
if [ -z "$LLM_THINKING" ]; then
  case "$BASE_URL" in
    *api.deepseek.com*) LLM_THINKING=0 ;;
    *) LLM_THINKING=1 ;;
  esac
fi

case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) WIN=1 ;;
  *) WIN=0 ;;
esac

if [ -x "$BACKEND/.venv/Scripts/python.exe" ]; then
  PY="$BACKEND/.venv/Scripts/python.exe"
elif [ -x "$BACKEND/.venv/bin/python" ]; then
  PY="$BACKEND/.venv/bin/python"
else
  echo "找不到虚拟环境：$BACKEND/.venv（先 cd backend && python -m venv .venv && .venv/Scripts/python.exe -m pip install -r requirements.txt）"
  exit 2
fi

port_open() {
  "$PY" - "$1" <<'PYEOF'
import socket, sys
s = socket.socket(); s.settimeout(0.4)
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
PYEOF
}

port_pid() {
  if [ "$WIN" = "1" ]; then
    netstat -ano | grep ":$1 " | grep -q LISTENING && \
      netstat -ano | grep ":$1 " | grep LISTENING | awk '{print $5}' | head -1
  else
    ss -lptn "sport = :$1" 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2
  fi
}

kill_port() {
  local pid; pid="$(port_pid "$1")"
  if [ -n "${pid:-}" ]; then
    if [ "$WIN" = "1" ]; then taskkill //PID "$pid" //F >/dev/null 2>&1
    else kill -9 "$pid" >/dev/null 2>&1; fi
    echo "  已停 $2 (端口 $1, pid $pid)"
  else
    echo "  $2 (端口 $1) 未在运行"
  fi
}

wait_port() {  # port 名称 超时秒 日志
  local i=0
  while [ "$i" -lt "$3" ]; do
    port_open "$1" && return 0
    sleep 1; i=$((i + 1))
  done
  echo "  [fail] $2 在 $3 秒内没起来，日志尾部："
  tail -n 12 "$4" 2>/dev/null | sed 's/^/    /'
  return 1
}

if [ "$ACTION" = "stop" ]; then
  echo "停止服务："
  kill_port 3000 前端
  kill_port 8000 后端
  kill_port 9000 "MCP Server"
  kill_port 8081 "假 ERP"
  exit 0
fi

KEY_STATE=$([ -n "$API_KEY" ] && echo "已配置" || echo "未配置")
echo "配置：模型 $MODEL  ←  $BASE_URL（thinking=$LLM_THINKING, key $KEY_STATE）"

# 1) 端点自检：不通就别往下走，省得后端起不来还查半天
"$PY" - "$BASE_URL" "$MODEL" "$API_KEY" <<'PYEOF'
import json, sys, urllib.error, urllib.request
sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows GBK 控制台
base, model, key = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
if not key:
    print("  [fail] 没拿到 API Key：export DEEPSEEK_API_KEY=sk-... 或写进 backend/.env")
    sys.exit(3)
url = base + "/models"
req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}"})
try:
    with urllib.request.urlopen(req, timeout=10) as r:
        ids = [m.get("id") for m in (json.loads(r.read()).get("data") or [])]
except urllib.error.HTTPError as exc:
    hint = "（Key 无效或无权访问）" if exc.code in (401, 403) else ""
    print(f"  [fail] {url} 返回 {exc.code}{hint}")
    sys.exit(3)
except Exception as exc:
    print(f"  [fail] 连不上 {url} ({type(exc).__name__})。自建端点先确认服务已启动。")
    sys.exit(3)
if model not in ids:
    print(f"  [fail] 端点里没有模型 '{model}'。可用（前 20 个）：{', '.join(i for i in ids[:20] if i)}")
    sys.exit(3)
print(f"  [ok] 端点可用，共 {len(ids)} 个模型，'{model}' 在列表中")
PYEOF
[ $? -ne 0 ] && exit 3

# 2) 端口占用检查
for p in 9000 8000; do
  if port_open $p; then
    echo "  [fail] 端口 $p 已被占用。先执行：./start_local.sh --stop"
    exit 4
  fi
done
[ "$WITH_FRONTEND" = "1" ] && port_open 3000 && { echo "  [fail] 端口 3000 已被占用（先 --stop）"; exit 4; }
[ "$DEMO" = "1" ] && port_open 8081 && { echo "  [fail] 端口 8081 已被占用（先 --stop）"; exit 4; }

if ! port_open 27017; then
  echo "  ! MongoDB(27017) 没在运行：降级为 backend/.data/ 本地 JSON + 内存存储（重启即丢）"
  export STORAGE_ALLOW_LOCAL_FALLBACK=1
fi
if [ "$WARM_POOL" = "0" ]; then
  echo "  ! Docker 沙箱已关闭（warm_pool=0）：图表/文档生成会报沙箱不可用，加 --docker 打开"
fi

# 下三行只导出给本脚本启动的进程；不写 backend/.env（真实环境变量优先于 .env）
export LLM_MODEL="$MODEL" LLM_BASE_URL="$BASE_URL" LLM_THINKING DEEPSEEK_API_KEY="$API_KEY"
export EVAL_ALLOW_CUSTOM_ENDPOINT=1 SANDBOX_WARM_POOL_SIZE="$WARM_POOL"

# 3) 假 ERP (8081，可选) —— 没有真实 ERP 时让工具调用有真实返回
if [ "$DEMO" = "1" ]; then
  echo "启动假 ERP (8081) ..."
  ( cd "$ROOT" && exec nohup "$PY" demo/mock_erp.py ) > "$LOGS/erp.log" 2>&1 </dev/null &
  wait_port 8081 "假 ERP" 20 "$LOGS/erp.log" || exit 5
fi

# 4) MCP Server (9000) —— 必须在后端之前
# 注意：重定向要挂在整个子 shell 上并 exec，否则后台进程会继承调用方的
# stdout（脚本被 `| tee` 之类管道包住时会一直收不到 EOF，看起来像卡死）。
echo "启动 MCP Server (9000) ..."
( cd "$BACKEND" && exec nohup "$PY" -m src.mcp_server.server_main ) > "$LOGS/mcp.log" 2>&1 </dev/null &
wait_port 9000 "MCP Server" 40 "$LOGS/mcp.log" || exit 5

# 5) 后端 API (8000)
echo "启动后端 API (8000) ..."
( cd "$BACKEND" && exec nohup "$PY" -m src.api_view.web_main ) > "$LOGS/web.log" 2>&1 </dev/null &
if ! wait_port 8000 "后端 API" 90 "$LOGS/web.log"; then
  kill_port 9000 "MCP Server"; exit 5
fi

# 6) 前端 (3000，可选)
if [ "$WITH_FRONTEND" = "1" ]; then
  echo "启动前端 (3000) ..."
  ( cd "$ROOT/frontend" && exec npm run dev ) > "$LOGS/frontend.log" 2>&1 </dev/null &
  wait_port 3000 前端 120 "$LOGS/frontend.log" || echo "  （前端没起来，后端不受影响）"
fi

echo
echo "就绪："
echo "  后端  http://127.0.0.1:8000/health"
[ "$WITH_FRONTEND" = "1" ] && echo "  前端  http://localhost:3000"
[ "$DEMO" = "1" ] && echo "  假 ERP http://127.0.0.1:8081/api/suppliers/page"
echo "  日志  $LOGS/{erp,mcp,web,frontend}.log"
echo "  停止  ./start_local.sh --stop"
echo "  提示：23 个 MCP 工具在首条消息到达时才加载，启动完看到的是登录器日志"
echo
echo "冒烟（120 秒超时，走真实 SSE）："
echo "  curl -N -s -X POST http://127.0.0.1:8000/api/chat/stream -H 'Content-Type: application/json' \\"
echo "    -d '{\"message\":\"reply with just: ok\",\"user_id\":\"me\",\"username\":\"me\",\"thread_id\":\"smoke-1\"}'"
