"""作品详情与快照序列查询（T3-F4）。

- `get_work_detail`：作品完整字段 + 快照序列（按 captured_at 升序，缺失值为 None 不补零）+ 下游入口状态
  （转写是否已有、拆解报告是否已有、已采评论数、最新灵感卡）；
- `get_work_snapshots`：仅快照序列；作品不存在返回 None。
"""

from __future__ import annotations

from typing import Any

from app.works.listing import _FROM_SQL, _SELECT_COLUMNS_SQL, _shape_item


def _fetch_snapshots(conn: Any, work_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT captured_at, digg, comment_count, collect_count, share_count, play_count, delta_digg
        FROM work_snapshots
        WHERE work_id = %s
        ORDER BY captured_at ASC
        """,
        (work_id,),
    ).fetchall()
    return [
        {
            "captured_at": row[0],
            "digg": row[1],
            "comment_count": row[2],
            "collect_count": row[3],
            "share_count": row[4],
            "play_count": row[5],
            "delta_digg": row[6],
        }
        for row in rows
    ]


def _entry_states(conn: Any, work_id: str) -> dict[str, Any]:
    transcript = conn.execute(
        "SELECT 1 FROM work_transcripts WHERE work_id = %s", (work_id,)
    ).fetchone()
    analysis = conn.execute(
        "SELECT status, edited_by_user, model, prompt_version, updated_at FROM work_analyses WHERE work_id = %s",
        (work_id,),
    ).fetchone()
    comment_row = conn.execute(
        """
        SELECT count(*)::int,
               count(*) FILTER (WHERE parent_id IS NULL)::int
        FROM comments WHERE work_id = %s
        """,
        (work_id,),
    ).fetchone()
    inspiration = conn.execute(
        """
        SELECT id::text, insight_type, status, created_at
        FROM inspirations
        WHERE source_type = 'work' AND source_id = %s
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (work_id,),
    ).fetchone()
    return {
        "transcript": {"available": transcript is not None},
        "analysis": {
            "available": analysis is not None,
            "status": analysis[0] if analysis else None,
            "edited_by_user": bool(analysis[1]) if analysis else False,
            "model": analysis[2] if analysis else None,
            "prompt_version": analysis[3] if analysis else None,
            "updated_at": analysis[4] if analysis else None,
        },
        "comments": {
            "collected": int(comment_row[0] or 0),
            "top_level": int(comment_row[1] or 0),
        },
        "inspiration": (
            {
                "id": inspiration[0],
                "insight_type": inspiration[1],
                "status": inspiration[2],
                "created_at": inspiration[3],
            }
            if inspiration
            else None
        ),
    }


def get_work_detail(conn: Any, work_id: str) -> dict[str, Any] | None:
    cursor = conn.execute(
        f"SELECT {_SELECT_COLUMNS_SQL} {_FROM_SQL} WHERE w.id = %s",
        (work_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    columns = [desc.name for desc in cursor.description]
    item = _shape_item(dict(zip(columns, row)))
    item["snapshots"] = _fetch_snapshots(conn, work_id)
    item["entries"] = _entry_states(conn, work_id)
    return item


def get_work_snapshots(conn: Any, work_id: str) -> list[dict[str, Any]] | None:
    exists = conn.execute("SELECT 1 FROM works WHERE id = %s", (work_id,)).fetchone()
    if exists is None:
        return None
    return _fetch_snapshots(conn, work_id)


def get_work_source(conn: Any, work_id: str) -> dict[str, Any] | None:
    """灵感卡校验用：读取作品来源信息（标题/文案/链接/赛道）。"""
    row = conn.execute(
        """
        SELECT w.id::text, w.platform, w.platform_work_id, w.title, w.description, w.share_url,
               w.cover_url, a.track_id::text
        FROM works w JOIN accounts a ON a.id = w.account_id
        WHERE w.id = %s
        """,
        (work_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row[0],
        "platform": row[1],
        "platform_work_id": row[2],
        "title": row[3],
        "description": row[4],
        "share_url": row[5],
        "cover_url": row[6],
        "track_id": row[7],
    }
