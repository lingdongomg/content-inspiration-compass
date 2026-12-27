"""迁移 CLI：python -m app.migrate [migrate|status]

- 默认命令 migrate：执行所有待应用迁移（容器启动时由 compose 的 api.command 调用）
- status：列出每个迁移的 applied / pending 状态与 checksum 前缀
- 连接串默认取环境变量 DATABASE_URL，也可用 --dsn 指定
"""

from __future__ import annotations

import argparse
import os
import sys

from app import db


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.migrate",
        description="TrackLens SQL-first database migrations",
    )
    parser.add_argument("command", nargs="?", default="migrate", choices=["migrate", "status"])
    parser.add_argument("--dsn", default=os.environ.get("DATABASE_URL", ""), help="默认读取 DATABASE_URL")
    args = parser.parse_args(argv)

    if not args.dsn:
        print("DATABASE_URL is not set (or pass --dsn)", file=sys.stderr)
        return 2

    migrations = db.load_migrations()
    with db.connect(args.dsn) as conn:
        if args.command == "status":
            applied = db.applied_migrations(conn)
            for migration in migrations:
                state = "applied" if migration.version in applied else "pending"
                print(f"{migration.version}_{migration.name}  {state}  sha256={migration.checksum[:12]}")
            return 0

        newly_applied = db.migrate(conn)
        if newly_applied:
            for migration in newly_applied:
                print(f"applied {migration.version}_{migration.name}")
        else:
            print("database is up to date (0 applied)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
