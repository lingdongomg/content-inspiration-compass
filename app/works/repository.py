"""works 仓库：作品基础信息 upsert（T2-F1）、详情补全/统计更新/快照写入（T3-F1）。

- `upsert_work_brief`：发现任务与建档时写作品基础字段与当期互动数（不改 first_seen_at，不覆盖 detail_synced_at）；
- `apply_work_detail`：work_detail 任务补全标题/文案/话题/时长/发布时间/封面/链接/音乐/类型/统计并标记 detail_synced_at；
- `update_work_stats`：快照任务更新作品当前互动数（不触碰详情字段）；
- `upsert_work_snapshot`：按 (work_id, captured_at) 幂等写入快照，并计算相对上一快照的 delta_digg。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.collectors.models import WorkBrief, WorkDetail, WorkStats

_WORK_TYPE_MAP = {
    "video": "video",
    "image": "image",
    "image_album": "image",
    "images": "image",
}


def map_work_type(kind: str | None) -> str | None:
    """把采集器 kind 映射为 works.work_type；kind 缺失返回 None（表示不修改既有值）。"""
    if not kind:
        return None
    return _WORK_TYPE_MAP.get(kind.lower(), "other")


def _stats_tuple(stats: WorkStats) -> tuple[int | None, int | None, int | None, int | None, int | None]:
    """转换互动统计；None（上游缺失）保持 None，由 SQL 决定保留既有值或取列默认值。"""
    return (
        None if stats.digg is None else int(stats.digg),
        None if stats.comment is None else int(stats.comment),
        None if stats.collect is None else int(stats.collect),
        None if stats.share is None else int(stats.share),
        None if stats.play is None else int(stats.play),
    )


# 新行插入：互动数列为 NOT NULL DEFAULT 0，上游缺失时落列默认值；更新时一律 COALESCE 保留既有值。
_INSERT_STATS_SQL = "COALESCE(%s, 0), COALESCE(%s, 0), COALESCE(%s, 0), COALESCE(%s, 0), %s"
_UPDATE_STATS_SQL = (
    "digg = COALESCE(%s, digg), comment_count = COALESCE(%s, comment_count), "
    "collect_count = COALESCE(%s, collect_count), share_count = COALESCE(%s, share_count), "
    "play_count = COALESCE(%s, play_count)"
)


def upsert_work_brief(
    conn: Any,
    account_id: str,
    work: WorkBrief,
    *,
    now: datetime | None = None,
) -> str:
    """按 (platform, platform_work_id) 幂等写入/更新作品；返回 works.id（字符串 uuid）。"""
    captured_at = now or datetime.now(timezone.utc)
    work_type = map_work_type(work.kind) or "other"
    duration_sec = None if work.duration_ms is None else int(round(work.duration_ms / 1000.0))
    digg, comment, collect, share, play = _stats_tuple(work.stats)
    row = conn.execute(
        f"""
        INSERT INTO works (
            platform, platform_work_id, account_id, work_type, title, description, hashtags,
            duration_sec, publish_time, cover_url, share_url,
            digg, comment_count, collect_count, share_count, play_count,
            source, first_seen_at, last_synced_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                {_INSERT_STATS_SQL}, 'collector', %s, %s)
        ON CONFLICT (platform, platform_work_id) DO UPDATE SET
            title = COALESCE(EXCLUDED.title, works.title),
            description = COALESCE(EXCLUDED.description, works.description),
            hashtags = CASE WHEN COALESCE(cardinality(EXCLUDED.hashtags), 0) > 0
                            THEN EXCLUDED.hashtags ELSE works.hashtags END,
            duration_sec = COALESCE(EXCLUDED.duration_sec, works.duration_sec),
            publish_time = COALESCE(EXCLUDED.publish_time, works.publish_time),
            cover_url = COALESCE(EXCLUDED.cover_url, works.cover_url),
            share_url = COALESCE(EXCLUDED.share_url, works.share_url),
            digg = COALESCE(%s, works.digg),
            comment_count = COALESCE(%s, works.comment_count),
            collect_count = COALESCE(%s, works.collect_count),
            share_count = COALESCE(%s, works.share_count),
            play_count = COALESCE(%s, works.play_count),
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
            digg,
            comment,
            collect,
            share,
            play,
            captured_at,
            captured_at,
            digg,
            comment,
            collect,
            share,
            play,
        ),
    ).fetchone()
    return str(row[0])


def apply_work_detail(
    conn: Any,
    work_id: str,
    detail: WorkDetail,
    *,
    now: datetime,
) -> None:
    """把 work_detail 的完整字段写入 works 并标记 detail_synced_at（幂等更新）。

    字段缺失（None/空话题）时保留既有值，避免采集器局部字段缺失时把已有数据清空；
    media_url 不落库（仅在显式开启媒体下载策略时才会写入，见基线注释）。
    """
    duration_sec = None if detail.duration_ms is None else int(round(detail.duration_ms / 1000.0))
    digg, comment, collect, share, play = _stats_tuple(detail.stats)
    tags = list(detail.tags)
    conn.execute(
        f"""
        UPDATE works SET
            title = COALESCE(%s, title),
            description = COALESCE(%s, description),
            hashtags = CASE WHEN COALESCE(cardinality(%s::text[]), 0) > 0 THEN %s::text[] ELSE hashtags END,
            duration_sec = COALESCE(%s, duration_sec),
            publish_time = COALESCE(%s, publish_time),
            cover_url = COALESCE(%s, cover_url),
            share_url = COALESCE(%s, share_url),
            music_title = COALESCE(%s, music_title),
            music_author = COALESCE(%s, music_author),
            work_type = COALESCE(%s, work_type),
            {_UPDATE_STATS_SQL},
            detail_synced_at = %s,
            last_synced_at = %s
        WHERE id = %s
        """,
        (
            detail.title,
            detail.description,
            tags,
            tags,
            duration_sec,
            detail.created_at,
            detail.cover_url,
            detail.web_url,
            detail.music_title,
            detail.music_author,
            map_work_type(detail.kind),
            digg,
            comment,
            collect,
            share,
            play,
            now,
            now,
            work_id,
        ),
    )


def update_work_stats(conn: Any, work_id: str, stats: WorkStats, *, now: datetime) -> None:
    """快照任务：仅更新当前互动数与最近同步时间（不覆盖详情字段）。"""
    digg, comment, collect, share, play = _stats_tuple(stats)
    conn.execute(
        f"""
        UPDATE works SET
            {_UPDATE_STATS_SQL},
            last_synced_at = %s
        WHERE id = %s
        """,
        (digg, comment, collect, share, play, now, work_id),
    )


def upsert_work_snapshot(
    conn: Any,
    work_id: str,
    *,
    captured_at: datetime,
    stats: WorkStats,
) -> dict[str, Any]:
    """按 (work_id, captured_at) 幂等写入快照并计算 delta_digg（相对 captured_at 之前最近一条快照）。"""
    digg, comment, collect, share, play = _stats_tuple(stats)
    previous = conn.execute(
        """
        SELECT digg FROM work_snapshots
        WHERE work_id = %s AND captured_at < %s
        ORDER BY captured_at DESC
        LIMIT 1
        """,
        (work_id, captured_at),
    ).fetchone()
    delta_digg: int | None = None
    if previous is not None and previous[0] is not None and digg is not None:
        delta_digg = digg - int(previous[0])
    conn.execute(
        """
        INSERT INTO work_snapshots (
            work_id, captured_at, digg, comment_count, collect_count, share_count, play_count, delta_digg
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (work_id, captured_at) DO UPDATE SET
            digg = EXCLUDED.digg,
            comment_count = EXCLUDED.comment_count,
            collect_count = EXCLUDED.collect_count,
            share_count = EXCLUDED.share_count,
            play_count = EXCLUDED.play_count,
            delta_digg = EXCLUDED.delta_digg
        """,
        (work_id, captured_at, digg, comment, collect, share, play, delta_digg),
    )
    return {"captured_at": captured_at, "digg": digg, "delta_digg": delta_digg}
