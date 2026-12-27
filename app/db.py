"""数据库连接与 SQL-first 迁移 runner（design.md D2 / T0-F2）。

约定
- 迁移文件位于 app/migrations/，文件名 `NNN_name.sql`（如 001_baseline.sql），按版本号排序执行；
- 记录表 schema_migrations(version, name, checksum, applied_at)；
- 每个迁移在单个事务内执行 SQL 并写入记录，失败整体回滚；
- 已应用迁移跳过；若文件 checksum 与记录不一致则拒绝继续（防止修改历史迁移）；
- 已应用的迁移文件不可修改，新变更只新增 002_*.sql 及后续编号。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

import psycopg

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_FILENAME_RE = re.compile(r"^(\d{3,})_([a-z0-9_]+)\.sql$")

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version    text PRIMARY KEY,
    name       text NOT NULL,
    checksum   text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
)
"""


class MigrationError(RuntimeError):
    """迁移过程中的可预期错误（文件非法、checksum 冲突等）。"""


@dataclass(frozen=True)
class Migration:
    version: str
    name: str
    path: Path
    sql: str
    checksum: str


def normalize_dsn(database_url: str) -> str:
    """把 SQLAlchemy 风格 URL（postgresql+psycopg://）转成 psycopg 可用的 DSN。"""
    prefix = "postgresql+psycopg://"
    if database_url.startswith(prefix):
        return "postgresql://" + database_url[len(prefix):]
    return database_url


def connect(database_url: str, *, connect_timeout: int | None = None) -> psycopg.Connection:
    """以 autocommit 模式连接；事务边界由 conn.transaction() 显式控制。"""
    kwargs: dict[str, object] = {"autocommit": True}
    if connect_timeout is not None:
        kwargs["connect_timeout"] = connect_timeout
    return psycopg.connect(normalize_dsn(database_url), **kwargs)


def load_migrations(migrations_dir: Path = MIGRATIONS_DIR) -> list[Migration]:
    """读取并校验迁移目录下所有 SQL 文件（按版本号升序）。"""
    if not migrations_dir.is_dir():
        raise MigrationError(f"migrations directory not found: {migrations_dir}")
    migrations: list[Migration] = []
    seen: set[str] = set()
    for path in sorted(migrations_dir.glob("*.sql")):
        match = _FILENAME_RE.match(path.name)
        if match is None:
            raise MigrationError(f"invalid migration filename: {path.name} (expected NNN_name.sql)")
        version, name = match.group(1), match.group(2)
        if version in seen:
            raise MigrationError(f"duplicate migration version: {version}")
        seen.add(version)
        raw = path.read_bytes()
        migrations.append(
            Migration(
                version=version,
                name=name,
                path=path,
                sql=raw.decode("utf-8"),
                checksum=hashlib.sha256(raw).hexdigest(),
            )
        )
    migrations.sort(key=lambda m: m.version)
    return migrations


def ensure_migrations_table(conn: psycopg.Connection) -> None:
    with conn.transaction():
        conn.execute(SCHEMA_MIGRATIONS_DDL)


def applied_migrations(conn: psycopg.Connection) -> dict[str, str]:
    """返回已应用迁移的 {version: checksum}；记录表不存在时返回空字典。"""
    exists = conn.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL").fetchone()
    if not exists or not exists[0]:
        return {}
    rows = conn.execute("SELECT version, checksum FROM schema_migrations ORDER BY version").fetchall()
    return {row[0]: row[1] for row in rows}


def apply_migration(conn: psycopg.Connection, migration: Migration) -> None:
    """在单个事务中执行迁移 SQL 并写入记录；失败整体回滚并原样抛出异常。"""
    with conn.transaction():
        conn.execute(migration.sql)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
            (migration.version, migration.name, migration.checksum),
        )


def migrate(conn: psycopg.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> list[Migration]:
    """执行所有未应用迁移，返回本次新应用列表；已应用迁移 checksum 不一致时抛 MigrationError。"""
    migrations = load_migrations(migrations_dir)
    ensure_migrations_table(conn)
    applied = applied_migrations(conn)

    pending: list[Migration] = []
    for migration in migrations:
        recorded = applied.get(migration.version)
        if recorded is None:
            pending.append(migration)
        elif recorded != migration.checksum:
            raise MigrationError(
                "checksum mismatch for applied migration "
                f"{migration.version}_{migration.name}: "
                f"recorded={recorded[:12]} file={migration.checksum[:12]}"
            )

    for migration in pending:
        apply_migration(conn, migration)
    return pending
