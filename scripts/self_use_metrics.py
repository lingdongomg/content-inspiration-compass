#!/usr/bin/env python3
"""7 天自用记录周度指标只读复算脚本（PRD §11 口径）。

用法：
    .venv/Scripts/python scripts/self_use_metrics.py
    DATABASE_URL=postgresql+psycopg://... .venv/Scripts/python scripts/self_use_metrics.py

只执行 SELECT，不修改任何数据。默认连接本机 Docker 产品栈 PostgreSQL（127.0.0.1:5433/tracklens）。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import psycopg  # noqa: E402

from app.db import normalize_dsn  # noqa: E402

DEFAULT_DSN = "postgresql+psycopg://tracklens:tracklens_dev_only@127.0.0.1:5433/tracklens"


def _one(conn, sql: str, params: tuple | None = None):
    return conn.execute(sql, params or ()).fetchone()


def collect_metrics(dsn: str) -> dict:
    with psycopg.connect(normalize_dsn(dsn), connect_timeout=5) as conn:
        published_7d = _one(
            conn,
            """
            SELECT count(*)::int FROM topics t
            WHERE t.status = 'published' AND t.updated_at >= now() - interval '7 days'
              AND EXISTS (SELECT 1 FROM topic_sources ts WHERE ts.topic_id = t.id)
            """,
        )[0]

        insp = _one(
            conn,
            "SELECT count(*)::int, count(*) FILTER (WHERE status = 'adopted')::int FROM inspirations",
        )
        insp_total, insp_adopted = int(insp[0] or 0), int(insp[1] or 0)

        topics = _one(
            conn,
            """
            SELECT count(*)::int,
                   count(*) FILTER (
                       WHERE EXISTS (
                           SELECT 1 FROM topic_sources ts
                           JOIN inspirations i ON i.id = ts.inspiration_id
                           WHERE ts.topic_id = t.id AND i.source_type = 'comment'
                       )
                   )::int
            FROM topics t
            """,
        )
        topics_total, topics_comment = int(topics[0] or 0), int(topics[1] or 0)

        my_work_states = conn.execute(
            "SELECT baseline_state, count(*)::int FROM my_works GROUP BY 1"
        ).fetchall()
        state_counts = {str(row[0]): int(row[1]) for row in my_work_states}
        my_total = sum(state_counts.values())
        above_or_on_track = state_counts.get("above", 0) + state_counts.get("on_track", 0)

        bi = _one(
            conn,
            """
            SELECT count(*)::int, count(*) FILTER (WHERE w.viral_index >= 70)::int
            FROM my_works m JOIN works w ON w.id = m.work_id
            """,
        )
        my_linked, my_bi70 = int(bi[0] or 0), int(bi[1] or 0)

        jobs = _one(
            conn,
            """
            SELECT count(*) FILTER (WHERE status IN ('succeeded', 'failed', 'dead'))::int,
                   count(*) FILTER (WHERE status = 'succeeded')::int
            FROM collection_jobs
            """,
        )
        job_terminal, job_ok = int(jobs[0] or 0), int(jobs[1] or 0)

        job_by_type = conn.execute(
            """
            SELECT job_type,
                   count(*) FILTER (WHERE status = 'succeeded')::int,
                   count(*) FILTER (WHERE status IN ('succeeded', 'failed', 'dead'))::int
            FROM collection_jobs GROUP BY 1 ORDER BY 1
            """
        ).fetchall()

        analyses = _one(
            conn,
            "SELECT count(*)::int, count(*) FILTER (WHERE edited_by_user)::int FROM work_analyses",
        )
        ai_total, ai_edited = int(analyses[0] or 0), int(analyses[1] or 0)

    def _ratio(num: int, den: int) -> str:
        return f"{num}/{den} = {(num / den * 100):.2f}%" if den else f"{num}/0 = N/A"

    return {
        "generated_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds"),
        "published_topics_from_inspiration_7d": published_7d,
        "inspiration_adoption": {"numerator": insp_adopted, "total": insp_total, "rate": _ratio(insp_adopted, insp_total)},
        "comment_source_topic_ratio": {
            "topics_with_comment_source": topics_comment,
            "total_topics": topics_total,
            "rate": _ratio(topics_comment, topics_total),
        },
        "my_works_baseline": {
            "counts": state_counts,
            "above_or_on_track": above_or_on_track,
            "total": my_total,
            "rate": _ratio(above_or_on_track, my_total),
        },
        "my_works_bi70": {"linked": my_bi70, "total_linked_works": my_linked, "rate": _ratio(my_bi70, my_linked)},
        "collection_job_success": {
            "succeeded": job_ok,
            "terminal": job_terminal,
            "rate": _ratio(job_ok, job_terminal),
            "by_type": [
                {"job_type": row[0], "succeeded": int(row[1]), "terminal": int(row[2])} for row in job_by_type
            ],
        },
        "ai_analysis_edited_by_user": {"edited": ai_edited, "total": ai_total, "rate": _ratio(ai_edited, ai_total)},
    }


def main() -> int:
    dsn = os.environ.get("DATABASE_URL") or os.environ.get("SELF_USE_DATABASE_URL") or DEFAULT_DSN
    print(json.dumps(collect_metrics(dsn), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())