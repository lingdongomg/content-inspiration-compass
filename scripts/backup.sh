#!/usr/bin/env bash
# TrackLens 全量备份（T9-F2）：pg_dump 自定义格式 + 元数据 JSON + 表行数/抽样快照
# 用法：scripts/backup.sh [输出目录]（默认 backups/tracklens-YYYYMMDD-HHMMSS）
# 环境变量：PG_CONTAINER（默认 tracklens-postgres）、POSTGRES_USER（tracklens）、POSTGRES_DB（tracklens）
# 备份范围：PostgreSQL 全部业务表与配置（含 app_settings / schema_migrations）；不包含 .env、API Key、Cookie、采集器登录态与本地媒体缓存。
set -euo pipefail
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CONTAINER="${PG_CONTAINER:-tracklens-postgres}"
PGUSER="${POSTGRES_USER:-tracklens}"
PGDB="${POSTGRES_DB:-tracklens}"
STAMP="$(date +%Y%m%d-%H%M%S)"
OUT_DIR="${1:-$ROOT_DIR/backups/tracklens-$STAMP}"
mkdir -p "$OUT_DIR"
OUT_DIR="$(cd "$OUT_DIR" && pwd)"
TMP_DUMP="/tmp/tracklens_backup_$$.dump"

echo "[backup] container=$CONTAINER db=$PGDB -> $OUT_DIR"
if ! docker inspect "$CONTAINER" >/dev/null 2>&1; then
  echo "[backup] ERROR: 未找到容器 $CONTAINER（请先 docker compose up -d postgres）" >&2
  exit 1
fi

# 备份一致性：短暂暂停本机 api/worker 容器（<数秒），使 dump 与行数/抽样快照处于同一静止时刻；
# 结束后（含异常退出）自动恢复。可用 APP_CONTAINERS 覆盖容器名（空格分隔），设为空可跳过暂停。
APP_CONTAINERS="${APP_CONTAINERS-tracklens-worker tracklens-api}"
PAUSED_CONTAINERS=()
unpause_apps() {
  for c in "${PAUSED_CONTAINERS[@]:-}"; do
    [[ -n "$c" ]] && docker unpause "$c" >/dev/null 2>&1 || true
  done
  PAUSED_CONTAINERS=()
}
trap unpause_apps EXIT
for c in $APP_CONTAINERS; do
  if docker ps --format '{{.Names}}' | grep -qx "$c"; then
    if docker pause "$c" >/dev/null 2>&1; then PAUSED_CONTAINERS+=("$c"); fi
  fi
done
if [[ ${#PAUSED_CONTAINERS[@]} -gt 0 ]]; then echo "[backup] 已短暂暂停：${PAUSED_CONTAINERS[*]}（结束后自动恢复）"; fi

# 1) pg_dump 自定义格式（容器内写文件再 docker cp，避免 Windows 管道二进制破坏）
docker exec "$CONTAINER" pg_dump -U "$PGUSER" -d "$PGDB" --format=custom --no-owner --no-privileges -f "$TMP_DUMP"
WIN_DUMP="$(cygpath -m "$OUT_DIR/db.dump")"
docker cp "$CONTAINER:$TMP_DUMP" "$WIN_DUMP"
docker exec "$CONTAINER" rm -f "$TMP_DUMP"

# 2) 每张表行数（恢复后逐表核对）
COUNTS_SQL="SELECT tablename, (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM public.%I', tablename), false, true, '')))[1]::text::bigint AS row_count FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
docker exec "$CONTAINER" psql -U "$PGUSER" -d "$PGDB" -At -F'|' -c "$COUNTS_SQL" > "$OUT_DIR/table_counts.txt"

# 3) 抽样数据（最新迁移 / 首个账号 / 首个作品 / 最新灵感卡），恢复后逐行比对
{
  docker exec "$CONTAINER" psql -U "$PGUSER" -d "$PGDB" -At -F'|' -c "SELECT 'latest_migration', COALESCE((SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1), '');"
  docker exec "$CONTAINER" psql -U "$PGUSER" -d "$PGDB" -At -F'|' -c "SELECT 'first_account', COALESCE((SELECT platform_uid || '|' || nickname FROM accounts ORDER BY created_at ASC, id ASC LIMIT 1), '');"
  docker exec "$CONTAINER" psql -U "$PGUSER" -d "$PGDB" -At -F'|' -c "SELECT 'first_work', COALESCE((SELECT platform_work_id || '|' || COALESCE(title, '') FROM works ORDER BY first_seen_at ASC, id ASC LIMIT 1), '');"
  docker exec "$CONTAINER" psql -U "$PGUSER" -d "$PGDB" -At -F'|' -c "SELECT 'latest_inspiration', COALESCE((SELECT source_type || '|' || COALESCE(excerpt, '') FROM inspirations ORDER BY created_at DESC, id DESC LIMIT 1), '');"
} > "$OUT_DIR/samples.txt"

DUMP_SHA="$(sha256sum "$OUT_DIR/db.dump" | awk '{print $1}')"
DUMP_BYTES="$(wc -c < "$OUT_DIR/db.dump" | tr -d ' ')"
TABLE_COUNT="$(grep -c '' "$OUT_DIR/table_counts.txt" || true)"
TOTAL_ROWS="$(awk -F'|' '{s+=$2} END {print s+0}' "$OUT_DIR/table_counts.txt")"
LATEST_MIGRATION="$(awk -F'|' '$1=="latest_migration" {print $2}' "$OUT_DIR/samples.txt")"
APP_VERSION="$( (cd "$ROOT_DIR" && git rev-parse --short HEAD 2>/dev/null) || echo unknown)"
CREATED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

cat > "$OUT_DIR/metadata.json" <<EOF
{
  "backup_format_version": 1,
  "created_at": "$CREATED_AT",
  "db_name": "$PGDB",
  "app_version": "$APP_VERSION",
  "latest_migration": "$LATEST_MIGRATION",
  "table_count": $TABLE_COUNT,
  "total_rows": $TOTAL_ROWS,
  "dump_file": "db.dump",
  "dump_bytes": $DUMP_BYTES,
  "dump_sha256": "$DUMP_SHA",
  "table_counts_file": "table_counts.txt",
  "samples_file": "samples.txt",
  "excluded": ["env_files", "api_keys", "cookies", "collector_credentials", "local_media_cache"]
}
EOF

unpause_apps

echo "[backup] OK tables=$TABLE_COUNT rows=$TOTAL_ROWS migration=$LATEST_MIGRATION"
echo "[backup] dump=$OUT_DIR/db.dump ($DUMP_BYTES bytes, sha256=${DUMP_SHA:0:16}…)"
echo "[backup] metadata=$OUT_DIR/metadata.json（不含 .env / API Key / Cookie / 媒体缓存）"
