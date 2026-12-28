#!/usr/bin/env bash
# TrackLens 恢复与校验（T9-F2）：校验备份 sha256 → 恢复到目标库 → 逐表行数与抽样数据比对
# 用法：scripts/restore.sh <backup_dir> [--db <TARGET_DB>] [--force] [--verify-only]
#   --db TARGET_DB   恢复到指定库（默认 POSTGRES_DB）；目标库不存在会自动创建
#   --force          目标库已存在且有表时，必须显式 --force（将 DROP DATABASE 重建，危险）
#   --verify-only    不恢复，仅核对备份完整性与目标库现有数据是否与备份一致
# 环境变量：PG_CONTAINER（默认 tracklens-postgres）、POSTGRES_USER（tracklens）、POSTGRES_DB（tracklens）
set -euo pipefail
export MSYS_NO_PATHCONV=1
export MSYS2_ARG_CONV_EXCL="*"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CONTAINER="${PG_CONTAINER:-tracklens-postgres}"
PGUSER="${POSTGRES_USER:-tracklens}"
DEFAULT_DB="${POSTGRES_DB:-tracklens}"

if [[ $# -lt 1 ]]; then
  echo "用法：$0 <backup_dir> [--db TARGET_DB] [--force] [--verify-only]" >&2
  exit 2
fi
BACKUP_DIR="$1"; shift
TARGET_DB="$DEFAULT_DB"
FORCE=0
VERIFY_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --db) TARGET_DB="${2:-}"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --verify-only) VERIFY_ONLY=1; shift ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

if [[ ! -d "$BACKUP_DIR" ]]; then echo "ERROR: 备份目录不存在：$BACKUP_DIR" >&2; exit 1; fi
BACKUP_DIR="$(cd "$BACKUP_DIR" && pwd)"
for f in metadata.json db.dump table_counts.txt samples.txt; do
  [[ -f "$BACKUP_DIR/$f" ]] || { echo "ERROR: 备份缺少 $f" >&2; exit 1; }
done
if ! docker inspect "$CONTAINER" >/dev/null 2>&1; then
  echo "ERROR: 未找到容器 $CONTAINER（请先 docker compose up -d postgres）" >&2
  exit 1
fi

# 1) 校验 sha256（metadata.json 中记录）
EXPECTED_SHA="$(sed -n 's/.*"dump_sha256": "\([0-9a-f]*\)".*/\1/p' "$BACKUP_DIR/metadata.json")"
ACTUAL_SHA="$(sha256sum "$BACKUP_DIR/db.dump" | awk '{print $1}')"
if [[ -z "$EXPECTED_SHA" || "$EXPECTED_SHA" != "$ACTUAL_SHA" ]]; then
  echo "[restore] ERROR: db.dump sha256 校验失败（expected=${EXPECTED_SHA:-空} actual=$ACTUAL_SHA）" >&2
  exit 1
fi
EXPECTED_MIGRATION="$(awk -F'|' '$1=="latest_migration" {print $2}' "$BACKUP_DIR/samples.txt")"
EXPECTED_TABLES="$(grep -c '' "$BACKUP_DIR/table_counts.txt" || true)"
EXPECTED_ROWS="$(awk -F'|' '{s+=$2} END {print s+0}' "$BACKUP_DIR/table_counts.txt")"
echo "[restore] 校验通过：backup=$BACKUP_DIR migration=${EXPECTED_MIGRATION:-?} tables=$EXPECTED_TABLES rows=$EXPECTED_ROWS"

counts_sql() {
  echo "SELECT tablename, (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM public.%I', tablename), false, true, '')))[1]::text::bigint AS row_count FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
}
samples_sql() {
  cat <<'SQL'
SELECT 'latest_migration', COALESCE((SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1), '');
SELECT 'first_account', COALESCE((SELECT platform_uid || '|' || nickname FROM accounts ORDER BY created_at ASC, id ASC LIMIT 1), '');
SELECT 'first_work', COALESCE((SELECT platform_work_id || '|' || COALESCE(title, '') FROM works ORDER BY first_seen_at ASC, id ASC LIMIT 1), '');
SELECT 'latest_inspiration', COALESCE((SELECT source_type || '|' || COALESCE(excerpt, '') FROM inspirations ORDER BY created_at DESC, id DESC LIMIT 1), '');
SQL
}

if [[ "$VERIFY_ONLY" -eq 0 ]]; then
  EXISTS="$(docker exec "$CONTAINER" psql -U "$PGUSER" -d postgres -At -c "SELECT 1 FROM pg_database WHERE datname = '$TARGET_DB'")"
  if [[ "$EXISTS" == "1" ]]; then
    EXISTING_TABLES="$(docker exec "$CONTAINER" psql -U "$PGUSER" -d "$TARGET_DB" -At -c "SELECT count(*) FROM pg_tables WHERE schemaname='public'")"
    if [[ "$EXISTING_TABLES" -gt 0 && "$FORCE" -ne 1 ]]; then
      echo "[restore] ERROR: 目标库 $TARGET_DB 已有 $EXISTING_TABLES 张表；如确认覆盖请显式加 --force（将 DROP DATABASE 重建，危险）" >&2
      exit 1
    fi
    if [[ "$FORCE" -eq 1 ]]; then
      echo "[restore] --force：DROP DATABASE $TARGET_DB WITH (FORCE) 并重建"
      docker exec "$CONTAINER" psql -U "$PGUSER" -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS \"$TARGET_DB\" WITH (FORCE)"
      docker exec "$CONTAINER" psql -U "$PGUSER" -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"$TARGET_DB\" OWNER \"$PGUSER\""
    fi
  else
    docker exec "$CONTAINER" psql -U "$PGUSER" -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE \"$TARGET_DB\" OWNER \"$PGUSER\""
  fi
  TMP_RESTORE="/tmp/tracklens_restore_$$.dump"
  WIN_DUMP="$(cygpath -m "$BACKUP_DIR/db.dump")"
docker cp "$WIN_DUMP" "$CONTAINER:$TMP_RESTORE"
  echo "[restore] pg_restore -> $TARGET_DB"
  docker exec "$CONTAINER" pg_restore -U "$PGUSER" -d "$TARGET_DB" --no-owner --no-privileges --exit-on-error "$TMP_RESTORE"
  docker exec "$CONTAINER" rm -f "$TMP_RESTORE"
fi

# 2) 行数逐表比对 + 抽样比对
TMP_COUNTS="$(mktemp)"
TMP_SAMPLES="$(mktemp)"
trap 'rm -f "$TMP_COUNTS" "$TMP_SAMPLES"' EXIT
docker exec "$CONTAINER" psql -U "$PGUSER" -d "$TARGET_DB" -At -F'|' -c "$(counts_sql)" > "$TMP_COUNTS"
if ! diff -u "$BACKUP_DIR/table_counts.txt" "$TMP_COUNTS" >/dev/null; then
  echo "[restore] ERROR: 表行数不一致（左=备份，右=恢复后）：" >&2
  diff -u "$BACKUP_DIR/table_counts.txt" "$TMP_COUNTS" | head -20 >&2
  exit 1
fi
# samples：多次 SELECT 需分开执行以保持每行一个语句输出
: > "$TMP_SAMPLES"
docker exec "$CONTAINER" psql -U "$PGUSER" -d "$TARGET_DB" -At -F'|' -c "SELECT 'latest_migration', COALESCE((SELECT version FROM schema_migrations ORDER BY version DESC LIMIT 1), '');" >> "$TMP_SAMPLES"
docker exec "$CONTAINER" psql -U "$PGUSER" -d "$TARGET_DB" -At -F'|' -c "SELECT 'first_account', COALESCE((SELECT platform_uid || '|' || nickname FROM accounts ORDER BY created_at ASC, id ASC LIMIT 1), '');" >> "$TMP_SAMPLES"
docker exec "$CONTAINER" psql -U "$PGUSER" -d "$TARGET_DB" -At -F'|' -c "SELECT 'first_work', COALESCE((SELECT platform_work_id || '|' || COALESCE(title, '') FROM works ORDER BY first_seen_at ASC, id ASC LIMIT 1), '');" >> "$TMP_SAMPLES"
docker exec "$CONTAINER" psql -U "$PGUSER" -d "$TARGET_DB" -At -F'|' -c "SELECT 'latest_inspiration', COALESCE((SELECT source_type || '|' || COALESCE(excerpt, '') FROM inspirations ORDER BY created_at DESC, id DESC LIMIT 1), '');" >> "$TMP_SAMPLES"
if ! diff -u "$BACKUP_DIR/samples.txt" "$TMP_SAMPLES" >/dev/null; then
  echo "[restore] ERROR: 抽样数据不一致（左=备份，右=恢复后）：" >&2
  diff -u "$BACKUP_DIR/samples.txt" "$TMP_SAMPLES" | head -20 >&2
  exit 1
fi
echo "[restore] VERIFIED db=$TARGET_DB tables=$EXPECTED_TABLES rows=$EXPECTED_ROWS samples=4/4 一致"
if [[ "$VERIFY_ONLY" -eq 0 && "$TARGET_DB" != "$DEFAULT_DB" ]]; then
  echo "[restore] 说明：已恢复到演练库 $TARGET_DB，未触碰主库 $DEFAULT_DB；确认无误后可自行 DROP DATABASE \"$TARGET_DB\"。"
fi
