"""T8 我的账号复盘集成测试（真实 PostgreSQL tracklens_test + TestClient）。"""

from __future__ import annotations

import csv
import io
import json
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.collectors.models import CommentItem, Page
from app.comments import clustering, service as comment_service
from app.config import Settings
from app.jobs import queue
from app.jobs.handlers import HandlerRegistry, register_default_handlers
from app.main import create_app

NOW = datetime(2026, 12, 28, 12, 0, 0, tzinfo=timezone.utc)
TEMPLATE_HEADER = [
    "作品链接", "作品ID", "标题", "发布时间", "时长", "播放量", "点赞", "评论", "收藏", "分享", "涨粉", "完播率", "平均播放时长", "2秒跳出率",
]


def _client(test_dsn: str, **overrides) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING", **overrides)))


def _insert_account(conn, uid: str, *, role: str = "benchmark", track_id: str | None = None, followers: int = 10000, sec_uid: str | None = None) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status, track_id)
        VALUES ('douyin', %s, %s, %s, %s, 'active', 'ready', %s) RETURNING id::text
        """,
        (sec_uid or uid, f"账号-{uid}", followers, role, track_id),
    ).fetchone()
    return str(row[0])


def _insert_track(conn, name: str) -> str:
    return str(conn.execute("INSERT INTO tracks (name) VALUES (%s) RETURNING id::text", (name,)).fetchone()[0])


def _csv_bytes(header: list[str], rows: list[list[object]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue().encode("utf-8")


def _upload_my_works(client: TestClient, filename: str, data: bytes):
    return client.post("/api/me/works/import", files={"file": (filename, data, "text/csv")})


def _insert_peer_work(conn, account_id: str, pid: str, *, digg: int, publish_time: datetime | None = None, comments: int = 0, collect: int = 0, share: int = 0) -> str:
    row = conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, publish_time, digg, comment_count, collect_count, share_count)
        VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id::text
        """,
        (pid, account_id, f"对标-{pid}", publish_time or (NOW - timedelta(days=5)), digg, comments, collect, share),
    ).fetchone()
    return str(row[0])


# --------------------------------------------------------------------------- T8-F1 绑定 / 解绑 / 概览


def test_me_bind_overview_unbind_preserves_history(conn, test_dsn):
    client = _client(test_dsn)
    account_a = _insert_account(conn, "me_a", followers=20000)
    account_b = _insert_account(conn, "me_b", followers=8000)

    # 未设置我的账号：概览与列表给出引导
    overview = client.get("/api/me/overview").json()
    assert overview["account"] is None and "尚未设置我的账号" in overview["hint"]
    assert client.get("/api/me/works").json()["total"] == 0
    assert client.get("/api/me/works").json()["hint"] == "尚未设置我的账号"

    # 绑定 A → role=me；概览展示账号资料与空作品概览
    bind_a = client.post("/api/me/bind", json={"account_id": account_a})
    assert bind_a.status_code == 200, bind_a.text
    body = bind_a.json()
    assert body["account"]["id"] == account_a and body["account"]["role"] == "me" and body["account"]["nickname"] == "账号-me_a"
    assert body["works"]["total"] == 0 and "还没有我的作品数据" in body["hint"]
    assert body["attribution_presets"][:4] == ["选题", "标题", "封面", "前3秒"]

    # 给 A 写入一条我的作品与一条对标数据（模拟历史）
    my_work_id = conn.execute(
        """
        INSERT INTO my_works (account_id, platform_work_id, title, play_count, digg_count, comment_count, collect_count, share_count)
        VALUES (%s, 'hist_1', '历史作品', 1000, 100, 10, 5, 5) RETURNING id::text
        """,
        (account_a,),
    ).fetchone()[0]
    _insert_peer_work(conn, account_a, "hist_peer", digg=200)

    # 角色筛选：me 账号不计入 benchmark 列表
    benchmark_ids = {item["id"] for item in client.get("/api/accounts", params={"role": "benchmark", "page_size": 50}).json()["items"]}
    assert account_a not in benchmark_ids and account_b in benchmark_ids

    # 绑定 B（多账号矩阵）：A、B 均为 me，激活账号为 B；不降级 A
    bind_b = client.post("/api/me/bind", json={"account_id": account_b})
    assert bind_b.status_code == 200 and bind_b.json()["account"]["id"] == account_b
    assert bind_b.json()["active_account_id"] == account_b
    roles = dict(conn.execute("SELECT id::text, role FROM accounts WHERE id = ANY(%s::uuid[])", ([account_a, account_b],)).fetchall())
    assert roles == {account_a: "me", account_b: "me"}
    assert {item["id"] for item in bind_b.json()["accounts"]} == {account_a, account_b}
    # A 的历史作品与对标数据未受影响
    assert conn.execute("SELECT count(*) FROM my_works WHERE account_id = %s", (account_a,)).fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM works WHERE account_id = %s", (account_a,)).fetchone()[0] == 1
    # 激活账号为 B 时列表只看 B（B 暂无作品）
    assert client.get("/api/me/works").json()["total"] == 0
    assert client.get("/api/me/works", params={"account_id": account_a}).json()["total"] == 1

    # 切回 A → 概览统计（作品、来源、基线分布）
    rebind = client.post("/api/me/switch", json={"account_id": account_a}).json()
    works = rebind["works"]
    assert works["total"] == 1 and works["total_play"] == 1000 and works["total_digg"] == 100
    assert works["sources"]["manual"] == 1 and works["sources"]["import"] == 0
    assert set(works["baselines"].keys()) == {"above", "on_track", "below", "unknown"}
    assert works["baselines"]["unknown"] == 1  # 仅 1 条数据，样本不足

    # 解绑当前激活账号 A：role 回 benchmark，不删除历史；激活账号自动回退到剩余的 me 账号 B
    unbind = client.post("/api/me/unbind")
    assert unbind.status_code == 200
    assert unbind.json()["unbound_account_id"] == account_a and unbind.json()["works_preserved"] == 1
    assert unbind.json()["active_account_id"] == account_b
    assert conn.execute("SELECT role FROM accounts WHERE id = %s", (account_a,)).fetchone()[0] == "benchmark"
    assert conn.execute("SELECT count(*) FROM my_works WHERE id = %s", (my_work_id,)).fetchone()[0] == 1
    assert client.get("/api/me/overview").json()["account"]["id"] == account_b

    # 再解绑 B（唯一剩余 me）→ 概览回到未绑定；已解绑账号的历史作品仍保留
    unbind_b = client.post("/api/me/unbind", json={"account_id": account_b})
    assert unbind_b.status_code == 200 and unbind_b.json()["unbound_account_id"] == account_b
    assert unbind_b.json()["active_account_id"] is None
    assert client.get("/api/me/overview").json()["account"] is None
    assert client.post("/api/me/unbind").json()["unbound_account_id"] is None
    assert conn.execute("SELECT count(*) FROM my_works WHERE id = %s", (my_work_id,)).fetchone()[0] == 1

    # 错误路径
    assert client.post("/api/me/bind", json={"account_id": str(uuid.uuid4())}).status_code == 404
    assert client.post("/api/me/bind", json={"account_id": "not-a-uuid"}).status_code == 404
    assert client.post("/api/me/bind", json={}).status_code == 422
    assert client.post("/api/me/switch", json={"account_id": account_a}).status_code == 404
    assert client.post("/api/me/switch", json={"account_id": "bad-uuid"}).status_code == 404


# --------------------------------------------------------------------------- T8-F2 导入 / 手动维护 / 标签筛选


def test_my_works_import_120_rows_idempotent_and_validation(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn, "me_import")
    client.post("/api/me/bind", json={"account_id": account_id})

    # 模板下载：UTF-8 BOM，表头与示例行
    tpl = client.get("/api/me/works/template")
    assert tpl.status_code == 200 and tpl.content.startswith(b"\xef\xbb\xbf")
    assert "tracklens_my_works_template.csv" in tpl.headers["content-disposition"]
    tpl_rows = list(csv.reader(io.StringIO(tpl.content.decode("utf-8-sig"))))
    assert tpl_rows[0] == TEMPLATE_HEADER and len(tpl_rows) == 2

    # 导入 120 行（含百分比/小数完播率、空可选列）
    rows: list[list[object]] = []
    for i in range(120):
        rows.append(
            [
                "", f"mw_{i:03d}", f"我的作品{i}", f"2026-12-{(i % 27) + 1:02d} 10:00:00", 30 + i % 30,
                1000 + i, 100 + i, 10 + i, 20 + i, 5 + i, i % 5,
                "35%" if i % 2 == 0 else round(0.2 + (i % 50) / 100, 2), 18.5, "28%",
            ]
        )
    started = time.perf_counter()
    resp = _upload_my_works(client, "my_works.csv", _csv_bytes(TEMPLATE_HEADER, rows))
    elapsed = time.perf_counter() - started
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 120 and body["updated"] == 0 and body["imported"] == 120 and body["failed"] == 0
    assert body["total_rows"] == 120 and body["source"] == "import"
    assert elapsed <= 5.0, f"120 行导入耗时 {elapsed:.2f}s 超过 5s"
    sample = conn.execute(
        "SELECT title, play_count, digg_count, completion_rate, avg_watch_sec, bounce_2s_rate, source, work_id::text, baseline_state "
        "FROM my_works WHERE account_id = %s AND platform_work_id = 'mw_000'",
        (account_id,),
    ).fetchone()
    assert sample[:3] == ("我的作品0", 1000, 100)
    assert float(sample[3]) == 0.35 and float(sample[4]) == 18.5 and float(sample[5]) == 0.28
    assert sample[6] == "import" and sample[7] is not None  # 已自动关联/创建 works 行
    # 120 条作品存在其他 ≥20 条，判定已计算（非 unknown）
    assert sample[8] in ("above", "on_track", "below")
    works_count = conn.execute("SELECT count(*) FROM works WHERE account_id = %s", (account_id,)).fetchone()[0]
    assert works_count == 120
    assert conn.execute("SELECT count(*) FROM my_works WHERE account_id = %s AND work_id IS NOT NULL", (account_id,)).fetchone()[0] == 120

    # 重复导入（首行播放量更新）→ 不新增行，数值更新，source 仍为 import
    rows2 = [list(r) for r in rows]
    rows2[0][5] = 99999
    resp2 = _upload_my_works(client, "my_works.csv", _csv_bytes(TEMPLATE_HEADER, rows2))
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert body2["created"] == 0 and body2["updated"] == 120 and body2["failed"] == 0
    assert conn.execute("SELECT count(*) FROM my_works WHERE account_id = %s", (account_id,)).fetchone()[0] == 120
    updated = conn.execute("SELECT play_count, source FROM my_works WHERE platform_work_id = 'mw_000'").fetchone()
    assert updated == (99999, "import")

    # 校验失败：文件第 8 行（前 7 行合法，第 7 条数据行）播放量「十万」→ 422 + 行号/字段/原因，整批不写入
    bad_rows = [list(r) for r in rows[:7]]
    bad_rows[6][5] = "十万"
    bad = _upload_my_works(client, "bad.csv", _csv_bytes(TEMPLATE_HEADER, bad_rows))
    assert bad.status_code == 422, bad.text
    assert bad.json()["error"]["code"] == "IMPORT_VALIDATION_FAILED"
    errors = bad.json()["error"]["details"]["errors"]
    assert any(item["row"] == 8 and item["field"] == "播放量" and "必须是整数" in item["message"] and item["value"] == "十万" for item in errors)
    # 整批拒绝：同一批里的合法新行也不落库
    with_new = [["", "should_not_exist", "不应入库", "2026-12-01", "10", "100", "1", "0", "0", "0", "0", "", "", ""], ["", "good_row", "合法行", "2026-12-01", "10", "100", "1", "0", "0", "0", "0", "", "", ""], ["", "bad_row", "坏行", "2026-12-01", "10", "abc", "1", "0", "0", "0", "0", "", "", ""]]
    rejected = _upload_my_works(client, "reject.csv", _csv_bytes(TEMPLATE_HEADER, with_new))
    assert rejected.status_code == 422
    assert rejected.json()["error"]["details"]["error_count"] == 1
    assert conn.execute("SELECT count(*) FROM my_works WHERE platform_work_id IN ('should_not_exist', 'good_row')").fetchone()[0] == 0
    # 其他错误：缺标题 / 重复行 / 非法比率 / 缺必填表头 / 无作品ID与链接
    cases = [
        (["", "err_0001", "", "2026-12-01", "10", "100", "1", "0", "0", "0", "0", "", "", ""], "标题", 2, "不能为空"),
        (["", "err_0001", "标题1", "2026-12-01", "10", "100", "1", "0", "0", "0", "0", "", "", ""], "platform_work_id", 3, "文件内重复"),
        (["", "err_0002", "标题2", "2026-12-01", "10", "100", "1", "0", "0", "0", "0", "150%", "", ""], "完播率", 2, "0–1"),
        (["", "", "无ID无链接", "2026-12-01", "10", "100", "1", "0", "0", "0", "0", "", "", ""], "platform_work_id", 2, "需要提供"),
    ]
    for row, field, row_no, keyword in cases:
        payload_rows = [row]
        if field == "platform_work_id" and row_no == 3:
            payload_rows = [["", "err_0001", "标题1", "2026-12-01", "10", "100", "1", "0", "0", "0", "0", "", "", ""], row]
        res = _upload_my_works(client, "case.csv", _csv_bytes(TEMPLATE_HEADER, payload_rows))
        assert res.status_code == 422, (field, res.text)
        detail = res.json()["error"]["details"]["errors"][0]
        assert detail["row"] == row_no and detail["field"] == field and keyword in detail["message"], detail
    missing_header = _upload_my_works(client, "h.csv", _csv_bytes([h for h in TEMPLATE_HEADER if h != "标题"], [["", "x1", "2026-12-01", "1", "1", "1", "1", "1", "1", "1", "1", "", ""]]))
    assert missing_header.status_code == 422 and any("缺少必填列" in e["message"] for e in missing_header.json()["error"]["details"]["errors"])

    # 文件级错误：空文件 / 仅表头 / 不支持的扩展名
    assert _upload_my_works(client, "empty.csv", b"").status_code == 400
    assert _upload_my_works(client, "head.csv", _csv_bytes(TEMPLATE_HEADER, [])).status_code == 400
    assert _upload_my_works(client, "old.xls", b"abc").status_code == 400

    # XLSX：仅填作品链接（自动提取作品 ID）+ 百分比完播率
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["作品链接", "标题", "发布时间", "播放量", "点赞", "完播率"])
    ws.append(["https://www.douyin.com/video/7123456789012345678", "链接导入作品", "2026-12-10 08:00:00", 500, 20, "40%"])
    buffer = io.BytesIO()
    wb.save(buffer)
    xlsx_resp = client.post("/api/me/works/import", files={"file": ("my.xlsx", buffer.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert xlsx_resp.status_code == 200, xlsx_resp.text
    assert xlsx_resp.json()["created"] == 1
    row = conn.execute("SELECT platform_work_id, completion_rate, play_count FROM my_works WHERE platform_work_id = '7123456789012345678'").fetchone()
    assert row[0] == "7123456789012345678" and float(row[1]) == 0.4 and row[2] == 500


def test_my_work_manual_crud_attribution_filters_and_edit(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn, "me_manual")
    client.post("/api/me/bind", json={"account_id": account_id})

    created = client.post(
        "/api/me/works",
        json={
            "share_url": "https://www.douyin.com/video/7000000000000000001",
            "title": "手动录入作品",
            "publish_time": "2026-12-20 19:30:00",
            "duration_sec": 45,
            "play_count": 12000,
            "digg_count": 100,
            "comment_count": 20,
            "collect_count": 30,
            "share_count": 10,
            "follower_gain": 25,
            "completion_rate": "35%",
            "avg_watch_sec": 18.5,
            "bounce_2s_rate": 0.28,
            "attribution_tags": ["选题", "前3秒"],
        },
    )
    assert created.status_code == 201, created.text
    work = created.json()
    work_id = work["id"]
    assert work["platform_work_id"] == "7000000000000000001" and work["source"] == "manual"
    assert work["engagement"] == 160 and work["completion_rate"] == 0.35 and abs(work["avg_watch_sec"] - 18.5) < 0.01
    assert work["attribution_tags"] == ["选题", "前3秒"]
    assert work["work_id"] is not None  # 自动关联 works 行（评论回流）
    assert work["baseline_state"] == "unknown" and "历史样本不足" in work["baseline"]["hint"]
    assert len(work["timeline"]) == 4 and all(item["recorded"] is False for item in work["timeline"])
    linked = conn.execute("SELECT platform_work_id, source FROM works WHERE id = %s", (work["work_id"],)).fetchone()
    assert linked == ("7000000000000000001", "manual")

    # 同账号同作品ID再次手动新建 → 幂等更新而非新增行
    again = client.post("/api/me/works", json={"platform_work_id": "7000000000000000001", "title": "手动录入作品（改）", "play_count": 13000})
    assert again.status_code == 201 and again.json()["id"] == work_id
    assert again.json()["title"] == "手动录入作品（改）" and again.json()["play_count"] == 13000
    assert conn.execute("SELECT count(*) FROM my_works WHERE account_id = %s", (account_id,)).fetchone()[0] == 1

    # 归因标签筛选：添加后命中，修改/移除后不命中
    by_tag = client.get("/api/me/works", params={"attribution_tag": "前3秒"}).json()
    assert by_tag["total"] == 1 and by_tag["items"][0]["id"] == work_id
    patched = client.patch(f"/api/me/works/{work_id}", json={"attribution_tags": ["发布时间", "自定义标签"], "title": "改名后的作品", "digg_count": 200})
    assert patched.status_code == 200, patched.text
    assert patched.json()["attribution_tags"] == ["发布时间", "自定义标签"] and patched.json()["title"] == "改名后的作品"
    assert patched.json()["engagement"] == 260
    assert client.get("/api/me/works", params={"attribution_tag": "前3秒"}).json()["total"] == 0
    by_tag2 = client.get("/api/me/works", params={"attribution_tag": "发布时间"}).json()
    assert by_tag2["total"] == 1 and by_tag2["items"][0]["attribution_tags"] == ["发布时间", "自定义标签"]
    assert client.get("/api/me/works", params={"q": "改名后"}).json()["total"] == 1
    assert client.get("/api/me/works", params={"source": "manual"}).json()["total"] == 1
    assert client.get("/api/me/works", params={"source": "import"}).json()["total"] == 0

    # 校验错误
    assert client.post("/api/me/works", json={"title": "缺作品ID"}).status_code == 400
    assert client.post("/api/me/works", json={"platform_work_id": "7000000000000000002", "title": "坏比率", "completion_rate": "150%"}).status_code == 400
    assert client.post("/api/me/works", json={"platform_work_id": "7000000000000000003", "title": "坏点赞", "digg_count": "一万"}).status_code == 400
    assert client.patch(f"/api/me/works/{work_id}", json={}).status_code == 400
    assert client.patch(f"/api/me/works/{work_id}", json={"attribution_tags": [f"t{i}" for i in range(21)]}).status_code in (400, 422)
    assert client.patch(f"/api/me/works/{work_id}", json={"attribution_tags": ["x" * 21]}).status_code == 400
    assert client.get(f"/api/me/works/{uuid.uuid4()}").status_code == 404
    assert client.patch(f"/api/me/works/bad-uuid", json={"title": "x"}).status_code == 404

    # 删除
    deleted = client.delete(f"/api/me/works/{work_id}")
    assert deleted.status_code == 200 and deleted.json()["deleted"] is True
    assert client.get(f"/api/me/works/{work_id}").status_code == 404
    assert client.delete(f"/api/me/works/{work_id}").status_code == 404


# --------------------------------------------------------------------------- T8-F4 快照与超预期判定


def test_baseline_snapshots_thresholds_and_unknown_history(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn, "me_baseline")
    client.post("/api/me/bind", json={"account_id": account_id})

    # 20 条其他作品，每条互动量 1000（digg=1000）→ 个人基线中位数 1000
    for i in range(20):
        conn.execute(
            """
            INSERT INTO my_works (account_id, platform_work_id, title, publish_time, digg_count, comment_count, collect_count, share_count)
            VALUES (%s, %s, %s, %s, 1000, 0, 0, 0)
            """,
            (account_id, f"base_{i:02d}", f"基线作品{i}", NOW - timedelta(days=30 + i)),
        )

    # 目标作品 M（初始当前互动量 100 → 0.1 → below）
    created = client.post(
        "/api/me/works",
        json={"platform_work_id": "target_1", "title": "目标作品", "publish_time": "2026-12-20 10:00:00", "digg_count": 100},
    )
    assert created.status_code == 201, created.text
    work_id = created.json()["id"]
    assert created.json()["baseline"]["state"] == "below" and created.json()["baseline"]["ratio"] == 0.1
    assert created.json()["baseline"]["sample_size"] == 20 and created.json()["baseline"]["median_engagement"] == 1000

    # 24h 快照 1500 → ratio 1.5 → above
    snap = client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "24h", "digg_count": 1500, "play_count": 5000})
    assert snap.status_code == 201, snap.text
    assert snap.json()["snapshot"]["engagement"] == 1500
    assert snap.json()["baseline"]["ratio"] == 1.5 and snap.json()["baseline"]["state"] == "above"
    # 1490 → 1.49 → on_track
    s2 = client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "24h", "digg_count": 1490})
    assert s2.json()["baseline"]["ratio"] == 1.49 and s2.json()["baseline"]["state"] == "on_track"
    # 690 → 0.69 → below；700 → 0.7 → on_track
    s3 = client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "24h", "digg_count": 690})
    assert s3.json()["baseline"]["ratio"] == 0.69 and s3.json()["baseline"]["state"] == "below"
    s4 = client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "24h", "digg_count": 700})
    assert s4.json()["baseline"]["ratio"] == 0.7 and s4.json()["baseline"]["state"] == "on_track"
    # 同 stage 重复提交替换原快照（不新增行）
    assert conn.execute("SELECT count(*) FROM my_work_snapshots WHERE my_work_id = %s AND stage = '24h'", (work_id,)).fetchone()[0] == 1

    # 2h 快照 + 手动/导入快照
    two_h = client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "2h", "digg_count": 500, "comment_count": 0, "collect_count": 0, "share_count": 0})
    assert two_h.status_code == 201 and two_h.json()["baseline"]["state"] == "on_track"  # 500/1000=0.5 → below？0.5<0.7 → below
    manual = client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "manual", "captured_at": "2026-12-21T10:00:00+08:00", "digg_count": 800})
    assert manual.status_code == 201 and manual.json()["snapshot"]["stage"] == "manual"

    detail = client.get(f"/api/me/works/{work_id}").json()
    assert detail["baseline_state"] == "on_track" and detail["baseline_ratio"] == 0.7
    timeline = {item["stage"]: item for item in detail["timeline"]}
    assert timeline["24h"]["recorded"] is True and timeline["24h"]["ratio"] == 0.7 and timeline["24h"]["state"] == "on_track"
    assert timeline["2h"]["recorded"] is True and timeline["2h"]["ratio"] == 0.5
    assert timeline["72h"]["recorded"] is False and timeline["72h"]["state"] == "unknown" and timeline["72h"]["state_label"] == "未记录"
    assert len(detail["snapshots"]) == 3

    # 手动重算 API
    recomputed = client.post(f"/api/me/works/{work_id}/baseline/recompute").json()
    assert recomputed["state"] == "on_track" and recomputed["ratio"] == 0.7 and recomputed["sample_size"] == 20

    # 快照错误：非法 stage / 无指标 / 非法数值 / 不存在作品
    assert client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "1h", "digg_count": 1}).status_code == 422
    assert client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "24h"}).status_code == 400
    assert client.post(f"/api/me/works/{work_id}/snapshots", json={"stage": "24h", "digg_count": "abc"}).status_code == 400
    assert client.post(f"/api/me/works/{uuid.uuid4()}/snapshots", json={"stage": "24h", "digg_count": 1}).status_code == 404
    assert client.post(f"/api/me/works/{uuid.uuid4()}/baseline/recompute").status_code == 404

    # 历史不足 20 条：新账号仅 5 条（1 目标 + 4 其他）→ unknown + 提示「历史样本不足」，快照后仍 unknown
    account_b = _insert_account(conn, "me_small")
    client.post("/api/me/bind", json={"account_id": account_b})
    for i in range(4):
        conn.execute(
            "INSERT INTO my_works (account_id, platform_work_id, title, digg_count) VALUES (%s, %s, %s, 1000)",
            (account_b, f"small_{i}", f"小样本{i}"),
        )
    small = client.post("/api/me/works", json={"platform_work_id": "small_target", "title": "小样本目标", "digg_count": 500}).json()
    assert small["baseline_state"] == "unknown" and small["baseline_ratio"] is None
    assert "历史样本不足" in small["baseline"]["hint"] and small["baseline"]["sample_size"] == 4
    assert small["baseline_state_label"] == "样本不足"
    snap_small = client.post(f"/api/me/works/{small['id']}/snapshots", json={"stage": "24h", "digg_count": 5000}).json()
    assert snap_small["baseline"]["state"] == "unknown" and snap_small["baseline"]["ratio"] is None
    small_detail = client.get(f"/api/me/works/{small['id']}").json()
    timeline_small = {item["stage"]: item for item in small_detail["timeline"]}
    assert timeline_small["24h"]["recorded"] is True and timeline_small["24h"]["state"] == "unknown" and timeline_small["24h"]["ratio"] is None
    # 列表按 baseline_state 筛选（账号 B 共 5 条，均因样本不足为 unknown）
    listed = client.get("/api/me/works", params={"baseline_state": "unknown"}).json()
    assert listed["total"] == 5 and any(item["id"] == small["id"] for item in listed["items"])
    assert all(item["baseline_state"] == "unknown" for item in listed["items"])
    assert client.get("/api/me/works", params={"baseline_state": "bad"}).status_code == 400


# --------------------------------------------------------------------------- T8-F3 对标分位对比


def test_benchmark_percentiles_pool_exclusions_and_insufficient_sample(conn, test_dsn):
    client = _client(test_dsn)
    track_t = _insert_track(conn, "家装改造")
    me_account = _insert_account(conn, "me_bench", role="me", track_id=track_t, followers=10000)
    client.post("/api/me/bind", json={"account_id": me_account})

    # 同赛道 30 条对标作品：digg = 100..3000（步长 100），同一对标账号粉丝 10000 → IR = 0.01..0.30
    peer_account = _insert_account(conn, "peer_bench", role="benchmark", track_id=track_t, followers=10000)
    for i in range(1, 31):
        _insert_peer_work(conn, peer_account, f"peer_{i:02d}", digg=i * 100, publish_time=NOW - timedelta(days=10 + i % 5))
    # 应被排除的数据：me 账号自己的 works、dropped 账号、超 90 天、其他赛道
    _insert_peer_work(conn, me_account, "me_own_work", digg=999999, publish_time=NOW - timedelta(days=2))
    dropped_account = _insert_account(conn, "dropped_bench", role="dropped", track_id=track_t, followers=5000)
    _insert_peer_work(conn, dropped_account, "dropped_work", digg=888888, publish_time=NOW - timedelta(days=2))
    _insert_peer_work(conn, peer_account, "old_peer", digg=777777, publish_time=NOW - timedelta(days=120))
    other_track = _insert_track(conn, "美食探店")
    other_account = _insert_account(conn, "other_bench", role="benchmark", track_id=other_track, followers=5000)
    _insert_peer_work(conn, other_account, "other_track_work", digg=666666, publish_time=NOW - timedelta(days=2))

    my_work = client.post(
        "/api/me/works",
        json={"platform_work_id": "bench_target", "title": "我的对标测试作品", "play_count": 50000, "digg_count": 1100, "comment_count": 200, "collect_count": 200, "share_count": 100},
    ).json()
    work_id = my_work["id"]
    # 我的互动量 E = 1100+200+200+100 = 1600；IR = 1600 / max(10000,1000) = 0.16

    bench = client.get(f"/api/me/works/{work_id}/benchmark")
    assert bench.status_code == 200, bench.text
    body = bench.json()
    assert body["my"]["engagement"] == 1600 and body["my"]["interaction_rate"] == 0.16
    assert body["my"]["followers"] == 10000 and body["my"]["ir_follower_floor"] == 1000
    pool = body["pool"]
    assert pool["scope"] == "track" and pool["track_id"] == track_t and pool["track_name"] == "家装改造"
    assert pool["sample_size"] == 30 and pool["sufficient"] is True and pool["min_sample"] == 30 and pool["window_days"] == 90
    assert pool["excluded_roles"] == ["me", "dropped"] and pool["insufficient_hint"] is None
    assert pool["median_engagement"] == 1550.0 and pool["median_interaction_rate"] == 0.155
    # 池 [100..3000]：1600 严格小于 15 个 + 等于 1 个 → (15+0.5)/30*100 = 51.67
    assert body["engagement"] == {"value": 1600.0, "percentile": 51.67, "median": 1550.0, "above_median": True, "sufficient": True}
    assert body["interaction_rate"]["percentile"] == 51.67 and body["interaction_rate"]["above_median"] is True
    assert body["definitions"]["pool"].startswith("同赛道对标池")
    assert "近 90 天" in body["definitions"]["window"] and "30" in body["definitions"]["sample"]

    # 口径说明接口（/api/metrics/definitions）包含对标池与基线判定定义
    definitions = client.get("/api/metrics/definitions").json()
    assert definitions["benchmark_pool"]["min_sample"] == 30 and "role=me" in definitions["benchmark_pool"]["pool"]
    assert definitions["my_work_review"]["thresholds"]["above"] == "≥ 1.5"

    # 换到无同赛道对标数据的赛道 → 样本不足（不给分位/中位数结论）
    empty_track = _insert_track(conn, "空赛道")
    conn.execute("UPDATE accounts SET track_id = %s WHERE id = %s", (empty_track, me_account))
    insufficient = client.get(f"/api/me/works/{work_id}/benchmark").json()
    assert insufficient["pool"]["scope"] == "track" and insufficient["pool"]["track_name"] == "空赛道"
    assert insufficient["pool"]["sample_size"] == 0 and insufficient["pool"]["sufficient"] is False
    assert insufficient["engagement"]["percentile"] is None and insufficient["engagement"]["median"] is None
    assert insufficient["engagement"]["sufficient"] is False
    assert insufficient["pool"]["insufficient_hint"] and "样本不足" in insufficient["pool"]["insufficient_hint"]
    assert insufficient["pool"]["median_engagement"] is None

    # 我的账号未关联赛道 → 全平台池（包含所有非 me/dropped 近 90 天作品，样本足够）
    conn.execute("UPDATE accounts SET track_id = NULL WHERE id = %s", (me_account,))
    platform_pool = client.get(f"/api/me/works/{work_id}/benchmark").json()
    assert platform_pool["pool"]["scope"] == "platform" and "全平台" in platform_pool["pool"]["name"]
    # 30 同赛道 + 1 其他赛道 = 31（排除 me 999999 / dropped 888888 / 超 90 天 777777）
    assert platform_pool["pool"]["sample_size"] == 31 and platform_pool["pool"]["sufficient"] is True
    assert platform_pool["engagement"]["percentile"] is not None

    # 不存在的作品 / 非法 UUID
    assert client.get(f"/api/me/works/{uuid.uuid4()}/benchmark").status_code == 404
    assert client.get("/api/me/works/bad-uuid/benchmark").status_code == 404


# --------------------------------------------------------------------------- T8-F5 评论回流（复用 T6）


def test_my_work_comment_backflow_reuses_t6_pipeline(conn, test_dsn):
    client = _client(test_dsn)
    account_id = _insert_account(conn, "me_comment", sec_uid="me_comment_sec")
    client.post("/api/me/bind", json={"account_id": account_id})
    created = client.post(
        "/api/me/works",
        json={"platform_work_id": "my_comment_work_1", "title": "我的评论回流作品", "digg_count": 1000, "publish_time": "2026-12-20 10:00:00"},
    )
    assert created.status_code == 201, created.text
    work = created.json()
    linked_work_id = work["work_id"]
    assert linked_work_id and conn.execute("SELECT platform_work_id FROM works WHERE id = %s", (linked_work_id,)).fetchone()[0] == "my_comment_work_1"
    assert work["baseline_state"] == "unknown"

    # 复用 T6 评论采集接口：对我的我的作品关联的 works 行手动入队（不受 BI 条件限制）
    sync = client.post(f"/api/works/{linked_work_id}/comments/sync")
    assert sync.status_code == 202, sync.text
    job = conn.execute("SELECT job_type, target_id, dedupe_key FROM collection_jobs WHERE id = %s", (sync.json()["job_id"],)).fetchone()
    assert job == ("comment_sync", linked_work_id, f"comment_sync:{linked_work_id}")

    # 模拟 worker 采集 + 聚类（与对标作品同一套流水线）
    class FakeAdapter:
        name = "fake-my-comment"

        def fetch_comments(self, work_id, *, cursor=None, count=50):
            return Page(
                items=[
                    CommentItem(platform="douyin", comment_id="my_c1", work_id=work_id, text="求同款清单链接", author_name="观众甲", digg_count=60, reply_count=0, created_at=NOW),
                    CommentItem(platform="douyin", comment_id="my_c2", work_id=work_id, text="这个思路很实用，学到了", author_name="观众乙", digg_count=10, reply_count=0, created_at=NOW),
                    CommentItem(platform="douyin", comment_id="my_c3", work_id=work_id, text="求 10 平米卧室改造教程", author_name="观众丙", digg_count=5, reply_count=0, created_at=NOW),
                ],
                next_cursor=None,
                has_more=False,
            )

        def fetch_comment_replies(self, work_id, comment_id, *, cursor=None, count=20):
            return Page(items=[], next_cursor=None, has_more=False)

    settings = Settings(database_url=test_dsn, comment_replies_enabled=False, comment_high_like_threshold=50)
    job_row = queue.JobRow(
        id=str(uuid.uuid4()), job_type=queue.JOB_COMMENT_SYNC, target_type="work", target_id=linked_work_id,
        dedupe_key=None, priority=6, status="running", attempts=1, max_attempts=3, scheduled_for=None,
        started_at=NOW, finished_at=None, last_error=None, payload={}, adapter=None,
    )
    comment_service.run_comment_sync(conn, job_row, adapter=FakeAdapter(), settings=settings, now=NOW)
    cluster = client.post(f"/api/works/{linked_work_id}/comments/cluster")
    assert cluster.status_code == 202
    cluster_row = queue.JobRow(
        id=str(uuid.uuid4()), job_type=queue.JOB_COMMENT_CLUSTER, target_type="work", target_id=linked_work_id,
        dedupe_key=None, priority=7, status="running", attempts=1, max_attempts=3, scheduled_for=None,
        started_at=NOW, finished_at=None, last_error=None, payload={}, adapter=None,
    )
    clustering.run_comment_cluster(conn, cluster_row, settings=settings, now=NOW)

    insights = client.get(f"/api/works/{linked_work_id}/comments/insights")
    assert insights.status_code == 200, insights.text
    data = insights.json()
    assert data["status"] == "done" and data["cluster_status"] == "done"
    assert data["counts"]["total"] == 3 and data["counts"]["effective_total"] == 3
    assert len(data["clusters"]) >= 1 and abs(sum(c["ratio"] for c in data["clusters"]) - 1.0) <= 0.0001
    assert len(data["demands"]) >= 1  # 「求同款清单链接」「求教程」is_demand=true → 需求条目
    assert data["metrics"]["demand_density"] == round(2 / 3, 4)
    # 主评论 3 条，其中 60 赞 ≥ 1000×5%=50 → 仅 my_c1 为神评；作品 1000 赞由 works 行提供
    assert [c["platform_comment_id"] for c in data["top_comments"]] == ["my_c1"]
    # 需求条目转灵感卡（与其他评论来源同一套追溯）
    demand = data["demands"][0]
    card = client.post(
        "/api/inspirations",
        json={"source_type": "comment", "source_id": demand["representative_comment_id"], "insight_type": "demand", "excerpt": demand["demand_text"]},
    )
    assert card.status_code == 201 and card.json()["source_type"] == "comment"
    # 评论列表接口可用（同一套规则）
    listed = client.get(f"/api/works/{linked_work_id}/comments").json()
    assert listed["total"] == 3 and listed["items"][0]["platform_comment_id"] == "my_c1"
    assert client.get(f"/api/works/{uuid.uuid4()}/comments/insights").status_code == 404
