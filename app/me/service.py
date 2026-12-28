"""我的账号复盘服务（T8-F1–F5）。

- 绑定/解绑：账号 role=me 即我的账号；解绑仅改回 benchmark，不删除 my_works/works 历史；
- 我的作品：CSV/XLSX 导入模板（works 链接或 ID、标题、发布时间、时长、播放/点赞/评论/收藏/分享/涨粉、完播率、平均播放时长、2 秒跳出率），
  整批校验（行级错误整批拒绝）+ 按 (account_id, platform_work_id) 幂等 upsert；手动新建/编辑/删除；
- 对标分位：同平台、近 90 天、对标池（排除 role=me/dropped；我的账号有赛道时取同赛道池）的互动量 E 与互动率 IR 分位/中位数，
  样本不足 30 条不给分位并标注「样本不足」；
- 快照与超预期：2h/24h/72h/7d 阶段快照；个人基线 = 同账号其他作品近 20 条互动量中位数（不足 20 条 → unknown + 样本不足提示）；
  24h 互动量/基线 ≥1.5 → above，<0.7 → below，其余 on_track；
- 归因标签：预设（选题/标题/封面/前3秒/结构/时长/发布时间/音乐）+ 自定义，持久化 my_works.attribution_tags 并支持筛选；
- 评论回流：我的作品自动关联/创建 works 行（work_id），评论采集/聚类/需求/神评/问答复用 T6 同一套接口与页面组件。
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import statistics
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from app.imports import service as import_service
from app.metrics.thresholds import MetricThresholds
from app.works.metrics import percentile_rank

SHANGHAI = timezone(timedelta(hours=8))
ATTRIBUTION_PRESETS: tuple[str, ...] = ("选题", "标题", "封面", "前3秒", "结构", "时长", "发布时间", "音乐")
STAGES: tuple[str, ...] = ("2h", "24h", "72h", "7d")
STAGE_LABELS: dict[str, str] = {"2h": "发布后 2 小时", "24h": "发布后 24 小时", "72h": "发布后 72 小时", "7d": "发布后 7 天"}
SNAPSHOT_STAGES: tuple[str, ...] = ("2h", "24h", "72h", "7d", "manual", "import")
BASELINE_SAMPLE_SIZE = 20
MAX_ROWS = 5000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ERRORS = 200
BASELINE_ABOVE = 1.5
BASELINE_BELOW = 0.7
BASELINE_HINT_INSUFFICIENT = "历史样本不足"
QUESTION_MARKS = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]+")

MY_WORK_TEMPLATE_COLUMNS: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ("share_url", "作品链接", "https://www.douyin.com/video/7430726516528401698", ("作品链接", "链接", "share_url", "web_url")),
    ("platform_work_id", "作品ID", "7430726516528401698", ("作品id", "平台作品id", "aweme_id", "platform_work_id")),
    ("title", "标题", "装修预算翻倍的 3 个隐藏增项", ("标题", "title")),
    ("publish_time", "发布时间", "2026-12-20 19:30:00", ("发布时间", "publish_time")),
    ("duration_sec", "时长", "45", ("时长", "时长秒", "duration_sec")),
    ("play_count", "播放量", "12000", ("播放量", "播放", "play_count")),
    ("digg_count", "点赞", "300", ("点赞", "点赞数", "digg_count")),
    ("comment_count", "评论", "40", ("评论", "评论数", "comment_count")),
    ("collect_count", "收藏", "120", ("收藏", "收藏数", "collect_count")),
    ("share_count", "分享", "15", ("分享", "分享数", "share_count")),
    ("follower_gain", "涨粉", "25", ("涨粉", "涨粉数", "follower_gain")),
    ("completion_rate", "完播率", "35%", ("完播率", "completion_rate")),
    ("avg_watch_sec", "平均播放时长", "18.5", ("平均播放时长", "平均播放时长秒", "avg_watch_sec")),
    ("bounce_2s_rate", "2秒跳出率", "28%", ("2秒跳出率", "2s跳出率", "bounce_2s_rate")),
)


class MeError(ValueError):
    """我的账号复盘业务校验错误（400）。"""


class NotFoundError(LookupError):
    """资源不存在（404）。"""


# --------------------------------------------------------------------------- 基础工具


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: Any) -> Any:
    if isinstance(value, datetime):
        return (value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()
    return value


def _parse_uuid(value: Any, *, resource: str = "my_work") -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise NotFoundError(f"{resource} not found: {value}") from None


ACTIVE_ME_SETTING_KEY = "me.active_account_id"
_ME_ACCOUNT_SELECT = """
    SELECT a.id::text, a.platform, a.platform_uid, a.nickname, a.avatar_url, a.douyin_id, a.bio,
           a.followers, a.following_count, a.total_likes, a.works_count, a.role, a.status, a.source,
           a.track_id::text, t.name, a.last_synced_at, a.created_at
    FROM accounts a LEFT JOIN tracks t ON t.id = a.track_id
"""
_ME_ACCOUNT_KEYS = (
    "id", "platform", "platform_uid", "nickname", "avatar_url", "douyin_id", "bio", "followers",
    "following_count", "total_likes", "works_count", "role", "status", "source", "track_id", "track_name",
    "last_synced_at", "created_at",
)


def _shape_me_account(row: tuple[Any, ...], *, is_active: bool) -> dict[str, Any]:
    data = dict(zip(_ME_ACCOUNT_KEYS, row))
    data["last_synced_at"] = _iso(data.get("last_synced_at"))
    data["created_at"] = _iso(data.get("created_at"))
    data["is_active"] = is_active
    return data


def _read_active_me_id(conn: Any) -> str | None:
    row = conn.execute(
        "SELECT value #>> '{}' FROM app_settings WHERE key = %s", (ACTIVE_ME_SETTING_KEY,)
    ).fetchone()
    if row is None or row[0] is None:
        return None
    try:
        return str(uuid.UUID(str(row[0])))
    except (ValueError, AttributeError, TypeError):
        return None


def _write_active_me_id(conn: Any, account_id: str) -> None:
    conn.execute(
        """
        INSERT INTO app_settings (key, value, updated_at) VALUES (%s, %s::jsonb, now())
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()
        """,
        (ACTIVE_ME_SETTING_KEY, json.dumps(str(account_id))),
    )


def _clear_active_me_id(conn: Any) -> None:
    conn.execute("DELETE FROM app_settings WHERE key = %s", (ACTIVE_ME_SETTING_KEY,))


def _active_me_id(conn: Any) -> str | None:
    """当前激活我的账号 ID：优先 app_settings 指针（须仍为 role=me），否则回退最早创建的 me 账号。"""
    pointer = _read_active_me_id(conn)
    if pointer:
        row = conn.execute("SELECT id::text FROM accounts WHERE id = %s AND role = 'me'", (pointer,)).fetchone()
        if row is not None:
            return str(row[0])
    row = conn.execute(
        "SELECT id::text FROM accounts WHERE role = 'me' ORDER BY created_at ASC, id ASC LIMIT 1"
    ).fetchone()
    return str(row[0]) if row is not None else None


def _get_me_account(conn: Any, account_id: Any = None) -> dict[str, Any] | None:
    """取我的账号：显式 account_id 时必须是 role=me；否则取激活账号（失效指针回退最早 me）。"""
    if account_id is not None:
        try:
            normalized = str(uuid.UUID(str(account_id)))
        except (ValueError, AttributeError, TypeError):
            return None
        row = conn.execute(
            _ME_ACCOUNT_SELECT + " WHERE a.id = %s AND a.role = 'me'", (normalized,)
        ).fetchone()
        if row is None:
            return None
        return _shape_me_account(row, is_active=(normalized == _active_me_id(conn)))
    target = _active_me_id(conn)
    if target is None:
        return None
    row = conn.execute(_ME_ACCOUNT_SELECT + " WHERE a.id = %s", (target,)).fetchone()
    if row is None:
        return None
    return _shape_me_account(row, is_active=True)


def _require_me_account(conn: Any, account_id: Any = None) -> dict[str, Any]:
    account = _get_me_account(conn, account_id)
    if account is None:
        if account_id is not None:
            raise NotFoundError(f"me account not found: {account_id}")
        raise MeError("尚未设置我的账号：请先将账号池中的某个账号角色设为「我的账号」(me)")
    return account


def _assert_work_access(conn: Any, work: dict[str, Any], account_id: Any = None) -> dict[str, Any]:
    """校验我的作品归属当前作用域账号（显式 account_id 或激活账号）；不匹配/不存在按 404 处理。"""
    if account_id is not None:
        account = _get_me_account(conn, account_id)
        if account is None:
            raise NotFoundError(f"me account not found: {account_id}")
    else:
        account = _get_me_account(conn)
        if account is None:
            raise NotFoundError("my_work not found")
    if str(work.get("account_id")) != str(account["id"]):
        raise NotFoundError("my_work not found")
    return account


# --------------------------------------------------------------------------- T8-F1 绑定与概览


def bind_me_account(conn: Any, account_id: str) -> dict[str, Any]:
    """把一个账号设为我的账号（role=me）并激活它；不降级其他已有 me 账号（多账号矩阵）。"""
    normalized = _parse_uuid(account_id, resource="account")
    exists = conn.execute("SELECT 1 FROM accounts WHERE id = %s", (normalized,)).fetchone()
    if exists is None:
        raise NotFoundError(f"account not found: {account_id}")
    with conn.transaction():
        conn.execute("UPDATE accounts SET role = 'me' WHERE id = %s", (normalized,))
        _write_active_me_id(conn, normalized)
    return get_overview(conn)  # type: ignore[return-value]


def unbind_me_account(conn: Any, account_id: Any = None) -> dict[str, Any]:
    """解绑我的账号：role 改回 benchmark，不删除该账号的 my_works/works 历史。

    缺省解绑当前激活账号；若解绑的是激活账号且存在其他 me 账号，自动回退到最早创建的其他 me 账号。
    """
    active_before = _active_me_id(conn)
    if account_id is not None:
        normalized = _parse_uuid(account_id, resource="account")
        row = conn.execute("SELECT id::text FROM accounts WHERE id = %s AND role = 'me'", (normalized,)).fetchone()
        if row is None:
            raise NotFoundError(f"me account not found: {account_id}")
        target_id = str(row[0])
    else:
        target_id = active_before
        if target_id is None:
            return {
                "unbound_account_id": None,
                "works_preserved": 0,
                "active_account_id": None,
                "message": "当前没有设置我的账号",
            }
    with conn.transaction():
        conn.execute("UPDATE accounts SET role = 'benchmark' WHERE id = %s", (target_id,))
        next_active = conn.execute(
            "SELECT id::text FROM accounts WHERE role = 'me' ORDER BY created_at ASC, id ASC LIMIT 1"
        ).fetchone()
        next_active_id = str(next_active[0]) if next_active is not None else None
        if target_id == active_before:
            if next_active_id is not None:
                _write_active_me_id(conn, next_active_id)
            else:
                _clear_active_me_id(conn)
    preserved = int(conn.execute("SELECT count(*) FROM my_works WHERE account_id = %s", (target_id,)).fetchone()[0])
    return {
        "unbound_account_id": target_id,
        "works_preserved": preserved,
        "active_account_id": _active_me_id(conn),
        "message": "已解绑我的账号；历史作品与对标数据均已保留",
    }


def list_me_accounts(conn: Any) -> dict[str, Any]:
    """全部 role=me 账号（按创建时间升序），标注当前激活账号与作品数。"""
    active_id = _active_me_id(conn)
    rows = conn.execute(
        """
        SELECT a.id::text, a.platform, a.platform_uid, a.nickname, a.avatar_url, a.role, a.status,
               a.followers, a.track_id::text, t.name, a.last_synced_at, a.created_at,
               (SELECT count(*)::int FROM my_works m WHERE m.account_id = a.id) AS works_total
        FROM accounts a LEFT JOIN tracks t ON t.id = a.track_id
        WHERE a.role = 'me'
        ORDER BY a.created_at ASC, a.id ASC
        """
    ).fetchall()
    items = [
        {
            "id": row[0],
            "platform": row[1],
            "platform_uid": row[2],
            "nickname": row[3],
            "avatar_url": row[4],
            "role": row[5],
            "status": row[6],
            "followers": int(row[7]) if row[7] is not None else None,
            "track_id": row[8],
            "track_name": row[9],
            "last_synced_at": _iso(row[10]),
            "created_at": _iso(row[11]),
            "works_total": int(row[12] or 0),
            "is_active": row[0] == active_id,
        }
        for row in rows
    ]
    return {"items": items, "total": len(items), "active_account_id": active_id}


def switch_me_account(conn: Any, account_id: str) -> dict[str, Any]:
    """切换激活我的账号：目标须存在且 role=me（否则 404），返回切换后的概览。"""
    try:
        normalized = str(uuid.UUID(str(account_id)))
    except (ValueError, AttributeError, TypeError):
        raise NotFoundError(f"me account not found: {account_id}") from None
    row = conn.execute("SELECT id::text FROM accounts WHERE id = %s AND role = 'me'", (normalized,)).fetchone()
    if row is None:
        raise NotFoundError(f"me account not found: {account_id}")
    with conn.transaction():
        _write_active_me_id(conn, normalized)
    return get_overview(conn)


def get_overview(conn: Any, account_id: Any = None) -> dict[str, Any]:
    if account_id is not None:
        account = _get_me_account(conn, account_id)
        if account is None:
            raise NotFoundError(f"me account not found: {account_id}")
    else:
        account = _get_me_account(conn)
    from app.me import reviews as review_service

    accounts_payload = list_me_accounts(conn)
    if account is None:
        return {
            "account": None,
            "active_account_id": None,
            "accounts": accounts_payload["items"],
            "hint": "尚未设置我的账号：请在账号池选择一个账号并设为「我的账号」(me)（或在本页直接选择账号绑定）。",
            "works": None,
            "reviews_summary": review_service.get_summary(conn, None),
            "generated_at": _now().isoformat(),
        }
    work_row = conn.execute(
        """
        SELECT count(*)::int, COALESCE(sum(play_count), 0)::bigint, COALESCE(sum(digg_count), 0)::bigint,
               COALESCE(sum(comment_count), 0)::bigint, COALESCE(sum(collect_count), 0)::bigint,
               COALESCE(sum(share_count), 0)::bigint, COALESCE(sum(follower_gain), 0)::bigint,
               avg(completion_rate)::float8, avg(avg_watch_sec)::float8, avg(bounce_2s_rate)::float8,
               max(publish_time), min(publish_time)
        FROM my_works WHERE account_id = %s
        """,
        (account["id"],),
    ).fetchone()
    source_rows = conn.execute(
        "SELECT source, count(*)::int FROM my_works WHERE account_id = %s GROUP BY source", (account["id"],)
    ).fetchall()
    baseline_rows = conn.execute(
        "SELECT baseline_state, count(*)::int FROM my_works WHERE account_id = %s GROUP BY baseline_state", (account["id"],)
    ).fetchall()
    sources = {str(row[0]): int(row[1]) for row in source_rows}
    baselines = {key: 0 for key in ("above", "on_track", "below", "unknown")}
    for row in baseline_rows:
        baselines[str(row[0])] = int(row[1])
    works = {
        "total": int(work_row[0] or 0),
        "total_play": int(work_row[1] or 0),
        "total_digg": int(work_row[2] or 0),
        "total_comment": int(work_row[3] or 0),
        "total_collect": int(work_row[4] or 0),
        "total_share": int(work_row[5] or 0),
        "total_follower_gain": int(work_row[6] or 0),
        "avg_completion_rate": round(float(work_row[7]), 4) if work_row[7] is not None else None,
        "avg_watch_sec": round(float(work_row[8]), 2) if work_row[8] is not None else None,
        "avg_bounce_2s_rate": round(float(work_row[9]), 4) if work_row[9] is not None else None,
        "latest_publish_time": _iso(work_row[10]),
        "earliest_publish_time": _iso(work_row[11]),
        "sources": {"import": int(sources.get("import", 0)), "manual": int(sources.get("manual", 0)), "collector": int(sources.get("collector", 0)), "official_cli": int(sources.get("official_cli", 0))},
        "baselines": baselines,
    }
    hint = "还没有我的作品数据：可下载模板导入或手动录入。" if works["total"] == 0 else None
    return {
        "account": account,
        "active_account_id": accounts_payload["active_account_id"],
        "accounts": accounts_payload["items"],
        "hint": hint,
        "works": works,
        "reviews_summary": review_service.get_summary(conn, account["id"]),
        "attribution_presets": list(ATTRIBUTION_PRESETS),
        "generated_at": _now().isoformat(),
    }


# --------------------------------------------------------------------------- T8-F2 我的作品字段校验


class _RowError(ValueError):
    def __init__(self, field: str, message: str) -> None:
        self.field = field
        self.message = message
        super().__init__(f"{field}：{message}")


def _clean_text(value: str | None, *, field: str, max_len: int, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise _RowError(field, "不能为空")
        return None
    cleaned = value.strip()
    if not cleaned:
        if required:
            raise _RowError(field, "不能为空")
        return None
    if len(cleaned) > max_len:
        raise _RowError(field, f"不能超过 {max_len} 个字符")
    return cleaned


def _parse_non_negative_int(value: str | None, *, field: str, maximum: int = 10**12) -> int | None:
    if value is None:
        return None
    text = value.strip().replace(",", "")
    if not re.fullmatch(r"[+-]?\d+", text):
        raise _RowError(field, f"必须是整数（收到「{value[:30]}」）")
    number = int(text)
    if number < 0:
        raise _RowError(field, "不能为负数")
    if number > maximum:
        raise _RowError(field, f"不能大于 {maximum}")
    return number


def _parse_signed_int(value: str | None, *, field: str) -> int | None:
    if value is None:
        return None
    text = value.strip().replace(",", "")
    if not re.fullmatch(r"[+-]?\d+", text):
        raise _RowError(field, f"必须是整数（收到「{value[:30]}」）")
    number = int(text)
    if abs(number) > 10**9:
        raise _RowError(field, "超出合理范围")
    return number


def _parse_ratio(value: str | None, *, field: str) -> float | None:
    """比率：接受 0–1 小数或带 % 的百分比（35% → 0.35）；超出 0..1 报错。"""
    if value is None:
        return None
    text = unicodedata.normalize("NFKC", value).strip().replace("％", "%")
    if not text:
        return None
    is_percent = text.endswith("%")
    raw = text[:-1].strip() if is_percent else text
    try:
        number = float(raw)
    except ValueError:
        raise _RowError(field, f"必须是 0–1 小数或百分比（如 35%），收到「{value[:30]}」") from None
    if not math.isfinite(number):
        raise _RowError(field, "必须是有限数值")
    if is_percent:
        number = number / 100.0
    if number < 0 or number > 1:
        raise _RowError(field, f"必须在 0–1（或 0%–100%）之间，收到「{value[:30]}」")
    return round(number, 4)


def _parse_decimal(value: str | None, *, field: str, maximum: float = 86400.0) -> float | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        number = float(text)
    except ValueError:
        raise _RowError(field, f"必须是数字（收到「{value[:30]}」）") from None
    if not math.isfinite(number) or number < 0 or number > maximum:
        raise _RowError(field, f"必须在 0–{maximum} 之间")
    return round(number, 2)


def _parse_datetime(value: str | None, *, field: str, required: bool = False) -> datetime | None:
    if value is None or not value.strip():
        if required:
            raise _RowError(field, "不能为空")
        return None
    text = value.strip().replace("/", "-")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise _RowError(field, "时间格式无法识别（支持 YYYY-MM-DD / YYYY-MM-DD HH:MM[:SS] / ISO8601）") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(timezone.utc)


def extract_platform_work_id(share_url: str | None) -> str | None:
    """从作品链接提取 platform_work_id（video/note/modal_id/aweme_id）。"""
    if not share_url:
        return None
    text = share_url.strip()
    if re.fullmatch(r"\d{6,}", text):
        return text
    for pattern in (r"/video/(\d+)", r"/note/(\d+)", r"modal_id=(\d+)", r"aweme_id=(\d+)", r"item_ids?=(\d+)"):
        matched = re.search(pattern, text)
        if matched:
            return matched.group(1)
    return None


def _normalize_attribution_tags(tags: Any) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str) or not isinstance(tags, (list, tuple)):
        raise MeError("attribution_tags 必须是字符串数组")
    result: list[str] = []
    for raw in tags:
        if not isinstance(raw, str):
            raise MeError("attribution_tags 必须是字符串数组")
        tag = raw.strip()
        if not tag:
            continue
        if len(tag) > 20:
            raise MeError("单个归因标签不能超过 20 个字符")
        if tag not in result:
            result.append(tag)
    if len(result) > 20:
        raise MeError("归因标签最多 20 个")
    return result


def _validate_my_work_payload(raw: dict[str, str | None], *, row_label: str = "数据") -> dict[str, Any]:
    share_url = _clean_text(raw.get("share_url"), field="作品链接", max_len=1000)
    platform_id = _clean_text(raw.get("platform_work_id"), field="作品ID", max_len=64)
    if platform_id is None and share_url:
        platform_id = extract_platform_work_id(share_url)
    if platform_id is None:
        raise _RowError("platform_work_id", "需要提供「作品链接」或「作品ID」之一（链接无法解析出作品 ID）")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{6,64}", platform_id):
        raise _RowError("platform_work_id", f"作品 ID 格式不合法（收到「{platform_id[:30]}」）")
    title = _clean_text(raw.get("title"), field="标题", max_len=500, required=True)
    publish_time = _parse_datetime(raw.get("publish_time"), field="发布时间", required=False)
    duration = _parse_non_negative_int(raw.get("duration_sec"), field="时长", maximum=86400)
    play = _parse_non_negative_int(raw.get("play_count"), field="播放量")
    digg = _parse_non_negative_int(raw.get("digg_count"), field="点赞")
    comment = _parse_non_negative_int(raw.get("comment_count"), field="评论", maximum=2_000_000_000)
    collect = _parse_non_negative_int(raw.get("collect_count"), field="收藏")
    share = _parse_non_negative_int(raw.get("share_count"), field="分享")
    follower_gain = _parse_signed_int(raw.get("follower_gain"), field="涨粉")
    completion = _parse_ratio(raw.get("completion_rate"), field="完播率")
    avg_watch = _parse_decimal(raw.get("avg_watch_sec"), field="平均播放时长", maximum=86400)
    bounce = _parse_ratio(raw.get("bounce_2s_rate"), field="2秒跳出率")
    return {
        "platform_work_id": platform_id,
        "title": title,
        "publish_time": publish_time,
        "duration_sec": duration,
        "play_count": play,
        "digg_count": digg,
        "comment_count": comment,
        "collect_count": collect,
        "share_count": share,
        "follower_gain": follower_gain,
        "completion_rate": completion,
        "avg_watch_sec": avg_watch,
        "bounce_2s_rate": bounce,
    }


# --------------------------------------------------------------------------- T8-F2 导入 / 模板


def template_csv() -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow([label for _field, label, _example, _aliases in MY_WORK_TEMPLATE_COLUMNS])
    writer.writerow([example for _field, _label, example, _aliases in MY_WORK_TEMPLATE_COLUMNS])
    return buffer.getvalue()


def _canonical_header(header_row: list[str]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    alias_map: dict[str, str] = {}
    for field, label, _example, aliases in MY_WORK_TEMPLATE_COLUMNS:
        alias_map[import_service._normalize_header(field)] = field
        alias_map[import_service._normalize_header(label)] = field
        for alias in aliases:
            alias_map[import_service._normalize_header(alias)] = field
    canonical: dict[str, int] = {}
    errors: list[dict[str, Any]] = []
    for index, raw_header in enumerate(header_row):
        normalized = import_service._normalize_header(raw_header)
        if not normalized:
            continue
        target = alias_map.get(normalized)
        if target is None:
            continue
        if target in canonical:
            errors.append({"row": 1, "field": target, "message": f"表头存在重复列（「{raw_header}」映射到 {target}）", "value": raw_header[:100]})
            continue
        canonical[target] = index
    if "title" not in canonical:
        errors.append({"row": 1, "field": "title", "message": "缺少必填列：标题", "value": None})
    if "platform_work_id" not in canonical and "share_url" not in canonical:
        errors.append({"row": 1, "field": "platform_work_id", "message": "缺少必填列：作品ID 或 作品链接（至少提供一列）", "value": None})
    return canonical, errors


def import_my_works(
    conn: Any, *, filename: str, data: bytes, now: datetime | None = None, account_id: Any = None
) -> dict[str, Any]:
    """导入我的作品（CSV/XLSX）：整批校验（行级错误整批拒绝）→ 按 (account, platform_work_id) 幂等 upsert。"""
    account = _require_me_account(conn, account_id)
    current = now or _now()
    if not data:
        raise import_service.ImportFileError("上传文件为空")
    if len(data) > MAX_FILE_BYTES:
        raise import_service.ImportFileError(f"文件超过大小上限（{MAX_FILE_BYTES // (1024 * 1024)} MB）")
    table = import_service.parse_table(filename, data)
    if not table or not any(table[0]):
        raise import_service.ImportFileError("文件缺少表头行")
    canonical, header_errors = _canonical_header(table[0])
    data_rows = [(line_no, row) for line_no, row in enumerate(table[1:], start=2) if any(str(cell).strip() for cell in row)]
    total_rows = len(data_rows)
    if total_rows == 0:
        raise import_service.ImportFileError("文件没有数据行")
    if total_rows > MAX_ROWS:
        raise import_service.ImportFileError(f"数据行超过上限（{total_rows} 行 > {MAX_ROWS} 行），请分批导入")
    if header_errors:
        raise import_service.ImportValidationError("my_works", total_rows, header_errors, total_errors=len(header_errors))

    errors: list[dict[str, Any]] = []
    parsed: list[tuple[int, dict[str, Any]]] = []
    seen_ids: dict[str, int] = {}
    for line_no, row in data_rows:
        raw: dict[str, str | None] = {}
        for field, _label, _example, _aliases in MY_WORK_TEMPLATE_COLUMNS:
            index = canonical.get(field)
            value = str(row[index]).strip() if index is not None and index < len(row) else ""
            raw[field] = value or None
        try:
            item = _validate_my_work_payload(raw)
        except _RowError as exc:
            label_to_field = {label: field for field, label, _example, _aliases in MY_WORK_TEMPLATE_COLUMNS}
            raw_key = label_to_field.get(exc.field, exc.field)
            errors.append(
                {"row": line_no, "field": exc.field, "message": exc.message, "value": (raw.get(raw_key) or "")[:100] or None}
            )
            continue
        pid = item["platform_work_id"]
        if pid in seen_ids:
            errors.append({"row": line_no, "field": "platform_work_id", "message": f"文件内重复：与第 {seen_ids[pid]} 行的作品ID相同", "value": pid[:100]})
            continue
        seen_ids[pid] = line_no
        parsed.append((line_no, item))
    if errors:
        errors.sort(key=lambda item: (item["row"], str(item.get("field") or "")))
        raise import_service.ImportValidationError("my_works", total_rows, errors, total_errors=len(errors))

    created = updated = 0
    with conn.transaction():
        for _line_no, item in parsed:
            row = conn.execute(
                """
                INSERT INTO my_works
                    (account_id, platform_work_id, title, publish_time, duration_sec, play_count, digg_count,
                     comment_count, collect_count, share_count, follower_gain, completion_rate, avg_watch_sec,
                     bounce_2s_rate, source, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'import', %s, %s)
                ON CONFLICT (account_id, platform_work_id) WHERE platform_work_id IS NOT NULL DO UPDATE SET
                    title = EXCLUDED.title,
                    publish_time = COALESCE(EXCLUDED.publish_time, my_works.publish_time),
                    duration_sec = COALESCE(EXCLUDED.duration_sec, my_works.duration_sec),
                    play_count = COALESCE(EXCLUDED.play_count, my_works.play_count),
                    digg_count = COALESCE(EXCLUDED.digg_count, my_works.digg_count),
                    comment_count = COALESCE(EXCLUDED.comment_count, my_works.comment_count),
                    collect_count = COALESCE(EXCLUDED.collect_count, my_works.collect_count),
                    share_count = COALESCE(EXCLUDED.share_count, my_works.share_count),
                    follower_gain = COALESCE(EXCLUDED.follower_gain, my_works.follower_gain),
                    completion_rate = COALESCE(EXCLUDED.completion_rate, my_works.completion_rate),
                    avg_watch_sec = COALESCE(EXCLUDED.avg_watch_sec, my_works.avg_watch_sec),
                    bounce_2s_rate = COALESCE(EXCLUDED.bounce_2s_rate, my_works.bounce_2s_rate),
                    source = 'import',
                    updated_at = EXCLUDED.updated_at
                RETURNING (xmax = 0) AS inserted
                """,
                (
                    account["id"], item["platform_work_id"], item["title"], item["publish_time"], item["duration_sec"],
                    item["play_count"], item["digg_count"], item["comment_count"], item["collect_count"],
                    item["share_count"], item["follower_gain"], item["completion_rate"], item["avg_watch_sec"],
                    item["bounce_2s_rate"], current, current,
                ),
            ).fetchone()
            if row[0]:
                created += 1
            else:
                updated += 1
        ensure_account_works_links(conn, account["id"])
        recompute_account_baselines(conn, account["id"], now=current)
    touched_ids = [item["platform_work_id"] for _line_no, item in parsed]
    if touched_ids:
        from app.me import reviews as review_service

        touched_rows = conn.execute(
            "SELECT id::text FROM my_works WHERE account_id = %s AND platform_work_id = ANY(%s)",
            (account["id"], touched_ids),
        ).fetchall()
        for (work_row_id,) in touched_rows:
            review_service.sync_work_slots(conn, str(work_row_id), now=current)
    return {
        "kind": "my_works",
        "total_rows": total_rows,
        "created": created,
        "updated": updated,
        "imported": created + updated,
        "failed": 0,
        "source": "import",
        "imported_at": current.isoformat(),
    }


# --------------------------------------------------------------------------- T8-F2 手动 CRUD


_MY_WORK_COLUMNS = (
    "id::text, account_id::text, work_id::text, platform_work_id, title, publish_time, duration_sec, play_count, "
    "digg_count, comment_count, collect_count, share_count, follower_gain, completion_rate, avg_watch_sec, "
    "bounce_2s_rate, source, attribution_tags, baseline_state, baseline_ratio, created_at, updated_at"
)
_MY_WORK_KEYS = (
    "id", "account_id", "work_id", "platform_work_id", "title", "publish_time", "duration_sec", "play_count",
    "digg_count", "comment_count", "collect_count", "share_count", "follower_gain", "completion_rate",
    "avg_watch_sec", "bounce_2s_rate", "source", "attribution_tags", "baseline_state", "baseline_ratio",
    "created_at", "updated_at",
)


def _shape_my_work(row: tuple[Any, ...]) -> dict[str, Any]:
    item = dict(zip(_MY_WORK_KEYS, row))
    item["attribution_tags"] = list(item.get("attribution_tags") or [])
    for key in ("publish_time", "created_at", "updated_at"):
        item[key] = _iso(item.get(key))
    for key in ("digg_count", "comment_count", "collect_count", "share_count"):
        item[key] = int(item[key]) if item.get(key) is not None else None
    for key in ("play_count", "duration_sec", "follower_gain"):
        item[key] = int(item[key]) if item.get(key) is not None else None
    item["completion_rate"] = float(item["completion_rate"]) if item.get("completion_rate") is not None else None
    item["avg_watch_sec"] = float(item["avg_watch_sec"]) if item.get("avg_watch_sec") is not None else None
    item["bounce_2s_rate"] = float(item["bounce_2s_rate"]) if item.get("bounce_2s_rate") is not None else None
    item["baseline_ratio"] = float(item["baseline_ratio"]) if item.get("baseline_ratio") is not None else None
    item["engagement"] = _engagement_from_counts(item)
    item["baseline_state_label"] = BASELINE_STATE_LABELS.get(item.get("baseline_state") or "unknown", "样本不足")
    return item


BASELINE_STATE_LABELS: dict[str, str] = {"above": "超预期", "on_track": "符合预期", "below": "低于预期", "unknown": "样本不足"}


def _engagement_from_counts(counts: dict[str, Any]) -> int | None:
    values = [counts.get(key) for key in ("digg_count", "comment_count", "collect_count", "share_count")]
    present = [int(value) for value in values if value is not None]
    if not present:
        return None
    return sum(present)


def _fetch_my_work(conn: Any, work_id: str) -> dict[str, Any] | None:
    normalized = _parse_uuid(work_id)
    row = conn.execute(f"SELECT {_MY_WORK_COLUMNS} FROM my_works WHERE id = %s", (normalized,)).fetchone()
    return _shape_my_work(row) if row else None


def create_my_work(
    conn: Any, payload: dict[str, Any], *, now: datetime | None = None, account_id: Any = None
) -> dict[str, Any]:
    account = _require_me_account(conn, account_id)
    current = now or _now()
    raw = {
        "share_url": payload.get("share_url"),
        "platform_work_id": payload.get("platform_work_id"),
        "title": payload.get("title"),
        "publish_time": None if payload.get("publish_time") is None else str(payload.get("publish_time")),
        "duration_sec": None if payload.get("duration_sec") is None else str(payload.get("duration_sec")),
        "play_count": None if payload.get("play_count") is None else str(payload.get("play_count")),
        "digg_count": None if payload.get("digg_count") is None else str(payload.get("digg_count")),
        "comment_count": None if payload.get("comment_count") is None else str(payload.get("comment_count")),
        "collect_count": None if payload.get("collect_count") is None else str(payload.get("collect_count")),
        "share_count": None if payload.get("share_count") is None else str(payload.get("share_count")),
        "follower_gain": None if payload.get("follower_gain") is None else str(payload.get("follower_gain")),
        "completion_rate": None if payload.get("completion_rate") is None else str(payload.get("completion_rate")),
        "avg_watch_sec": None if payload.get("avg_watch_sec") is None else str(payload.get("avg_watch_sec")),
        "bounce_2s_rate": None if payload.get("bounce_2s_rate") is None else str(payload.get("bounce_2s_rate")),
    }
    try:
        item = _validate_my_work_payload(raw)
    except _RowError as exc:
        raise MeError(f"{exc.field}：{exc.message}") from None
    tags = _normalize_attribution_tags(payload.get("attribution_tags"))
    with conn.transaction():
        row = conn.execute(
            """
            INSERT INTO my_works
                (account_id, platform_work_id, title, publish_time, duration_sec, play_count, digg_count, comment_count,
                 collect_count, share_count, follower_gain, completion_rate, avg_watch_sec, bounce_2s_rate,
                 source, attribution_tags, created_at, updated_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'manual', %s, %s, %s)
            ON CONFLICT (account_id, platform_work_id) WHERE platform_work_id IS NOT NULL DO UPDATE SET
                title = EXCLUDED.title,
                publish_time = COALESCE(EXCLUDED.publish_time, my_works.publish_time),
                duration_sec = COALESCE(EXCLUDED.duration_sec, my_works.duration_sec),
                play_count = COALESCE(EXCLUDED.play_count, my_works.play_count),
                digg_count = COALESCE(EXCLUDED.digg_count, my_works.digg_count),
                comment_count = COALESCE(EXCLUDED.comment_count, my_works.comment_count),
                collect_count = COALESCE(EXCLUDED.collect_count, my_works.collect_count),
                share_count = COALESCE(EXCLUDED.share_count, my_works.share_count),
                follower_gain = COALESCE(EXCLUDED.follower_gain, my_works.follower_gain),
                completion_rate = COALESCE(EXCLUDED.completion_rate, my_works.completion_rate),
                avg_watch_sec = COALESCE(EXCLUDED.avg_watch_sec, my_works.avg_watch_sec),
                bounce_2s_rate = COALESCE(EXCLUDED.bounce_2s_rate, my_works.bounce_2s_rate),
                attribution_tags = CASE WHEN cardinality(EXCLUDED.attribution_tags) > 0 THEN EXCLUDED.attribution_tags ELSE my_works.attribution_tags END,
                updated_at = EXCLUDED.updated_at
            RETURNING id::text
            """,
            (
                account["id"], item["platform_work_id"], item["title"], item["publish_time"], item["duration_sec"],
                item["play_count"], item["digg_count"], item["comment_count"], item["collect_count"],
                item["share_count"], item["follower_gain"], item["completion_rate"], item["avg_watch_sec"],
                item["bounce_2s_rate"], tags, current, current,
            ),
        ).fetchone()
        work_row_id = str(row[0])
        ensure_works_link(conn, work_row_id)
        recompute_account_baselines(conn, account["id"], now=current)
    from app.me import reviews as review_service

    review_service.sync_work_slots(conn, work_row_id, now=current)
    detail = get_my_work_detail(conn, work_row_id, account_id=account["id"])
    assert detail is not None
    return detail


_EDITABLE_NUMERIC_TEXT_FIELDS = (
    "duration_sec", "play_count", "digg_count", "comment_count", "collect_count", "share_count",
    "follower_gain", "completion_rate", "avg_watch_sec", "bounce_2s_rate",
)


def update_my_work(
    conn: Any, work_id: str, patch: dict[str, Any], *, now: datetime | None = None, account_id: Any = None
) -> dict[str, Any]:
    current = now or _now()
    normalized = _parse_uuid(work_id)
    exists = conn.execute("SELECT id::text, account_id::text FROM my_works WHERE id = %s", (normalized,)).fetchone()
    if exists is None:
        raise NotFoundError(f"my_work not found: {work_id}")
    scope_account = _assert_work_access(conn, {"account_id": str(exists[1])}, account_id)
    assignments: list[str] = []
    params: list[Any] = []
    if "title" in patch:
        try:
            title = _clean_text(patch.get("title"), field="标题", max_len=500, required=True)
        except _RowError as exc:
            raise MeError(f"{exc.field}：{exc.message}") from None
        assignments.append("title = %s")
        params.append(title)
    if "publish_time" in patch:
        try:
            publish_time = _parse_datetime(patch.get("publish_time"), field="发布时间")
        except _RowError as exc:
            raise MeError(f"{exc.field}：{exc.message}") from None
        assignments.append("publish_time = %s")
        params.append(publish_time)
    parsers = {
        "duration_sec": ("时长", lambda value: _parse_non_negative_int(None if value is None else str(value), field="时长", maximum=86400)),
        "play_count": ("播放量", lambda value: _parse_non_negative_int(None if value is None else str(value), field="播放量")),
        "digg_count": ("点赞", lambda value: _parse_non_negative_int(None if value is None else str(value), field="点赞")),
        "comment_count": ("评论", lambda value: _parse_non_negative_int(None if value is None else str(value), field="评论", maximum=2_000_000_000)),
        "collect_count": ("收藏", lambda value: _parse_non_negative_int(None if value is None else str(value), field="收藏")),
        "share_count": ("分享", lambda value: _parse_non_negative_int(None if value is None else str(value), field="分享")),
        "follower_gain": ("涨粉", lambda value: _parse_signed_int(None if value is None else str(value), field="涨粉")),
        "completion_rate": ("完播率", lambda value: _parse_ratio(None if value is None else str(value), field="完播率")),
        "avg_watch_sec": ("平均播放时长", lambda value: _parse_decimal(None if value is None else str(value), field="平均播放时长", maximum=86400)),
        "bounce_2s_rate": ("2秒跳出率", lambda value: _parse_ratio(None if value is None else str(value), field="2秒跳出率")),
    }
    for field in _EDITABLE_NUMERIC_TEXT_FIELDS:
        if field not in patch:
            continue
        label, parser = parsers[field]
        try:
            value = parser(patch.get(field))
        except _RowError as exc:
            raise MeError(f"{exc.field}：{exc.message}") from None
        assignments.append(f"{field} = %s")
        params.append(value)
    if "attribution_tags" in patch:
        tags = _normalize_attribution_tags(patch.get("attribution_tags"))
        assignments.append("attribution_tags = %s")
        params.append(tags)
    if not assignments:
        raise MeError("没有可更新的字段")
    account_id = str(exists[1])
    with conn.transaction():
        assignments.append("updated_at = %s")
        params.extend([current, normalized])
        conn.execute(f"UPDATE my_works SET {', '.join(assignments)} WHERE id = %s", params)
        recompute_account_baselines(conn, account_id, now=current)
    from app.me import reviews as review_service

    review_service.sync_work_slots(conn, normalized, now=current)
    detail = get_my_work_detail(conn, normalized, account_id=scope_account["id"])
    assert detail is not None
    return detail


def delete_my_work(conn: Any, work_id: str, *, account_id: Any = None) -> dict[str, Any]:
    normalized = _parse_uuid(work_id)
    row = conn.execute("SELECT account_id::text FROM my_works WHERE id = %s", (normalized,)).fetchone()
    if row is None:
        raise NotFoundError(f"my_work not found: {work_id}")
    _assert_work_access(conn, {"account_id": str(row[0])}, account_id)
    with conn.transaction():
        conn.execute("DELETE FROM my_works WHERE id = %s", (normalized,))
        recompute_account_baselines(conn, str(row[0]))
    return {"deleted": True, "id": normalized}


def list_my_works(
    conn: Any,
    *,
    attribution_tag: str | None = None,
    baseline_state: str | None = None,
    source: str | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
    account_id: Any = None,
) -> dict[str, Any]:
    if page < 1 or page_size < 1 or page_size > 100:
        raise MeError("page 需 ≥1，page_size 需在 1–100 之间")
    if baseline_state and baseline_state not in ("above", "on_track", "below", "unknown"):
        raise MeError(f"不支持的 baseline_state：{baseline_state!r}")
    if source and source not in ("manual", "import", "collector", "official_cli"):
        raise MeError(f"不支持的 source：{source!r}")
    conditions: list[str] = []
    params: list[Any] = []
    account = _get_me_account(conn, account_id)
    if account is None:
        if account_id is not None:
            raise NotFoundError(f"me account not found: {account_id}")
        return {"items": [], "total": 0, "page": page, "page_size": page_size, "pages": 0, "hint": "尚未设置我的账号"}
    conditions.append("account_id = %s")
    params.append(account["id"])
    if attribution_tag:
        conditions.append("%s = ANY(attribution_tags)")
        params.append(attribution_tag.strip())
    if baseline_state:
        conditions.append("baseline_state = %s")
        params.append(baseline_state)
    if source:
        conditions.append("source = %s")
        params.append(source)
    if q and q.strip():
        conditions.append("(title ILIKE %s OR COALESCE(platform_work_id, '') ILIKE %s)")
        like = f"%{q.strip()}%"
        params.extend([like, like])
    where_sql = "WHERE " + " AND ".join(conditions)
    total = int(conn.execute(f"SELECT count(*) FROM my_works {where_sql}", params).fetchone()[0])
    rows = conn.execute(
        f"SELECT {_MY_WORK_COLUMNS} FROM my_works {where_sql} "
        "ORDER BY publish_time DESC NULLS LAST, created_at DESC, id DESC LIMIT %s OFFSET %s",
        [*params, page_size, (page - 1) * page_size],
    ).fetchall()
    used_tags_rows = conn.execute("SELECT DISTINCT unnest(attribution_tags) FROM my_works WHERE account_id = %s ORDER BY 1", (account["id"],)).fetchall()
    return {
        "items": [_shape_my_work(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size if total else 0,
        "attribution_tags_used": [str(row[0]) for row in used_tags_rows if row[0]],
    }


# --------------------------------------------------------------------------- 评论回流：works 行关联


def ensure_works_link(conn: Any, my_work_id: str) -> str | None:
    """确保我的作品关联一条 works 行（评论采集/聚类复用 T6 的 works 维度接口）；返回 works.id。"""
    row = conn.execute(
        "SELECT id::text, account_id::text, work_id::text, platform_work_id, title, publish_time, duration_sec, "
        "digg_count, comment_count, collect_count, share_count "
        "FROM my_works WHERE id = %s",
        (my_work_id,),
    ).fetchone()
    if row is None or not row[3]:
        return row[2] if row is not None else None
    if row[2]:
        return str(row[2])
    account_id, pid = str(row[1]), str(row[3])
    with conn.transaction():
        work = conn.execute(
            "SELECT id::text FROM works WHERE platform = 'douyin' AND platform_work_id = %s", (pid,)
        ).fetchone()
        if work is None:
            work = conn.execute(
                """
                INSERT INTO works (platform, platform_work_id, account_id, work_type, title, publish_time, duration_sec,
                                   digg, comment_count, collect_count, share_count, source)
                VALUES ('douyin', %s, %s, 'video', %s, %s, %s, %s, %s, %s, %s, 'manual')
                ON CONFLICT (platform, platform_work_id) DO UPDATE SET
                    title = COALESCE(EXCLUDED.title, works.title)
                RETURNING id::text
                """,
                (
                    pid, account_id, row[4], row[5], row[6],
                    int(row[7] or 0), int(row[8] or 0), int(row[9] or 0), int(row[10] or 0),
                ),
            ).fetchone()
        work_id = str(work[0])
        conn.execute("UPDATE my_works SET work_id = %s WHERE id = %s", (work_id, my_work_id))
    return work_id


def ensure_account_works_links(conn: Any, account_id: str) -> int:
    rows = conn.execute(
        "SELECT id::text FROM my_works WHERE account_id = %s AND work_id IS NULL AND platform_work_id IS NOT NULL",
        (account_id,),
    ).fetchall()
    linked = 0
    for (my_work_id,) in rows:
        if ensure_works_link(conn, str(my_work_id)):
            linked += 1
    return linked


# --------------------------------------------------------------------------- T8-F4 快照与基线判定


def _latest_snapshot_engagement(conn: Any, my_work_id: str, *, stage: str | None = None) -> tuple[int | None, Any]:
    sql = (
        "SELECT digg_count, comment_count, collect_count, share_count, captured_at FROM my_work_snapshots "
        "WHERE my_work_id = %s"
    )
    params: list[Any] = [my_work_id]
    if stage is not None:
        sql += " AND stage = %s"
        params.append(stage)
    sql += " ORDER BY captured_at DESC, id DESC LIMIT 1"
    row = conn.execute(sql, params).fetchone()
    if row is None:
        return None, None
    engagement = _engagement_from_counts(
        {"digg_count": row[0], "comment_count": row[1], "collect_count": row[2], "share_count": row[3]}
    )
    return engagement, row[4]


def evaluate_baseline(conn: Any, work: dict[str, Any], *, now: datetime | None = None) -> dict[str, Any]:
    """计算单个我的作品的超预期判定（不写库）：近 20 条其他作品互动量中位数 vs 24h（或当前）互动量。"""
    account_id = work["account_id"]
    others = conn.execute(
        """
        SELECT id::text, digg_count, comment_count, collect_count, share_count
        FROM my_works WHERE account_id = %s AND id <> %s
        ORDER BY publish_time DESC NULLS LAST, created_at DESC, id DESC
        LIMIT %s
        """,
        (account_id, work["id"], BASELINE_SAMPLE_SIZE),
    ).fetchall()
    sample: list[int] = []
    for other_id, digg, comment, collect, share in others:
        snap_engagement, _captured = _latest_snapshot_engagement(conn, str(other_id))
        value = snap_engagement if snap_engagement is not None else _engagement_from_counts(
            {"digg_count": digg, "comment_count": comment, "collect_count": collect, "share_count": share}
        )
        if value is not None:
            sample.append(int(value))
    sample_size = len(sample)
    base = {
        "state": "unknown",
        "ratio": None,
        "median_engagement": None,
        "sample_size": sample_size,
        "required_sample": BASELINE_SAMPLE_SIZE,
        "numerator": None,
        "numerator_source": None,
        "hint": None,
    }
    if sample_size < BASELINE_SAMPLE_SIZE:
        base["hint"] = f"{BASELINE_HINT_INSUFFICIENT}（近 20 条参考作品仅 {sample_size} 条，暂不判定）"
        return base
    median = statistics.median(sample)
    base["median_engagement"] = float(median)
    if median <= 0:
        base["hint"] = "个人基线中位数为 0，无法计算超预期比值"
        return base
    snapshot_engagement, captured_at = _latest_snapshot_engagement(conn, work["id"], stage="24h")
    if snapshot_engagement is not None:
        numerator, source = snapshot_engagement, f"24h 快照（{_iso(captured_at)}）"
    else:
        numerator, source = _engagement_from_counts(work), "当前互动量（无 24h 快照时回退）"
    if numerator is None:
        base["hint"] = "缺少互动数据，无法计算超预期比值"
        return base
    ratio = round(float(numerator) / float(median), 3)
    if ratio >= BASELINE_ABOVE:
        state = "above"
    elif ratio < BASELINE_BELOW:
        state = "below"
    else:
        state = "on_track"
    base.update({"state": state, "ratio": ratio, "numerator": int(numerator), "numerator_source": source})
    return base


def _persist_baseline(conn: Any, work_id: str, account_id: str, evaluation: dict[str, Any]) -> None:
    conn.execute(
        "UPDATE my_works SET baseline_state = %s, baseline_ratio = %s WHERE id = %s",
        (evaluation["state"], evaluation["ratio"], work_id),
    )


def recompute_work_baseline(
    conn: Any, work_id: str, *, account_id: Any = None, check_scope: bool = True
) -> dict[str, Any]:
    normalized = _parse_uuid(work_id)
    work = _fetch_my_work(conn, normalized)
    if work is None:
        raise NotFoundError(f"my_work not found: {work_id}")
    if check_scope:
        _assert_work_access(conn, work, account_id)
    evaluation = evaluate_baseline(conn, work)
    _persist_baseline(conn, normalized, work["account_id"], evaluation)
    return evaluation


def recompute_account_baselines(conn: Any, account_id: str, *, now: datetime | None = None) -> int:
    rows = conn.execute("SELECT id::text FROM my_works WHERE account_id = %s", (account_id,)).fetchall()
    for (work_id,) in rows:
        recompute_work_baseline(conn, str(work_id), check_scope=False)
    return len(rows)


def add_snapshot(
    conn: Any, work_id: str, payload: dict[str, Any], *, now: datetime | None = None, account_id: Any = None
) -> dict[str, Any]:
    current = now or _now()
    normalized = _parse_uuid(work_id)
    work = _fetch_my_work(conn, normalized)
    if work is None:
        raise NotFoundError(f"my_work not found: {work_id}")
    _assert_work_access(conn, work, account_id)
    stage = str(payload.get("stage") or "manual")
    if stage not in SNAPSHOT_STAGES:
        raise MeError(f"不支持的 stage：{stage!r}（允许：{', '.join(SNAPSHOT_STAGES)}）")
    try:
        captured_at = _parse_datetime(
            None if payload.get("captured_at") is None else str(payload.get("captured_at")), field="captured_at"
        ) or current
        metrics = {
            "play_count": _parse_non_negative_int(None if payload.get("play_count") is None else str(payload.get("play_count")), field="播放量"),
            "digg_count": _parse_non_negative_int(None if payload.get("digg_count") is None else str(payload.get("digg_count")), field="点赞"),
            "comment_count": _parse_non_negative_int(None if payload.get("comment_count") is None else str(payload.get("comment_count")), field="评论", maximum=2_000_000_000),
            "collect_count": _parse_non_negative_int(None if payload.get("collect_count") is None else str(payload.get("collect_count")), field="收藏"),
            "share_count": _parse_non_negative_int(None if payload.get("share_count") is None else str(payload.get("share_count")), field="分享"),
            "follower_gain": _parse_signed_int(None if payload.get("follower_gain") is None else str(payload.get("follower_gain")), field="涨粉"),
            "completion_rate": _parse_ratio(None if payload.get("completion_rate") is None else str(payload.get("completion_rate")), field="完播率"),
        }
    except _RowError as exc:
        raise MeError(f"{exc.field}：{exc.message}") from None
    if all(value is None for value in metrics.values()):
        raise MeError("快照至少需要一个指标（播放量/点赞/评论/收藏/分享/涨粉/完播率）")
    with conn.transaction():
        if stage in STAGES:
            existing = conn.execute(
                "SELECT id FROM my_work_snapshots WHERE my_work_id = %s AND stage = %s ORDER BY captured_at DESC, id DESC LIMIT 1",
                (normalized, stage),
            ).fetchone()
            if existing is not None:
                conn.execute("DELETE FROM my_work_snapshots WHERE my_work_id = %s AND stage = %s AND id <> %s", (normalized, stage, existing[0]))
                snapshot_id = conn.execute(
                    """
                    UPDATE my_work_snapshots
                    SET captured_at = %s, play_count = %s, digg_count = %s, comment_count = %s, collect_count = %s,
                        share_count = %s, follower_gain = %s, completion_rate = %s
                    WHERE id = %s RETURNING id
                    """,
                    (
                        captured_at, metrics["play_count"], metrics["digg_count"], metrics["comment_count"],
                        metrics["collect_count"], metrics["share_count"], metrics["follower_gain"], metrics["completion_rate"],
                        existing[0],
                    ),
                ).fetchone()[0]
            else:
                snapshot_id = conn.execute(
                    """
                    INSERT INTO my_work_snapshots
                        (my_work_id, captured_at, stage, play_count, digg_count, comment_count, collect_count,
                         share_count, follower_gain, completion_rate)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
                    """,
                    (
                        normalized, captured_at, stage, metrics["play_count"], metrics["digg_count"],
                        metrics["comment_count"], metrics["collect_count"], metrics["share_count"],
                        metrics["follower_gain"], metrics["completion_rate"],
                    ),
                ).fetchone()[0]
        else:
            snapshot_id = conn.execute(
                """
                INSERT INTO my_work_snapshots
                    (my_work_id, captured_at, stage, play_count, digg_count, comment_count, collect_count,
                     share_count, follower_gain, completion_rate)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (my_work_id, captured_at, stage) DO UPDATE SET
                    play_count = COALESCE(EXCLUDED.play_count, my_work_snapshots.play_count),
                    digg_count = COALESCE(EXCLUDED.digg_count, my_work_snapshots.digg_count),
                    comment_count = COALESCE(EXCLUDED.comment_count, my_work_snapshots.comment_count),
                    collect_count = COALESCE(EXCLUDED.collect_count, my_work_snapshots.collect_count),
                    share_count = COALESCE(EXCLUDED.share_count, my_work_snapshots.share_count),
                    follower_gain = COALESCE(EXCLUDED.follower_gain, my_work_snapshots.follower_gain),
                    completion_rate = COALESCE(EXCLUDED.completion_rate, my_work_snapshots.completion_rate)
                RETURNING id
                """,
                (
                    normalized, captured_at, stage, metrics["play_count"], metrics["digg_count"],
                    metrics["comment_count"], metrics["collect_count"], metrics["share_count"],
                    metrics["follower_gain"], metrics["completion_rate"],
                ),
            ).fetchone()[0]
        evaluation = recompute_work_baseline(conn, normalized, check_scope=False)
    snapshot = {
        "id": int(snapshot_id),
        "my_work_id": normalized,
        "stage": stage,
        "captured_at": _iso(captured_at),
        **metrics,
        "engagement": _engagement_from_counts(metrics),
    }
    from app.me import reviews as review_service

    review_service.backfill_from_snapshot(conn, normalized, snapshot, now=current)
    return {"snapshot": snapshot, "baseline": evaluation}


def _snapshot_metrics(row: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "play_count": int(row[0]) if row[0] is not None else None,
        "digg_count": int(row[1]) if row[1] is not None else None,
        "comment_count": int(row[2]) if row[2] is not None else None,
        "collect_count": int(row[3]) if row[3] is not None else None,
        "share_count": int(row[4]) if row[4] is not None else None,
        "follower_gain": int(row[5]) if row[5] is not None else None,
        "completion_rate": float(row[6]) if row[6] is not None else None,
    }


def _state_for_ratio(ratio: float | None) -> str:
    if ratio is None:
        return "unknown"
    if ratio >= BASELINE_ABOVE:
        return "above"
    if ratio < BASELINE_BELOW:
        return "below"
    return "on_track"


def get_my_work_detail(conn: Any, work_id: str, *, now: datetime | None = None, account_id: Any = None) -> dict[str, Any] | None:
    normalized = _parse_uuid(work_id)
    work = _fetch_my_work(conn, normalized)
    if work is None:
        return None
    _assert_work_access(conn, work, account_id)
    # 懒关联 works 行（导入/新建时已关联；旧数据或无 platform id 时幂等补齐）
    work_id_link = work.get("work_id")
    if not work_id_link and work.get("platform_work_id"):
        work_id_link = ensure_works_link(conn, normalized)
        work["work_id"] = work_id_link
    evaluation = evaluate_baseline(conn, work)
    if work["baseline_state"] != evaluation["state"] or (work["baseline_ratio"] is None) != (evaluation["ratio"] is None) or work["baseline_ratio"] != evaluation["ratio"]:
        _persist_baseline(conn, normalized, work["account_id"], evaluation)
        work["baseline_state"], work["baseline_ratio"] = evaluation["state"], evaluation["ratio"]
        work["baseline_state_label"] = BASELINE_STATE_LABELS.get(evaluation["state"], evaluation["state"])
    snapshot_rows = conn.execute(
        """
        SELECT id, captured_at, stage, play_count, digg_count, comment_count, collect_count, share_count,
               follower_gain, completion_rate
        FROM my_work_snapshots WHERE my_work_id = %s ORDER BY captured_at DESC, id DESC
        """,
        (normalized,),
    ).fetchall()
    snapshots: list[dict[str, Any]] = []
    for row in snapshot_rows:
        metrics = _snapshot_metrics(row[3:])
        engagement = _engagement_from_counts(metrics)
        snapshots.append(
            {
                "id": int(row[0]),
                "captured_at": _iso(row[1]),
                "stage": row[2],
                "stage_label": STAGE_LABELS.get(row[2], "手动/导入"),
                **metrics,
                "engagement": engagement,
            }
        )
    median = evaluation.get("median_engagement")
    timeline: list[dict[str, Any]] = []
    for stage in STAGES:
        matched = next((snap for snap in snapshots if snap["stage"] == stage), None)
        if matched is None:
            timeline.append(
                {"stage": stage, "stage_label": STAGE_LABELS[stage], "recorded": False, "captured_at": None,
                 "engagement": None, "ratio": None, "state": "unknown", "state_label": "未记录"}
            )
            continue
        engagement = matched["engagement"]
        ratio = round(float(engagement) / float(median), 3) if (median and median > 0 and engagement is not None) else None
        state = _state_for_ratio(ratio) if (evaluation["sample_size"] >= BASELINE_SAMPLE_SIZE and median and median > 0) else "unknown"
        timeline.append(
            {
                "stage": stage,
                "stage_label": STAGE_LABELS[stage],
                "recorded": True,
                "captured_at": matched["captured_at"],
                "engagement": engagement,
                "ratio": ratio,
                "state": state,
                "state_label": BASELINE_STATE_LABELS.get(state, state),
                "metrics": {
                    key: matched[key]
                    for key in ("play_count", "digg_count", "comment_count", "collect_count", "share_count", "follower_gain", "completion_rate")
                },
            }
        )
    return {
        **work,
        "snapshots": snapshots,
        "timeline": timeline,
        "baseline": evaluation,
        "baseline_state_label": BASELINE_STATE_LABELS.get(evaluation["state"], evaluation["state"]),
    }


# --------------------------------------------------------------------------- T8-F3 对标分位对比


def get_benchmark(conn: Any, work_id: str, *, now: datetime | None = None, account_id: Any = None) -> dict[str, Any] | None:
    """我对标分位对比：同平台、近 90 天、同赛道（我的账号带赛道时）已采作品池；样本 <30 条不给分位。"""
    current = now or _now()
    normalized = _parse_uuid(work_id)
    work = _fetch_my_work(conn, normalized)
    if work is None:
        return None
    _assert_work_access(conn, work, account_id)
    account_row = conn.execute(
        "SELECT a.id::text, a.followers, a.track_id::text, t.name FROM accounts a LEFT JOIN tracks t ON t.id = a.track_id WHERE a.id = %s",
        (work["account_id"],),
    ).fetchone()
    followers = int(account_row[1]) if account_row and account_row[1] is not None else 0
    track_id = account_row[2] if account_row else None
    track_name = account_row[3] if account_row else None
    thresholds = MetricThresholds.from_settings()
    window_days = thresholds.pool_window_days
    min_sample = thresholds.min_pool_sample
    floor = thresholds.ir_follower_floor
    since = current - timedelta(days=window_days)

    conditions = [
        "w.platform = 'douyin'",
        "a.role NOT IN ('me', 'dropped')",
        "w.publish_time IS NOT NULL",
        "w.publish_time >= %s",
        "w.publish_time <= %s",
    ]
    params: list[Any] = [since, current]
    if track_id:
        conditions.append("a.track_id = %s")
        params.append(track_id)
    rows = conn.execute(
        f"""
        SELECT (COALESCE(w.digg, 0) + COALESCE(w.comment_count, 0) + COALESCE(w.collect_count, 0) + COALESCE(w.share_count, 0))::float8,
               COALESCE(a.followers, 0)::float8
        FROM works w JOIN accounts a ON a.id = w.account_id
        WHERE {' AND '.join(conditions)}
        """,
        params,
    ).fetchall()
    pool_engagement = [float(row[0] or 0.0) for row in rows]
    pool_ir = [value / max(float(row[1] or 0.0), float(floor)) for value, row in zip(pool_engagement, rows)]
    sample_size = len(pool_engagement)
    sufficient = sample_size >= min_sample
    my_engagement = work["engagement"]
    my_ir = round(float(my_engagement) / max(float(followers), float(floor)), 4) if my_engagement is not None else None
    median_engagement = statistics.median(pool_engagement) if pool_engagement else None
    median_ir = statistics.median(pool_ir) if pool_ir else None

    def _metric_block(value: float | None, pool: list[float], median: float | None, digits: int = 2) -> dict[str, Any]:
        percentile = percentile_rank(float(value), pool) if (sufficient and value is not None and pool) else None
        return {
            "value": round(float(value), 4) if value is not None else None,
            "percentile": percentile,
            "median": round(float(median), 4) if median is not None else None,
            "above_median": (float(value) > float(median)) if (value is not None and median is not None) else None,
            "sufficient": sufficient,
        }

    scope = "track" if track_id else "platform"
    pool = {
        "name": f"同赛道对标池（{track_name}）" if track_id else "全平台对标池（我的账号未关联赛道）",
        "scope": scope,
        "track_id": track_id,
        "track_name": track_name,
        "platform": "douyin",
        "window_days": window_days,
        "since": since.isoformat(),
        "until": current.isoformat(),
        "min_sample": min_sample,
        "sample_size": sample_size,
        "sufficient": sufficient,
        "excluded_roles": ["me", "dropped"],
        "median_engagement": round(median_engagement, 2) if median_engagement is not None else None,
        "median_interaction_rate": round(median_ir, 4) if median_ir is not None else None,
        "insufficient_hint": (
            f"样本不足：对标池仅 {sample_size} 条作品（少于 {min_sample} 条），不给出分位与中位数结论" if not sufficient else None
        ),
    }
    return {
        "work_id": normalized,
        "my": {
            "engagement": my_engagement,
            "interaction_rate": my_ir,
            "followers": followers,
            "ir_follower_floor": floor,
            "play_count": work.get("play_count"),
            "digg_count": work.get("digg_count"),
            "comment_count": work.get("comment_count"),
            "collect_count": work.get("collect_count"),
            "share_count": work.get("share_count"),
        },
        "pool": pool,
        "engagement": _metric_block(my_engagement, pool_engagement, median_engagement),
        "interaction_rate": _metric_block(my_ir, pool_ir, median_ir, digits=4),
        "definitions": {
            "engagement": "互动量 E = 点赞 + 评论 + 收藏 + 分享（缺失按 0）",
            "interaction_rate": f"互动率 IR = E ÷ max(粉丝数, {floor})",
            "percentile": "midrank 百分位：100 × (池内严格小于当前值的数量 + 0.5 × 池内等于当前值的数量) ÷ 池样本量",
            "pool": pool["name"],
            "window": f"近 {window_days} 天（{since.date().isoformat()} 至 {current.date().isoformat()}）",
            "sample": f"当前样本量 {sample_size} 条；样本不足 {min_sample} 条时不给分位",
            "excluded": "对标池排除 role=me 与 dropped 账号；我的账号有赛道时仅取同赛道账号作品",
        },
        "generated_at": current.isoformat(),
    }


__all__ = [
    "ATTRIBUTION_PRESETS",
    "STAGES",
    "STAGE_LABELS",
    "SNAPSHOT_STAGES",
    "BASELINE_SAMPLE_SIZE",
    "BASELINE_STATE_LABELS",
    "MY_WORK_TEMPLATE_COLUMNS",
    "MeError",
    "NotFoundError",
    "bind_me_account",
    "unbind_me_account",
    "list_me_accounts",
    "switch_me_account",
    "get_overview",
    "template_csv",
    "import_my_works",
    "create_my_work",
    "update_my_work",
    "delete_my_work",
    "list_my_works",
    "get_my_work_detail",
    "ensure_works_link",
    "ensure_account_works_links",
    "evaluate_baseline",
    "recompute_work_baseline",
    "recompute_account_baselines",
    "add_snapshot",
    "get_benchmark",
    "extract_platform_work_id",
]
