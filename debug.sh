#!/usr/bin/env bash
# 一键启动本地调试环境，或运行完整检查。
#
# 用法：
#   ./debug.sh                  启动后端 :8000 + 前端 :5173，并打开浏览器
#   ./debug.sh --no-open        启动但不打开浏览器
#   ./debug.sh --backend        只启动后端
#   ./debug.sh --frontend       只启动前端（需要后端已运行）
#   ./debug.sh --test           运行后端 ruff/pytest 和前端类型检查/构建
#   ./debug.sh --no-install     跳过依赖安装检查
#
# 可用环境变量覆盖端口：
#   BACKEND_PORT=8010 FRONTEND_PORT=5180 ./debug.sh
#
# 日志写入 .debug/backend.log 与 .debug/frontend.log。

set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

VENV="$ROOT_DIR/.venv-backend"
FRONTEND_DIR="$ROOT_DIR/frontend"
LOG_DIR="$ROOT_DIR/.debug"
BACKEND_HOST="${YKT_DEBUG_HOST:-127.0.0.1}"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5173}"
LOG_LEVEL="${YKT_LOG_LEVEL:-DEBUG}"
INSPECT_ENABLED="${YKT_INSPECT_ENABLED:-false}"

MODE="dev"
OPEN_BROWSER=1
INSTALL_DEPS=1
BACKEND_PID=""
FRONTEND_PID=""
TEST_DATA_DIR=""

if [[ -t 1 ]]; then
  BOLD=$'\033[1m'
  DIM=$'\033[2m'
  GREEN=$'\033[32m'
  YELLOW=$'\033[33m'
  RED=$'\033[31m'
  RESET=$'\033[0m'
else
  BOLD="" DIM="" GREEN="" YELLOW="" RED="" RESET=""
fi

info() { printf '%s[调试]%s %s\n' "$BOLD" "$RESET" "$*"; }
ok() { printf '%s[完成]%s %s\n' "$GREEN" "$RESET" "$*"; }
warn() { printf '%s[注意]%s %s\n' "$YELLOW" "$RESET" "$*"; }
die() {
  printf '%s[失败]%s %s\n' "$RED" "$RESET" "$*" >&2
  exit 1
}

usage() {
  sed -n '2,15p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

for arg in "$@"; do
  case "$arg" in
    --test|--check)
      [[ "$MODE" == "dev" ]] || die "--test 不能与其他模式同时使用"
      MODE="test"
      ;;
    --backend)
      [[ "$MODE" == "dev" ]] || die "--backend 不能与其他模式同时使用"
      MODE="backend"
      ;;
    --frontend)
      [[ "$MODE" == "dev" ]] || die "--frontend 不能与其他模式同时使用"
      MODE="frontend"
      ;;
    --no-open) OPEN_BROWSER=0 ;;
    --no-install) INSTALL_DEPS=0 ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      warn "未知参数：$arg"
      usage
      exit 2
      ;;
  esac
done

cleanup() {
  local code=$?
  trap - EXIT INT TERM

  if [[ -n "$FRONTEND_PID" ]] || [[ -n "$BACKEND_PID" ]]; then
    printf '\n'
    info "正在停止调试进程…"
  fi
  if [[ -n "$FRONTEND_PID" ]]; then
    kill_tree "$FRONTEND_PID"
    wait "$FRONTEND_PID" 2>/dev/null || true
  fi
  if [[ -n "$BACKEND_PID" ]]; then
    kill_tree "$BACKEND_PID"
    wait "$BACKEND_PID" 2>/dev/null || true
  fi

  if [[ -n "$TEST_DATA_DIR" ]] && [[ -d "$TEST_DATA_DIR" ]]; then
    case "$TEST_DATA_DIR" in
      */rainclass-test.*) rm -rf -- "$TEST_DATA_DIR" ;;
    esac
  fi
  exit "$code"
}

kill_tree() {
  local pid="$1"
  local child
  for child in $(pgrep -P "$pid" 2>/dev/null || true); do
    kill_tree "$child"
  done
  kill "$pid" 2>/dev/null || true
}

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

require_command() {
  command -v "$1" >/dev/null 2>&1 || die "缺少命令：$1"
}

port_busy() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1
  else
    (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null
  fi
}

check_port() {
  local port="$1"
  local name="$2"
  if port_busy "$port"; then
    warn "$name 端口 $port 已被占用："
    lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true
    die "请先停止占用进程，或使用 BACKEND_PORT=8010 FRONTEND_PORT=5180 ./debug.sh"
  fi
}

prepare_python() {
  local py
  if [[ ! -x "$VENV/bin/python" ]]; then
    py="$(command -v python3.13 || command -v python3 || true)"
    [[ -n "$py" ]] || die "找不到 Python 3.13+，请先安装 Python。"
    "$py" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 13) else 1)' \
      || die "需要 Python 3.13+，当前：$("$py" --version 2>&1)"
    info "创建后端虚拟环境 .venv-backend…"
    "$py" -m venv "$VENV"
  fi

  "$VENV/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 13) else 1)' \
    || die "现有 .venv-backend 的 Python 低于 3.13，请删除后重试。"

  if [[ "$INSTALL_DEPS" -eq 1 ]]; then
    if ! "$VENV/bin/python" -c 'import fastapi, uvicorn, pytest, websockets, PIL' >/dev/null 2>&1 \
      || ! "$VENV/bin/python" -m ruff --version >/dev/null 2>&1; then
      info "安装后端依赖（backend[dev]）…"
      "$VENV/bin/python" -m pip install -e "backend[dev]"
    fi
  elif ! "$VENV/bin/python" -c 'import fastapi, uvicorn' >/dev/null 2>&1; then
    die "后端依赖未安装，请去掉 --no-install 后重试。"
  fi
}

prepare_frontend() {
  require_command node
  require_command npm

  node -e 'const major = Number(process.versions.node.split(".")[0]); process.exit(major >= 20 ? 0 : 1)' \
    || die "需要 Node.js 20+，当前：$(node --version)"

  if [[ "$INSTALL_DEPS" -eq 1 ]] && [[ ! -x "$FRONTEND_DIR/node_modules/.bin/vite" ]]; then
    info "安装前端依赖（npm install）…"
    if ! (cd "$FRONTEND_DIR" && npm install --no-audit --no-fund); then
      warn "npm install 失败，改用临时缓存重试…"
      (cd "$FRONTEND_DIR" && npm install --no-audit --no-fund \
        --cache "${TMPDIR:-/tmp}/rainclass-npm-cache")
    fi
  fi

  [[ -x "$FRONTEND_DIR/node_modules/.bin/vite" ]] \
    || die "前端依赖未安装，请去掉 --no-install 后重试。"
}

prepare_env() {
  if [[ ! -f "$ROOT_DIR/backend/.env" ]] && [[ -f "$ROOT_DIR/backend/.env.example" ]]; then
    cp "$ROOT_DIR/backend/.env.example" "$ROOT_DIR/backend/.env"
    chmod 600 "$ROOT_DIR/backend/.env" 2>/dev/null || true
    info "已从 backend/.env.example 创建 backend/.env"
  fi
}

wait_http() {
  local url="$1"
  local pid="$2"
  local tries="${3:-90}"
  local i
  for i in $(seq 1 "$tries"); do
    if curl -fsS --max-time 2 "$url" >/dev/null 2>&1; then
      return 0
    fi
    if [[ -n "$pid" ]] && ! kill -0 "$pid" 2>/dev/null; then
      return 1
    fi
    sleep 1
  done
  return 1
}

open_url() {
  local url="$1"
  if [[ "$OPEN_BROWSER" -eq 0 ]]; then
    return
  fi
  case "$(uname -s)" in
    Darwin) open "$url" >/dev/null 2>&1 || true ;;
    Linux) xdg-open "$url" >/dev/null 2>&1 || true ;;
    *) ;;
  esac
}

start_backend() {
  check_port "$BACKEND_PORT" "后端"
  mkdir -p "$LOG_DIR"
  chmod 700 "$LOG_DIR" 2>/dev/null || true
  : >"$LOG_DIR/backend.log"
  chmod 600 "$LOG_DIR/backend.log" 2>/dev/null || true

  info "启动后端：http://$BACKEND_HOST:$BACKEND_PORT"
  (
    cd "$ROOT_DIR/backend"
    export YKT_DATA_DIR="${YKT_DATA_DIR:-$ROOT_DIR/data}"
    export YKT_LOG_LEVEL="$LOG_LEVEL"
    # 调试时默认关闭每日巡检，避免启动后自动访问真实雨课堂。
    export YKT_INSPECT_ENABLED="$INSPECT_ENABLED"
    exec "$VENV/bin/python" -m uvicorn app.main:app \
      --host "$BACKEND_HOST" --port "$BACKEND_PORT" --reload
  ) >>"$LOG_DIR/backend.log" 2>&1 &
  BACKEND_PID=$!
}

start_frontend() {
  check_port "$FRONTEND_PORT" "前端"
  mkdir -p "$LOG_DIR"
  chmod 700 "$LOG_DIR" 2>/dev/null || true
  : >"$LOG_DIR/frontend.log"
  chmod 600 "$LOG_DIR/frontend.log" 2>/dev/null || true

  info "启动前端：http://127.0.0.1:$FRONTEND_PORT"
  (
    cd "$FRONTEND_DIR"
    export YKT_BACKEND_PORT="$BACKEND_PORT"
    exec npm run dev -- --host 127.0.0.1 --port "$FRONTEND_PORT" --strictPort
  ) >>"$LOG_DIR/frontend.log" 2>&1 &
  FRONTEND_PID=$!
}

run_checks() {
  info "检查后端代码风格…"
  (cd "$ROOT_DIR/backend" && "$VENV/bin/python" -m ruff check app tests)

  TEST_DATA_DIR="$(mktemp -d "${TMPDIR:-/tmp}/rainclass-test.XXXXXX")"
  info "运行后端测试…"
  (
    cd "$ROOT_DIR/backend"
    YKT_DATA_DIR="$TEST_DATA_DIR" \
      YKT_LOG_LEVEL=WARNING \
      YKT_INSPECT_ENABLED=false \
      YKT_PUSH_ENABLED=false \
      "$VENV/bin/python" -m pytest
  )

  info "运行前端单元测试…"
  (cd "$FRONTEND_DIR" && npm test)

  info "检查前端类型并构建…"
  (cd "$FRONTEND_DIR" && npm run build)

  ok "全部检查通过。"
}

if [[ "$MODE" != "frontend" ]]; then
  prepare_python
  prepare_env
fi
if [[ "$MODE" != "backend" ]]; then
  prepare_frontend
fi
if [[ "$MODE" != "test" ]]; then
  require_command curl
fi

if [[ "$MODE" == "test" ]]; then
  run_checks
  exit 0
fi

case "$MODE" in
  dev)
    start_backend
    start_frontend
    ;;
  backend)
    start_backend
    ;;
  frontend)
    start_frontend
    ;;
esac

if [[ -n "$BACKEND_PID" ]]; then
  info "等待后端健康检查…"
  if ! wait_http "http://$BACKEND_HOST:$BACKEND_PORT/api/health" "$BACKEND_PID" 90; then
    warn "后端未就绪，最近日志："
    tail -n 30 "$LOG_DIR/backend.log" 2>/dev/null || true
    die "后端启动失败。"
  fi
fi

if [[ -n "$FRONTEND_PID" ]]; then
  info "等待前端就绪…"
  FRONTEND_CHECK_URL="http://127.0.0.1:$FRONTEND_PORT/"
  if [[ -n "$BACKEND_PID" ]]; then
    FRONTEND_CHECK_URL="http://127.0.0.1:$FRONTEND_PORT/api/health"
  fi
  if ! wait_http "$FRONTEND_CHECK_URL" "$FRONTEND_PID" 60; then
    warn "前端未就绪，最近日志："
    tail -n 30 "$LOG_DIR/frontend.log" 2>/dev/null || true
    die "前端启动失败。"
  fi
fi

printf '\n'
ok "调试环境已就绪："
if [[ -n "$BACKEND_PID" ]]; then
  printf '  后端 API   %shttp://%s:%s/api/health%s\n' "$DIM" "$BACKEND_HOST" "$BACKEND_PORT" "$RESET"
  printf '  接口文档   %shttp://%s:%s/docs%s\n' "$DIM" "$BACKEND_HOST" "$BACKEND_PORT" "$RESET"
fi
if [[ -n "$FRONTEND_PID" ]]; then
  printf '  前端页面   %shttp://127.0.0.1:%s%s\n' "$BOLD" "$FRONTEND_PORT" "$RESET"
fi
printf '  调试日志   %s%s/%s\n' "$DIM" "$LOG_DIR" "$RESET"
printf '  实时日志   %stail -f %s/*.log%s\n' "$DIM" "$LOG_DIR" "$RESET"
printf '  停止调试   %sCtrl+C%s\n\n' "$BOLD" "$RESET"
if [[ -n "$BACKEND_PID" ]]; then
  info "日志级别：${LOG_LEVEL}；每日巡检：${INSPECT_ENABLED}。"
fi

if [[ -n "$FRONTEND_PID" ]]; then
  open_url "http://127.0.0.1:$FRONTEND_PORT"
elif [[ -n "$BACKEND_PID" ]]; then
  open_url "http://$BACKEND_HOST:$BACKEND_PORT/docs"
fi

while :; do
  backend_alive=0
  frontend_alive=0
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    backend_alive=1
  fi
  if [[ -n "$FRONTEND_PID" ]] && kill -0 "$FRONTEND_PID" 2>/dev/null; then
    frontend_alive=1
  fi
  if [[ "$backend_alive" -eq 0 ]] && [[ "$frontend_alive" -eq 0 ]]; then
    break
  fi
  sleep 1
done

warn "有调试进程退出，正在停止其余进程…"
exit 1
