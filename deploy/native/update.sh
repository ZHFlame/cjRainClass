#!/usr/bin/env bash
# 服务器端原生部署更新：备份 -> 拉代码 -> 按需装依赖 -> 构建前端
# -> 重启 systemd -> 健康检查。
#
# 用法（root）：
#   /www/wwwroot/rainclass/deploy/native/update.sh
#
# 可选环境变量：
#   DEPLOY_BRANCH=main      部署分支
#   DEPLOY_REMOTE=origin    Git remote
#   APP_USER=rainclass      运行应用的系统用户
#   SERVICE=rainclass       systemd 服务名
#   FORCE_UPDATE=1          代码没变化也强制重建/重启

set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

BRANCH="${DEPLOY_BRANCH:-main}"
REMOTE="${DEPLOY_REMOTE:-origin}"
APP_USER="${APP_USER:-rainclass}"
SERVICE="${SERVICE:-rainclass}"
LOCK_FILE="${DEPLOY_LOCK_FILE:-$ROOT_DIR/data/.deploy.lock}"

info() { printf '\033[1;34m[部署]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[注意]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[失败]\033[0m %s\n' "$*" >&2; exit 1; }

[[ "$(id -u)" -eq 0 ]] || die "请用 root 执行（需要 systemctl 和切换 data 属主）"
command -v git >/dev/null 2>&1 || die "缺少 git"
command -v npm >/dev/null 2>&1 || die "缺少 npm（需要 Node.js 20+，见 README）"
command -v curl >/dev/null 2>&1 || die "缺少 curl"
command -v flock >/dev/null 2>&1 || die "缺少 flock（util-linux）"
command -v systemctl >/dev/null 2>&1 || die "缺少 systemd"
command -v sha256sum >/dev/null 2>&1 || die "缺少 sha256sum"
id "$APP_USER" >/dev/null 2>&1 || die "系统用户不存在：$APP_USER"
systemctl cat "$SERVICE" >/dev/null 2>&1 || die "systemd 服务不存在：$SERVICE（请先安装 rainclass.service）"
[[ -f .env ]] || die "找不到 .env"
[[ -x .venv/bin/uvicorn ]] || die "找不到 .venv/bin/uvicorn，请先完成首次安装"
[[ -d .git ]] || die "当前目录不是 Git 仓库"
[[ -d data ]] || die "找不到 data/ 目录"

mkdir -p data

# 防止并发发布。
exec 9>"$LOCK_FILE"
flock -n 9 || die "已有另一个部署任务在执行（锁：$LOCK_FILE）"

CURRENT_BRANCH="$(git symbolic-ref --short HEAD 2>/dev/null || true)"
[[ -n "$CURRENT_BRANCH" ]] || die "当前是 detached HEAD，请先切回 $BRANCH"
[[ "$CURRENT_BRANCH" == "$BRANCH" ]] \
    || die "当前分支是 $CURRENT_BRANCH，部署分支是 $BRANCH"

DIRTY="$(git status --porcelain --untracked-files=no || true)"
[[ -z "$DIRTY" ]] || die "服务器仓库有未提交改动，请先处理：
$DIRTY"

info "拉取 $REMOTE/$BRANCH ..."
git fetch --prune "$REMOTE" "$BRANCH"
TARGET_REV="$(git rev-parse "$REMOTE/$BRANCH")"
LOCAL_REV="$(git rev-parse HEAD)"

if [[ "$LOCAL_REV" == "$TARGET_REV" && "${FORCE_UPDATE:-0}" != "1" ]]; then
    info "代码已是最新（$(git log -1 --format='%h %s')），无需更新"
    info "强制重建：FORCE_UPDATE=1 $0"
    exit 0
fi

git merge-base --is-ancestor "$LOCAL_REV" "$TARGET_REV" \
    || die "服务器分支与远端已分叉，脚本不会强推或重置"

# SQLite 一致性备份；备份失败就中止，保持旧版本运行。
if [[ -f data/app.db ]]; then
    info "更新前备份 data/ ..."
    ./deploy/backup.sh || die "备份失败，已中止更新"
else
    warn "没有 data/app.db，跳过更新前备份"
fi

info "更新代码到 $(git log -1 --format='%h %s' "$TARGET_REV") ..."
git merge --ff-only "$TARGET_REV"

# 代码目录保持只读；data 必须归应用用户所有。
chown -R "$APP_USER:$APP_USER" data
chmod 700 data

# 只有 pyproject.toml 变化才重新安装 Python 依赖；代码本身是 editable 安装。
PY_HASH="$(sha256sum backend/pyproject.toml | awk '{print $1}')"
PY_STAMP=".venv/.pyproject.sha256"
if [[ ! -f "$PY_STAMP" || "$(cat "$PY_STAMP" 2>/dev/null || true)" != "$PY_HASH" ]]; then
    info "安装/更新 Python 依赖 ..."
    .venv/bin/pip install -e backend
    printf '%s\n' "$PY_HASH" > "$PY_STAMP"
fi

# 只有 package.json / package-lock.json 变化或 node_modules 不存在才 npm ci。
NODE_HASH="$(sha256sum frontend/package.json frontend/package-lock.json | sha256sum | awk '{print $1}')"
NODE_STAMP="frontend/node_modules/.package-lock.sha256"
if [[ ! -d frontend/node_modules || ! -f "$NODE_STAMP" \
    || "$(cat "$NODE_STAMP" 2>/dev/null || true)" != "$NODE_HASH" ]]; then
    info "安装/更新前端依赖 ..."
    (cd frontend && npm ci --no-audit --no-fund)
    printf '%s\n' "$NODE_HASH" > "$NODE_STAMP"
fi

# 保留上一份 dist；构建失败时恢复，避免线上突然没有前端文件。
if [[ -d frontend/dist ]]; then
    rm -rf frontend/dist.prev
    cp -a frontend/dist frontend/dist.prev
fi

info "构建前端 ..."
if ! (cd frontend && npm run build); then
    if [[ -d frontend/dist.prev ]]; then
        rm -rf frontend/dist
        mv frontend/dist.prev frontend/dist
    fi
    die "前端构建失败，已恢复上一份 dist；服务未重启"
fi

info "重启 $SERVICE ..."
systemctl restart "$SERVICE"

info "等待健康检查 http://127.0.0.1:8000/api/health ..."
ok=0
for _ in $(seq 1 90); do
    if curl -fsS --max-time 3 http://127.0.0.1:8000/api/health >/tmp/rainclass-health.json 2>/dev/null; then
        ok=1
        break
    fi
    if ! systemctl is-active --quiet "$SERVICE"; then
        break
    fi
    sleep 1
done

if [[ "$ok" != "1" ]]; then
    printf '\n'
    systemctl status "$SERVICE" --no-pager -l || true
    journalctl -u "$SERVICE" -n 120 --no-pager || true
    warn "上一份前端保留在 frontend/dist.prev"
    die "服务未通过健康检查；请检查日志后再决定是否回滚"
fi

rm -rf frontend/dist.prev
cat /tmp/rainclass-health.json
printf '\n'
info "更新完成：$(git log -1 --format='%h %s')"
