"""T4-F3 赛道热词周报集成测试（PostgreSQL tracklens_test + FastAPI TestClient）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, PermanentJobError, register_default_handlers
from app.jobs.scheduler import build_scheduler, enqueue_hot_words_tick
from app.main import create_app
from app.trends import hot_words

WEEK = datetime(2026, 12, 21, tzinfo=timezone.utc).date()  # 2026-12-21 周一
PREV_WEEK = WEEK - timedelta(days=7)
IN_WEEK = datetime(2026, 12, 23, 4, 0, tzinfo=timezone.utc)  # 周三 12:00（上海）
PREV_IN_WEEK = datetime(2026, 12, 16, 4, 0, tzinfo=timezone.utc)


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _insert_track(conn, name: str) -> str:
    row = conn.execute("INSERT INTO tracks (name) VALUES (%s) RETURNING id::text", (name,)).fetchone()
    return str(row[0])


def _insert_account(conn, uid: str, *, track_id: str | None = None, role: str = "benchmark") -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status, track_id)
        VALUES ('douyin', %s, %s, 30000, %s, 'active', 'ready', %s) RETURNING id::text
        """,
        (uid, f"账号-{uid}", role, track_id),
    ).fetchone()
    return str(row[0])


def _insert_work(
    conn,
    account_id: str,
    pid: str,
    *,
    title: str,
    description: str = "记得分享给朋友",
    hashtags: list[str] | None = None,
    publish_time: datetime = IN_WEEK,
    engagement: int = 100,
    digg: int | None = None,
) -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, work_type, title, description, hashtags,
                           publish_time, digg, engagement, viral_index, is_viral, metrics_computed_at)
        VALUES ('douyin', %s, %s, 'video', %s, %s, %s, %s, %s, %s, 70.0, true, %s) RETURNING id::text
        """,
        (pid, account_id, title, description, list(hashtags or []), publish_time, digg if digg is not None else engagement, engagement, publish_time),
    ).fetchone()
    return str(row[0])


def _job(payload: dict) -> queue.JobRow:
    return queue.JobRow(
        id=str(uuid.uuid4()),
        job_type=queue.JOB_HOT_WORDS,
        target_type="all",
        target_id="*",
        dedupe_key=None,
        priority=8,
        status="running",
        attempts=1,
        max_attempts=3,
        scheduled_for=None,
        started_at=IN_WEEK,
        finished_at=None,
        last_error=None,
        payload=dict(payload),
        adapter=None,
    )


def _rows_by_word(conn, track_id: str, week=WEEK) -> dict[str, tuple]:
    rows = conn.execute(
        """
        SELECT word, mentions, prev_mentions, growth, is_new, source, sample_work_ids
        FROM hot_words WHERE track_id = %s AND stat_week = %s
        """,
        (track_id, week),
    ).fetchall()
    # psycopg 返回 uuid[] 元素为 UUID 对象，统一转成字符串便于与作品 id 文本比较
    return {row[0]: (row[0], row[1], row[2], row[3], row[4], row[5], [str(x) for x in (row[6] or [])]) for row in rows}


def _seed_growth_corpus(conn, track_id: str) -> dict:
    acc = _insert_account(conn, "hw_acc", track_id=track_id)
    dropped = _insert_account(conn, "hw_dropped", track_id=track_id, role="dropped")
    other_track = _insert_track(conn, "其他赛道")
    other_acc = _insert_account(conn, "hw_other", track_id=other_track)

    # 「小户型改造」：本周 10 条（含已弃用账号 1 条应排除）、上周 2 条
    target_ids: list[str] = []
    for i in range(10):
        target_ids.append(
            _insert_work(
                conn, acc, f"hw_small_{i}", title=f"小户型改造日记 第{i + 1}期",
                description="小户型改造前后对比，记得分享给朋友", hashtags=["小户型改造"],
                publish_time=IN_WEEK + timedelta(minutes=i), engagement=100 * (i + 1),
            )
        )
    _insert_work(conn, dropped, "hw_small_dropped", title="小户型改造 已弃用账号", hashtags=["小户型改造"], publish_time=IN_WEEK, engagement=99999)
    _insert_work(conn, other_acc, "hw_small_other_track", title="小户型改造 其他赛道", hashtags=["小户型改造"], publish_time=IN_WEEK, engagement=99999)
    for i in range(2):
        _insert_work(conn, acc, f"hw_small_prev_{i}", title="小户型改造 上周回顾", hashtags=["小户型改造"], publish_time=PREV_IN_WEEK, engagement=50)

    # 「阳台书房」：本周 4 条（无话题标签，纯标题/文案 n-gram），上周 0 条 → 新词
    for i in range(4):
        _insert_work(
            conn, acc, f"hw_balcony_{i}", title=f"阳台书房改造灵感 第{i + 1}期", description="把阳台书房利用起来，记得分享给朋友",
            publish_time=IN_WEEK, engagement=300 + i,
        )

    # 仅话题标签出现一次的词（话题完整词 ≥1 即入榜）
    _insert_work(conn, acc, "hw_tag_once", title="今天聊点别的", description="不相关的文案", hashtags=["断桥铝门窗"], publish_time=IN_WEEK, engagement=500)

    # 仅上周出现的词：厨房收纳（不应进入本周榜）
    for i in range(2):
        _insert_work(conn, acc, f"hw_old_{i}", title="厨房收纳技巧", publish_time=PREV_IN_WEEK, engagement=80)

    # 本周无发布时间的作品不参与
    _insert_work(conn, acc, "hw_no_pub", title="阳台书房 无发布时间", publish_time=IN_WEEK, engagement=1)
    conn.execute("UPDATE works SET publish_time = NULL WHERE platform_work_id = 'hw_no_pub'")
    return {"account": acc, "target_ids": target_ids}


# --------------------------------------------------------------------------- 计算口径


def test_weekly_hot_words_growth_new_words_thresholds_and_idempotency(conn):
    track_id = _insert_track(conn, "家装改造")
    seeded = _seed_growth_corpus(conn, track_id)

    summary = hot_words.compute_hot_words_for_track(conn, track_id, WEEK)
    assert summary["stat_week"] == "2026-12-21" and summary["works_target"] == 15 and summary["works_prev"] == 4
    rows = _rows_by_word(conn, track_id)

    # 小户型改造：本周 10（排除已弃用账号与其他赛道）/ 上周 2 → growth = (10-2)/2 = 4.0
    word, mentions, prev_mentions, growth, is_new, source, sample_ids = rows["小户型改造"]
    assert (mentions, prev_mentions, float(growth), is_new) == (10, 2, 4.0, False)
    assert source in ("mixed", "hashtag", "title", "desc")
    assert len(sample_ids) == 10 and set(sample_ids) == set(seeded["target_ids"])
    assert sample_ids[0] == seeded["target_ids"][9]  # engagement 最大的（1000）排第一

    # 阳台书房：本周 4 / 上周 0 → 新词 growth=NULL is_new=true（来自标题/文案 n-gram，无话题标签）
    word, mentions, prev_mentions, growth, is_new, source, sample_ids = rows["阳台书房"]
    assert mentions == 4 and prev_mentions == 0 and growth is None and is_new is True
    assert source in ("mixed", "title", "desc")
    assert len(sample_ids) == 4

    # 断桥铝门窗：仅话题标签出现 1 次 → 入榜；source=hashtag；未出现在本周之外的作品
    word, mentions, prev_mentions, growth, is_new, source, sample_ids = rows["断桥铝门窗"]
    assert mentions == 1 and prev_mentions == 0 and growth is None and is_new is True
    assert source == "hashtag" and len(sample_ids) == 1

    # 停用词「分享」不出现；“仅上周出现”的厨房收纳不进入本周榜
    assert "分享" not in rows and "厨房收纳" not in rows
    assert "阳台书房" in rows

    # 重复计算幂等（先删后插，不产生重复行）
    count_before = conn.execute("SELECT count(*) FROM hot_words WHERE track_id = %s AND stat_week = %s", (track_id, WEEK)).fetchone()[0]
    hot_words.compute_hot_words_for_track(conn, track_id, WEEK)
    count_after = conn.execute("SELECT count(*) FROM hot_words WHERE track_id = %s AND stat_week = %s", (track_id, WEEK)).fetchone()[0]
    assert count_after == count_before and count_after == len(rows)
    # 上周的作品不因本周计算而被写入上周行
    assert conn.execute("SELECT count(*) FROM hot_words WHERE track_id = %s AND stat_week = %s", (track_id, PREV_WEEK)).fetchone()[0] == 0

    # 停用词调整后重算生效：通过 app_settings 追加「阳台书房」→ 重算后该词消失；移除后恢复
    conn.execute(
        "INSERT INTO app_settings (key, value) VALUES ('hot_words.stopwords', '[\"阳台书房\"]'::jsonb) "
        "ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value"
    )
    try:
        hot_words.compute_hot_words_for_track(conn, track_id, WEEK)
        assert "阳台书房" not in _rows_by_word(conn, track_id)
        # 显式传入 stopwords 也可覆盖配置（测试/任务调用方可控）
        custom = hot_words.load_stopwords(conn, extra=["小户型改造"])
        hot_words.compute_hot_words_for_track(conn, track_id, WEEK, stopwords=custom)
        assert "小户型改造" not in _rows_by_word(conn, track_id)
    finally:
        conn.execute("DELETE FROM app_settings WHERE key = 'hot_words.stopwords'")
    hot_words.compute_hot_words_for_track(conn, track_id, WEEK)
    assert "阳台书房" in _rows_by_word(conn, track_id) and "小户型改造" in _rows_by_word(conn, track_id)

    # 另一周（上周）单独计算：本周词变为「上周对比」——厨房收纳上周 2 条、本周 0 条不进入上周榜单；
    # 小户型改造上周 2 条 → 上周榜 mentions=2, prev=0, is_new=True, growth=None
    hot_words.compute_hot_words_for_track(conn, track_id, PREV_WEEK)
    prev_rows = _rows_by_word(conn, track_id, PREV_WEEK)
    assert prev_rows["小户型改造"][1] == 2 and prev_rows["小户型改造"][3] is None and prev_rows["小户型改造"][4] is True
    assert "厨房收纳" in prev_rows and "阳台书房" not in prev_rows


def test_run_hot_words_week_job_and_validation(conn):
    t1 = _insert_track(conn, "赛道一")
    t2 = _insert_track(conn, "赛道二")
    acc1 = _insert_account(conn, "hw_job_acc1", track_id=t1)
    acc2 = _insert_account(conn, "hw_job_acc2", track_id=t2)
    _insert_work(conn, acc1, "hw_job_1", title="阳台书房改造灵感", publish_time=IN_WEEK, hashtags=["阳台书房"])
    _insert_work(conn, acc2, "hw_job_2", title="阳台书房改造灵感", publish_time=IN_WEEK, hashtags=["阳台书房"])

    # 缺省 payload → 按 now 计算上一完整周（now=2026-12-28 周一 → 计算 2026-12-21 周）
    monday_now = datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc)
    result = hot_words.run_hot_words_week(conn, _job({}), now=monday_now)
    info = result.request_info["hot_words"]
    assert info["stat_week"] == "2026-12-21" and info["tracks"] == 2 and info["words"] >= 2
    assert result.items_count == info["words"]
    assert {t["track_id"] for t in info["per_track"]} == {t1, t2}

    # 指定 stat_week + 单个 track_id：只重算该赛道，不影响其他赛道
    conn.execute("DELETE FROM hot_words WHERE track_id = %s", (t2,))
    single = hot_words.run_hot_words_week(conn, _job({"stat_week": "2026-12-21", "track_id": t1}), now=monday_now)
    assert single.request_info["hot_words"]["tracks"] == 1
    assert conn.execute("SELECT count(*) FROM hot_words WHERE track_id = %s", (t1,)).fetchone()[0] >= 1
    assert conn.execute("SELECT count(*) FROM hot_words WHERE track_id = %s", (t2,)).fetchone()[0] == 0

    # 未来周 / 未知赛道 / 非法日期 → PermanentJobError
    with pytest.raises(PermanentJobError):
        hot_words.run_hot_words_week(conn, _job({"stat_week": "2027-01-04"}), now=monday_now)
    with pytest.raises(PermanentJobError):
        hot_words.run_hot_words_week(conn, _job({"stat_week": "2026-12-21", "track_id": str(uuid.uuid4())}), now=monday_now)
    with pytest.raises(PermanentJobError):
        hot_words.run_hot_words_week(conn, _job({"stat_week": "not-a-date"}), now=monday_now)


# --------------------------------------------------------------------------- API 与灵感卡


def test_hot_words_api_query_recompute_and_inspiration(conn, test_dsn):
    client = _client(test_dsn)
    track_a = _insert_track(conn, "赛道A")
    track_b = _insert_track(conn, "赛道B")
    acc_a = _insert_account(conn, "hw_api_a", track_id=track_a)
    acc_b = _insert_account(conn, "hw_api_b", track_id=track_b)

    now = datetime.now(timezone.utc)
    this_monday = hot_words.current_week_start(now)
    start_utc, _ = hot_words.week_bounds(this_monday)
    in_week = start_utc + timedelta(days=2, hours=4)
    prev_week_slot = in_week - timedelta(days=7)

    for i in range(3):
        _insert_work(conn, acc_a, f"hw_api_a_{i}", title="阳台书房改造灵感", description="小户型改造思路", publish_time=in_week, engagement=200 + i, hashtags=["阳台书房"])
    _insert_work(conn, acc_a, "hw_api_a_prev", title="阳台书房改造灵感", publish_time=prev_week_slot, engagement=50)
    _insert_work(conn, acc_b, "hw_api_b_1", title="小户型改造日记", publish_time=in_week, engagement=300, hashtags=["小户型改造"])
    _insert_work(conn, acc_b, "hw_api_b_2", title="小户型改造日记", publish_time=in_week, engagement=350, hashtags=["小户型改造"])

    # 手动重算 API：入队 + 活跃去重（周参数归一化到周一）
    recompute = client.post("/api/hot-words/recompute", json={"track_id": track_a, "week": (this_monday + timedelta(days=3)).isoformat()})
    assert recompute.status_code == 202, recompute.text
    body = recompute.json()
    assert body["created"] is True and body["stat_week"] == this_monday.isoformat() and body["track_id"] == track_a
    job = queue.get_job(conn, body["job_id"])
    assert job.job_type == "hot_words_compute" and job.target_type == "all" and job.target_id == "*"
    assert job.payload == {"stat_week": this_monday.isoformat(), "track_id": track_a}
    assert job.priority == queue.JOB_PRIORITIES[queue.JOB_HOT_WORDS]
    assert job.dedupe_key == f"hot_words:{track_a}:{this_monday.isoformat()}"
    dup = client.post("/api/hot-words/recompute", json={"track_id": track_a, "week": this_monday.isoformat()})
    assert dup.status_code == 202 and dup.json()["job_id"] is None and dup.json()["created"] is False

    # 执行任务（模拟 worker）：只算 track_a
    result = hot_words.run_hot_words_week(conn, job, now=now)
    assert result.items_count >= 2

    # 查询：不传 week → 该赛道最近有数据的周（本周）
    resp = client.get("/api/hot-words", params={"track": track_a})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["track_id"] == track_a and data["track_name"] == "赛道A"
    assert data["stat_week"] == this_monday.isoformat()
    assert data["week_start"] == this_monday.isoformat()
    assert data["week_end"] == (this_monday + timedelta(days=6)).isoformat()
    assert data["available_weeks"] == [this_monday.isoformat()]
    assert len(data["tracks"]) == 2 and data["total"] == len(data["items"]) >= 2
    by_word = {item["word"]: item for item in data["items"]}
    assert [item["rank"] for item in data["items"]] == list(range(1, len(data["items"]) + 1))

    # 阳台书房：本周 3 / 上周 1 → growth = 2.0；示例作品含封面/标题/指标等字段，按互动量降序
    balcony = by_word["阳台书房"]
    assert balcony["mentions"] == 3 and balcony["prev_mentions"] == 1 and balcony["growth"] == 2.0 and balcony["is_new"] is False
    assert len(balcony["sample_works"]) == 3
    assert balcony["sample_works"][0]["title"] == "阳台书房改造灵感"
    assert balcony["sample_works"][0]["engagement"] == 202
    assert balcony["sample_works"][0]["author_nickname"] == "账号-hw_api_a"
    assert set(balcony["sample_works"][0]) >= {"id", "title", "cover_url", "publish_time", "digg", "engagement", "viral_index", "is_viral", "author_nickname"}

    # 小户型改造：赛道 A 本周 3 条来自文案、上周 0 条 → 新词（赛道 B 的作品不计入 A）
    small = by_word["小户型改造"]
    assert small["mentions"] == 3 and small["is_new"] is True and small["growth"] is None and small["prev_mentions"] == 0

    # 未计算的赛道 / 无数据周 → 空榜（不伪造）
    empty_track = client.get("/api/hot-words", params={"track": track_b})
    assert empty_track.status_code == 200
    assert empty_track.json()["total"] == 0 and empty_track.json()["items"] == []
    assert empty_track.json()["stat_week"] == this_monday.isoformat()
    empty_week = client.get("/api/hot-words", params={"track": track_a, "week": (this_monday - timedelta(days=7)).isoformat()})
    assert empty_week.status_code == 200 and empty_week.json()["total"] == 0 and empty_week.json()["items"] == []
    # 不传 track → 默认最早创建的赛道（track_a）
    assert client.get("/api/hot-words").json()["track_id"] == track_a

    # 参数校验
    assert client.get("/api/hot-words", params={"track": "bad-uuid"}).status_code == 400
    assert client.get("/api/hot-words", params={"track": str(uuid.uuid4())}).status_code == 404
    assert client.get("/api/hot-words", params={"week": "2026-13-40"}).status_code == 400
    assert client.post("/api/hot-words/recompute", json={"week": (this_monday + timedelta(days=14)).isoformat()}).status_code == 400
    assert client.post("/api/hot-words/recompute", json={"week": "bad"}).status_code == 400
    assert client.post("/api/hot-words/recompute", json={"track_id": "bad-uuid"}).status_code == 400
    assert client.post("/api/hot-words/recompute", json={"track_id": str(uuid.uuid4())}).status_code == 404

    # 热词转灵感卡：走统一灵感服务；source_type=hot_word、excerpt=词本身、source_url 回链热词页并高亮
    created = client.post("/api/inspirations", json={"source_type": "hot_word", "source_id": "阳台书房"})
    assert created.status_code == 201, created.text
    card = created.json()
    assert card["created"] is True and card["duplicate"] is False
    assert card["source_type"] == "hot_word" and card["source_id"] == "阳台书房"
    assert card["excerpt"] == "阳台书房" and card["insight_type"] == "topic"
    assert card["source_url"].startswith("/trends?tab=words&word=")
    assert card["status"] == "new"
    again = client.post("/api/inspirations", json={"source_type": "hot_word", "source_id": "阳台书房"})
    assert again.status_code == 200 and again.json()["id"] == card["id"] and again.json()["duplicate"] is True
    # 未收录的热词 → 404；缺 source_id → 400；非法类型 → 422
    assert client.post("/api/inspirations", json={"source_type": "hot_word", "source_id": "不存在的词"}).status_code == 404
    assert client.post("/api/inspirations", json={"source_type": "hot_word"}).status_code == 400
    assert client.post("/api/inspirations", json={"source_type": "bogus", "source_id": "x"}).status_code == 422
    # 热词页数据不受灵感创建影响
    assert client.get("/api/hot-words", params={"track": track_a}).json()["total"] == data["total"]


def test_hot_words_no_tracks_returns_empty(conn, test_dsn):
    client = _client(test_dsn)
    resp = client.get("/api/hot-words")
    assert resp.status_code == 200
    body = resp.json()
    assert body["track_id"] is None and body["tracks"] == [] and body["items"] == [] and body["total"] == 0
    assert body["stat_week"] == hot_words.current_week_start(datetime.now(timezone.utc)).isoformat()


def test_hot_words_tick_and_handler_registration(conn, test_dsn):
    t0 = datetime(2026, 12, 28, 2, 0, tzinfo=timezone.utc)  # 上海时间周一 10:00
    first = enqueue_hot_words_tick(conn, now=t0)
    assert first is not None
    job = queue.get_job(conn, first)
    assert job.job_type == "hot_words_compute" and job.target_type == "all" and job.target_id == "*"
    assert job.priority == 8 and job.payload == {"stat_week": "2026-12-21"}
    assert job.dedupe_key == "hot_words:all:2026-12-21"
    # 同一周内重复 tick 不重复入队；下一周 → 新的任务（计算 2026-12-28 周）
    assert enqueue_hot_words_tick(conn, now=t0 + timedelta(days=2)) is None
    nxt = enqueue_hot_words_tick(conn, now=t0 + timedelta(days=7))
    assert nxt is not None and nxt != first
    assert queue.get_job(conn, nxt).payload == {"stat_week": "2026-12-28"}

    registry = HandlerRegistry()
    register_default_handlers(registry)
    assert "hot_words_compute" in registry.job_types()
    scheduler = build_scheduler(test_dsn, registry)
    try:
        jobs = {item.id: item for item in scheduler.get_jobs()}
        assert "tick_hot_words" in jobs
        trigger = str(jobs["tick_hot_words"].trigger)
        assert "day_of_week='mon'" in trigger and "hour='1'" in trigger and "minute='30'" in trigger
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
