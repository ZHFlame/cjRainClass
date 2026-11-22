#!/usr/bin/env bash
# 在开发机执行：测试 -> 推送当前分支 -> SSH 到服务器执行 update.sh。
#
# 用法：
#   ./deploy/bt/release.sh root@your-server
#   REMOTE_DIR=/www/wwwroot/rainclass ./deploy/bt/release.sh root@your-server
#
# 可选：
#   SKIP_TESTS=1        跳过本地测试（不推荐）
#   DEPLOY_BRANCH=main  指定分支（默认当前分支）
#
# 建议先在 ~/.ssh/config 配好服务器别名，并使用 SSH key 登录。

set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

TARGET="${1:-}"
REMOTE_DIR="${REMOTE_DIR:-/www/wwwroot/rainclass}"
BRANCH="${DEPLOY_BRANCH:-$(git branch --show-current)}"

die() { printf '\033[1;31m[发布失败]\033[0m %s\n' "$*" >&2; exit 1; }

[[ -n "$TARGET" ]] || die "用法：$0 <user@host>"
[[ -n "$BRANCH" ]] || die "无法确定当前分支，请设置 DEPLOY_BRANCH"
[[ "$BRANCH" =~ ^[A-Za-z0-9._/-]+$ ]] || die "分支名不合法：$BRANCH"
command -v ssh >/dev/null 2>&1 || die "缺少 ssh"

# 只发布已提交内容；IDE 的 .idea 变更不影响发布。
DIRTY="$(git status --porcelain --untracked-files=no | grep -vE '^.. \.idea/' || true)"
[[ -z "$DIRTY" ]] || die "有未提交的已跟踪改动，请先提交：
$DIRTY"

UNTRACKED="$(git ls-files --others --exclude-standard | grep -vE '^plans\.md$' || true)"
if [[ -n "$UNTRACKED" ]]; then
    printf '\033[1;33m[注意]\033[0m 以下未跟踪文件不会上线，请确认是否需要提交：\n%s\n' "$UNTRACKED"
fi

if [[ "${SKIP_TESTS:-0}" != "1" ]]; then
    printf '\033[1;34m[发布]\033[0m 本地完整检查 ...\n'
    ./debug.sh --test
fi

printf '\033[1;34m[发布]\033[0m 推送 %s 到 origin ...\n' "$BRANCH"
git push origin "$BRANCH"

printf '\033[1;34m[发布]\033[0m 更新服务器 %s:%s ...\n' "$TARGET" "$REMOTE_DIR"
REMOTE_CMD="cd $(printf '%q' "$REMOTE_DIR") && DEPLOY_BRANCH=$(printf '%q' "$BRANCH") ./deploy/bt/update.sh"
ssh "$TARGET" "$REMOTE_CMD"
