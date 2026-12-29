"""pytest 共享配置与 PostgreSQL 测试库夹具。

集成测试使用独立测试库 tracklens_test：每个测试会话开始 DROP/CREATE 并执行迁移；
数据库不可达时相关测试自动 skip（可通过 TEST_DATABASE_URL 或 TEST_PG_* 环境变量覆盖连接参数）。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 避免宿主机同名环境变量干扰配置默认值测试
for _key in (
    "LLM_DAILY_TOKEN_LIMIT",
    "LOG_LEVEL",
    "CORS_ORIGINS",
    "DATABASE_URL",
    "COLLECTOR_MIN_INTERVAL_SEC",
    "COLLECTOR_MAX_INTERVAL_SEC",
    "COLLECTOR_BURST_CAPACITY",
    "COLLECTOR_REFILL_PER_SEC",
):
    os.environ.pop(_key, None)

def pytest_configure(config):  # noqa: ARG001 - pytest hook
    """可选兼容开关：在不支持服务端预编译语句的嵌入式 PostgreSQL（如 PGlite socket）上跑集成测试时，
    设置 TEST_DISABLE_PREPARE=1 让 app.db.connect 不发送 PREPARE（普通 PostgreSQL 无需设置）。"""
    if os.environ.get("TEST_DISABLE_PREPARE") != "1":
        return
    import psycopg

    from app import db

    def _connect(database_url: str, *, connect_timeout: int | None = None):
        kwargs: dict[str, object] = {"autocommit": True, "prepare_threshold": None}
        if connect_timeout is not None:
            kwargs["connect_timeout"] = connect_timeout
        return psycopg.connect(db.normalize_dsn(database_url), **kwargs)

    db.connect = _connect  # type: ignore[assignment]


TEST_DB_NAME = "tracklens_test"
TRUNCATE_SQL = (
    "TRUNCATE TABLE collection_attempts, collection_jobs, work_snapshots, works, accounts, hot_items, "
    "keyword_subscriptions, inspirations, work_transcripts, work_analyses, llm_usage, topics, my_works, "
    "my_work_snapshots, activity_logs, comment_clusters, comment_demands, comments, hot_words, groups, tracks, weekly_reports, topic_scripts, my_work_review_slots, account_resolve_requests "
    "RESTART IDENTITY CASCADE"
)


def _connection_targets() -> tuple[str, str | None]:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit, None
    user = os.environ.get("TEST_PG_USER", "tracklens")
    password = os.environ.get("TEST_PG_PASSWORD", "tracklens_dev_only")
    host = os.environ.get("TEST_PG_HOST", "127.0.0.1")
    port = os.environ.get("TEST_PG_PORT", "5433")
    dsn = f"postgresql+psycopg://{user}:{password}@{host}:{port}/{TEST_DB_NAME}"
    admin_dsn = f"postgresql://{user}:{password}@{host}:{port}/postgres"
    return dsn, admin_dsn


@pytest.fixture(scope="session")
def test_dsn():
    from app import db

    dsn, admin_dsn = _connection_targets()
    try:
        if admin_dsn:
            import psycopg

            with psycopg.connect(admin_dsn, autocommit=True, connect_timeout=3) as admin_conn:
                admin_conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
                admin_conn.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
        with db.connect(dsn, connect_timeout=3) as conn:
            db.migrate(conn)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL test database unavailable ({type(exc).__name__}); start the product stack first")
    return dsn


@pytest.fixture
def conn(test_dsn):
    from app import db

    with db.connect(test_dsn, connect_timeout=3) as connection:
        connection.execute(TRUNCATE_SQL)
        # tags 表不被 TRUNCATE ... CASCADE 清理（system 种子需保留），只清自定义标签；
        # groups 不被 accounts 的 CASCADE 清空（group_members 会被清空），需显式清理；tracks 同理。
        connection.execute("DELETE FROM tags WHERE kind = 'custom'")
        connection.execute("DELETE FROM groups")
        connection.execute("DELETE FROM tracks")
        connection.execute("DELETE FROM app_settings WHERE key IN ('me.active_account_id', 'comment.replies_backoff_until')")
        yield connection
