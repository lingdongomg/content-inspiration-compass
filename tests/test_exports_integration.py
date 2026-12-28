"""T9-F2 单元/集成测试：导出公共层（CSV/XLSX、公式注入防护、分页收集）与 7 类列表导出接口。"""

from __future__ import annotations

import csv
import io
import uuid

from fastapi.testclient import TestClient

from app.config import Settings
from app.exports import collect_pages, to_csv_bytes, to_xlsx_bytes
from app.main import create_app


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


# --------------------------------------------------------------------------- 单元


def test_csv_and_xlsx_bytes_guard_formulas_and_types():
    headers = ["名称", "数值", "布尔", "列表", "空"]
    rows = [["=SUM(A1:A2)", 12.5, True, ["a", "b"], None], ["+cmd|' /C calc'!A0", 3, False, [], "普通"]]
    csv_raw = to_csv_bytes(headers, rows)
    assert csv_raw.startswith(b"\xef\xbb\xbf")
    parsed = list(csv.reader(io.StringIO(csv_raw.decode("utf-8-sig"))))
    assert parsed[0] == headers
    assert parsed[1][0] == "'=SUM(A1:A2)"  # 公式注入防护
    assert parsed[1][2] == "是" and parsed[1][3] == "a；b" and parsed[1][4] == ""
    assert parsed[2][0].startswith("'+") and parsed[2][1] == "3" and parsed[2][2] == "否"

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(to_xlsx_bytes(headers, rows)), read_only=True)
    sheet = wb.active
    values = list(sheet.iter_rows(values_only=True))
    wb.close()
    assert values[0] == tuple(headers)
    assert values[1][0] == "'=SUM(A1:A2)" and values[1][2] is True and values[1][3] == "a；b"
    assert values[2][0].startswith("'+")


def test_collect_pages_iterates_until_done_and_caps_rows():
    pages = {1: {"items": [1, 2], "pages": 3}, 2: {"items": [3, 4], "pages": 3}, 3: {"items": [5], "pages": 3}}
    calls: list[int] = []

    def fetch(page: int):
        calls.append(page)
        return pages.get(page, {"items": [], "pages": 3})

    assert collect_pages(fetch, page_size=2) == [1, 2, 3, 4, 5]
    assert calls == [1, 2, 3]
    calls.clear()
    assert collect_pages(fetch, page_size=2, max_rows=3) == [1, 2, 3]


# --------------------------------------------------------------------------- 集成（真实 PostgreSQL）


def test_works_inspirations_topics_and_my_works_exports(conn, test_dsn):
    client = _client(test_dsn)
    account_id = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', 'exp_acc', '导出账号', 10000, 'benchmark', 'active', 'ready') RETURNING id::text
        """
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, description, publish_time, digg, comment_count, collect_count, share_count)
        VALUES ('douyin', 'exp_w1', %s, '导出筛选作品A', '文案A', now(), 100, 10, 20, 5)
        """,
        (account_id,),
    )
    conn.execute(
        """
        INSERT INTO works (platform, platform_work_id, account_id, title, description, publish_time, digg)
        VALUES ('douyin', 'exp_w2', %s, '其他作品B', '文案B', now(), 5)
        """,
        (account_id,),
    )

    # 作品库导出：沿用 q 筛选，CSV 列与行数正确；XLSX 可读；非法 format 422
    works_csv = client.get("/api/works/export", params={"q": "导出筛选", "format": "csv"})
    assert works_csv.status_code == 200, works_csv.text
    assert works_csv.headers["x-export-rows"] == "1"
    assert "tracklens-works" in works_csv.headers["content-disposition"]
    text = works_csv.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0][:5] == ["作品ID", "平台作品ID", "标题", "文案", "作者"]
    for col in ("互动量E", "互动率IR", "爆款指数BI", "起飞指数", "来源", "已入灵感"):
        assert col in rows[0]
    assert len(rows) == 2 and rows[1][2] == "导出筛选作品A" and rows[1][6].startswith("20")
    works_xlsx = client.get("/api/works/export", params={"format": "xlsx"})
    assert works_xlsx.status_code == 200 and "spreadsheetml" in works_xlsx.headers["content-type"]
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(works_xlsx.content), read_only=True)
    assert wb.active.max_row == 3  # 表头 + 2 作品
    wb.close()
    assert client.get("/api/works/export", params={"format": "pdf"}).status_code == 422

    # 灵感卡导出：按关键词筛选，含来源对象列
    card = client.post("/api/inspirations", json={"source_type": "manual", "excerpt": "导出专用灵感卡-ABC", "insight_type": "hook", "tags": ["导出"]})
    assert card.status_code == 201
    insp = client.get("/api/inspirations/export", params={"q": "导出专用灵感卡", "format": "csv"})
    assert insp.status_code == 200 and insp.headers["x-export-rows"] == "1"
    insp_rows = list(csv.reader(io.StringIO(insp.content.decode("utf-8-sig"))))
    assert insp_rows[0][:5] == ["灵感ID", "来源类型", "来源ID", "来源链接", "摘录"]
    assert insp_rows[1][1] == "manual" and insp_rows[1][4] == "导出专用灵感卡-ABC"
    assert insp_rows[1][0] == card.json()["id"]
    assert "spreadsheetml" in client.get("/api/inspirations/export", params={"format": "xlsx"}).headers["content-type"]

    # 选题卡导出：按状态筛选
    topic = client.post("/api/topics", json={"title_candidates": ["导出选题候选一", "候选二"], "inspiration_ids": [card.json()["id"]]})
    assert topic.status_code == 201
    topics = client.get("/api/topics/export", params={"status": "backlog", "format": "csv"})
    assert topics.status_code == 200 and topics.headers["x-export-rows"] == "1"
    topic_rows = list(csv.reader(io.StringIO(topics.content.decode("utf-8-sig"))))
    assert topic_rows[0][:6] == ["选题ID", "标题候选", "切入角度", "目标人群", "预期亮点", "状态"]
    assert topic_rows[1][1] == "导出选题候选一；候选二" and topic_rows[1][5] == "待评估" and topic_rows[1][8] == "1"
    assert client.get("/api/topics/export", params={"status": "nope"}).status_code == 400

    # 我的作品导出：绑定我的账号后按归因标签筛选
    client.post("/api/me/bind", json={"account_id": account_id})
    my = client.post(
        "/api/me/works",
        json={"platform_work_id": "exp_my_1", "title": "我的导出作品", "digg_count": 88, "attribution_tags": ["前3秒"]},
    )
    assert my.status_code == 201, my.text
    mine = client.get("/api/me/works/export", params={"attribution_tag": "前3秒", "format": "csv"})
    assert mine.status_code == 200 and mine.headers["x-export-rows"] == "1"
    mine_rows = list(csv.reader(io.StringIO(mine.content.decode("utf-8-sig"))))
    assert mine_rows[0][:4] == ["我的作品ID", "平台作品ID", "标题", "发布时间"]
    for col in ("归因标签", "超预期判定", "基线比值"):
        assert col in mine_rows[0]
    assert mine_rows[1][2] == "我的导出作品" and mine_rows[1][16] == "前3秒"
    assert client.get("/api/me/works/export", params={"attribution_tag": "不存在的标签"}).headers["x-export-rows"] == "0"
    assert client.get("/api/me/works/export", params={"format": "xlsx"}).status_code == 200


def test_hot_board_hot_words_and_trend_board_exports(conn, test_dsn):
    client = _client(test_dsn)
    # 平台热榜导出（空数据也可导出：表头 + 0 行）
    hot = client.get("/api/hot-boards/export", params={"board_type": "trending", "format": "csv"})
    assert hot.status_code == 200 and hot.headers["x-export-rows"] == "0"
    hot_rows = list(csv.reader(io.StringIO(hot.content.decode("utf-8-sig"))))
    assert hot_rows[0] == ["榜单", "批次时间", "排名", "标题", "热度", "分类", "命中关键词", "原文链接"]
    assert client.get("/api/hot-boards/export", params={"board_type": "bad!board"}).status_code == 400

    # 赛道热词导出（无赛道时返回表头）
    words = client.get("/api/hot-words/export", params={"format": "csv"})
    assert words.status_code == 200
    words_rows = list(csv.reader(io.StringIO(words.content.decode("utf-8-sig"))))
    assert words_rows[0][:5] == ["赛道", "周起始", "周结束", "排名", "热词"]

    # 自建榜导出（无数据时返回表头；未知榜单 404）
    board = client.get("/api/trend-boards/rising/export", params={"format": "csv"})
    assert board.status_code == 200 and board.headers["x-export-rows"] == "0"
    board_rows = list(csv.reader(io.StringIO(board.content.decode("utf-8-sig"))))
    assert board_rows[0][:5] == ["排名", "条目类型", "作品标题", "作者", "作者粉丝"]
    assert client.get("/api/trend-boards/not-a-board/export").status_code == 404
    assert client.get("/api/trend-boards/rising/export", params={"format": "xlsx"}).status_code == 200
