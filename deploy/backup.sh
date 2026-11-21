#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

BACKUP_DIR="${BACKUP_DIR:-$ROOT_DIR/backups}"
KEEP="${BACKUP_KEEP:-14}"
STAMP="$(date +%Y%m%d-%H%M%S)"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

mkdir -p "$BACKUP_DIR"

if [[ ! -f "$ROOT_DIR/data/app.db" ]]; then
    echo "找不到 data/app.db，无法备份" >&2
    exit 1
fi

PY_BACKUP='
import sqlite3
import sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close()
src.close()
'

backup_database() {
    local target="$1"

    if command -v python3 >/dev/null 2>&1 && python3 -c 'import sqlite3' >/dev/null 2>&1; then
        python3 - "$ROOT_DIR/data/app.db" "$target" <<'PY'
import sqlite3
import sys
src = sqlite3.connect(sys.argv[1])
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close()
src.close()
PY
        return
    fi

    if command -v docker >/dev/null 2>&1; then
        if docker compose ps -q app 2>/dev/null | grep -q .; then
            docker compose exec -T app python -c "$PY_BACKUP" /data/app.db /data/.backup-app.db
        else
            docker compose run --rm --no-deps -T app python -c "$PY_BACKUP" /data/app.db /data/.backup-app.db
        fi
        cp "$ROOT_DIR/data/.backup-app.db" "$target"
        rm -f "$ROOT_DIR/data/.backup-app.db"
        return
    fi

    echo "需要宿主机 python3，或可用的 docker compose 来执行 SQLite 备份" >&2
    exit 1
}

# SQLite 在线备份，避免直接复制 WAL 导致数据库不一致。
backup_database "$TMP_DIR/app.db"

cp -a "$ROOT_DIR/data/encryption.key" "$TMP_DIR/" 2>/dev/null || true
cp -a "$ROOT_DIR/data/secret.key" "$TMP_DIR/" 2>/dev/null || true
cp -a "$ROOT_DIR/data/vapid_private.pem" "$TMP_DIR/" 2>/dev/null || true
cp -a "$ROOT_DIR/data/logs" "$TMP_DIR/logs" 2>/dev/null || true

ARCHIVE="$BACKUP_DIR/rainclass-$STAMP.tar.gz"
COPYFILE_DISABLE=1 tar -czf "$ARCHIVE" -C "$TMP_DIR" .
chmod 600 "$ARCHIVE"

# 只保留最近 KEEP 份
if [[ "$KEEP" =~ ^[0-9]+$ ]] && [[ "$KEEP" -gt 0 ]]; then
    OLD_FILES="$(ls -1t "$BACKUP_DIR"/rainclass-*.tar.gz 2>/dev/null | tail -n +"$((KEEP + 1))" || true)"
    if [[ -n "$OLD_FILES" ]]; then
        echo "$OLD_FILES" | xargs rm -f
    fi
fi

echo "备份完成: $ARCHIVE"
echo "注意：备份包含 data/encryption.key，请妥善保管，不要公开分享。"
