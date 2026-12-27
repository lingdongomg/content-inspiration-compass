"""works 仓库：建档时 upsert 最近作品核心字段（T2-F1）。

只写作品基础信息与当期互动数；派生指标（爆款指数/起飞指数）与快照由 T3-F1/T3-F2 负责。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.collectors.models import WorkBrief

_WORK_TYPE_MAP = {
    "video": "video",
    "image": "image",
    "image_album": "image",
    "images": "image",
}


def upsert_work_brief(
    conn: Any,
    account_id: str,
    work: WorkBrief,
    *,
    now: datetime | None = None,
) -> str:
    """按 (platform, platform_work_id) 幂等写入/更新作品；返回 works.id（字符串 uuid）。"""
    captured_at = now or datetime.now(timezone.utc)
    work_type = _WORK_TYPE_MAP.get((work.kind or "").lower(), "other")
    duration_sec = None if work.duration_ms is None else int(round(work.duration_ms / 1000.0))
    stats = work.stats
    row = conn.execute(
        """
        INSERT INTO works (
            platform, platform_work_id, account_id, work_type, title, description, hashtags,
            duration_sec, publish_time, cover_url, share_url,
            digg, comment_count, collect_count, share_count, play_count,
            source, first_seen_at, last_synced_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'collector', %s, %s)
        ON CONFLICT (platform, platform_work_id) DO UPDATE SET
            title = EXCLUDED.title,
            description = EXCLUDED.description,
            hashtags = EXCLUDED.hashtags,
            duration_sec = EXCLUDED.duration_sec,
            publish_time = EXCLUDED.publish_time,
            cover_url = EXCLUDED.cover_url,
            share_url = EXCLUDED.share_url,
            digg = EXCLUDED.digg,
            comment_count = EXCLUDED.comment_count,
            collect_count = EXCLUDED.collect_count,
            share_count = EXCLUDED.share_count,
            play_count = EXCLUDED.play_count,
            last_synced_at = EXCLUDED.last_synced_at
        RETURNING id::text
        """,
        (
            work.platform,
            work.work_id,
            account_id,
            work_type,
            work.title,
            work.description,
            list(work.tags),
            duration_sec,
            work.created_at,
            work.cover_url,
            work.web_url,
            stats.digg,
            stats.comment,
            stats.collect,
            stats.share,
            stats.play,
            captured_at,
            captured_at,
        ),
    ).fetchone()
    return str(row[0])
