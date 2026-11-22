#!/usr/bin/env bash
# 服务器端一键更新：备份 -> 拉代码 -> 构建 -> 重启 -> 健康检查 -> 失败回滚。
#
# 用法（在服务器仓库根目录）：
#   ./deploy/bt/update.sh
#
# 可选环境变量：
#   DEPLOY_BRANCH=main          部署分支
#   DEPLOY_REMOTE=origin        Git remote
#   APP_PORT=8000               宿主机回环端口，需与 .env 一致
#   FORCE_DEPLOY=1              代码没变化也强制重建
#
# 前置条件：已按 deploy/bt/README.md 完成首次部署，.env 已存在。

set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

BRANCH="${DEPLOY_BRANCH:-main}"
REMOTE="${DEPLOY_REMOTE:-origin}"
LOCK_FILE="${DEPLOY_LOCK_FILE:-$ROOT_DIR/data/.deploy.lock}"
ROLLBACK_IMAGE="rainclass-web:rollback"
COMPOSE=(docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml)

info() { printf '\033[1;34m[部署]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[注意]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[失败]\033[0m %s\n' "$*" >&2; exit 1; }

env_value() {
    local key="$1"
    [[ -f .env ]] || return 0
    sed -nE "s/^[[:space:]]*${key}[[:space:]]*=[[:space:]]*//p" .env \
        | tail -n 1 \
        | sed -E 's/^"(.*)"$/\1/; s/^'\''(.*)'\''$/\1/'
}

APP_PORT="${APP_PORT:-$(env_value APP_PORT)}"
APP_PORT="${APP_PORT:-8000}"
HEALTH_URL="http://127.0.0.1:${APP_PORT}/api/health"

command -v git >/dev/null 2>&1 || die "缺少 git"
command -v docker >/dev/null 2>&1 || die "缺少 docker"
command -v curl >/dev/null 2>&1 || die "缺少 curl"
command -v flock >/dev/null 2>&1 || die "缺少 flock（util-linux）"
docker compose version >/dev/null 2>&1 || die "缺少 docker compose 插件"
[[ -f .env ]] || die "找不到 .env，请先从 .env.example 创建并填写"
[[ -f deploy/bt/docker-compose.bt.yml ]] || die "缺少宝塔 compose 覆盖文件"
[[ -d .git ]] || die "当前目录不是 Git 仓库"

mkdir -p data

# 防止两个发布同时执行。
exec 9>"$LOCK_FILE"
flock -n 9 || die "已有另一个部署任务在执行（锁：$LOCK_FILE）"

CURRENT_BRANCH="$(git symbolic-ref --short HEAD 2>/dev/null || true)"
[[ -n "$CURRENT_BRANCH" ]] || die "当前是 detached HEAD，请先切回 $BRANCH"
[[ "$CURRENT_BRANCH" == "$BRANCH" ]] \
    || die "当前分支是 $CURRENT_BRANCH，部署分支是 $BRANCH；请先 git switch $BRANCH"

info "拉取 $REMOTE/$BRANCH ..."
git fetch --prune "$REMOTE" "$BRANCH"
TARGET_REV="$(git rev-parse "$REMOTE/$BRANCH")"
LOCAL_REV="$(git rev-parse HEAD)"

if [[ "$LOCAL_REV" == "$TARGET_REV" && "${FORCE_DEPLOY:-0}" != "1" ]]; then
    info "代码已是最新（$(git log -1 --format='%h %s')），无需发布"
    info "如需强制重建：FORCE_DEPLOY=1 ./deploy/bt/update.sh"
    exit 0
fi

git merge-base --is-ancestor "$LOCAL_REV" "$TARGET_REV" \
    || die "服务器分支与远端已分叉，请先人工处理 Git 状态，脚本不会强推或重置"

# 更新前做一致性备份；首次部署还没有数据库时跳过。
if [[ -f data/app.db ]]; then
    info "更新前备份数据库和密钥 ..."
    ./deploy/backup.sh || die "备份失败，已中止发布（旧版本仍在运行）"
else
    warn "尚未发现 data/app.db，跳过更新前备份"
fi

# 保留上一个可用镜像，健康检查失败时回滚。
if docker image inspect rainclass-web:latest >/dev/null 2>&1; then
    docker tag rainclass-web:latest "$ROLLBACK_IMAGE"
    info "已保留回滚镜像 $ROLLBACK_IMAGE"
fi

info "更新代码到 $(git log -1 --format='%h %s' "$TARGET_REV") ..."
git merge --ff-only "$TARGET_REV"

wait_health() {
    local tries="${1:-90}"
    local i
    for ((i = 1; i <= tries; i++)); do
        if curl -fsS --max-time 3 "$HEALTH_URL" >/dev/null 2>&1; then
            return 0
        fi
        sleep 1
    done
    return 1
}

rollback() {
    "${COMPOSE[@]}" logs --tail=80 app 2>/dev/null || true
    if docker image inspect "$ROLLBACK_IMAGE" >/dev/null 2>&1; then
        warn "尝试回滚到上一个镜像 ..."
        docker tag "$ROLLBACK_IMAGE" rainclass-web:latest
        if "${COMPOSE[@]}" up -d --no-deps app && wait_health 90; then
            warn "已回滚。请查看上面的日志定位问题。"
        else
            warn "回滚启动也失败了，请立即检查：${COMPOSE[*]} logs app"
        fi
    else
        warn "没有可用的回滚镜像，请检查日志。"
    fi
}

info "构建应用镜像（代码层已利用 Docker 缓存）..."
if ! "${COMPOSE[@]}" build app; then
    die "镜像构建失败；旧容器没有被替换，仍在线"
fi

info "重建并启动 app ..."
if ! "${COMPOSE[@]}" up -d --no-deps app; then
    rollback
    exit 1
fi

info "等待健康检查：$HEALTH_URL"
if ! wait_health 90 || ! curl -fsS --max-time 10 "$HEALTH_URL"; then
    printf '\n'
    rollback
    exit 1
fi
printf '\n'

"${COMPOSE[@]}" ps app
info "发布完成：$(git log -1 --format='%h %s')"
