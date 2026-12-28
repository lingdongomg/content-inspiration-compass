"""T1-F5 手动与 CSV/Excel 导入通道集成测试（真实 PostgreSQL tracklens_test + TestClient）。"""

from __future__ import annotations

import csv
import io
import time
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _client(test_dsn: str) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING")))


def _csv_bytes(header: list[str], rows: list[list[object]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue().encode("utf-8")


def _upload(client: TestClient, kind: str, filename: str, data: bytes, content_type: str = "text/csv"):
    return client.post(f"/api/imports/{kind}", files={"file": (filename, data, content_type)})


# --------------------------------------------------------------------------- 模板


def test_import_templates_metadata_and_download(conn, test_dsn):
    client = _client(test_dsn)
    meta = client.get("/api/imports/templates")
    assert meta.status_code == 200
    body = meta.json()
    assert [t["kind"] for t in body["templates"]] == ["accounts", "works", "comments"]
    assert body["supported_formats"] == [".csv", ".xlsx"]
    assert body["max_rows"] == 5000 and body["max_file_mb"] == 5
    accounts_meta = body["templates"][0]
    assert accounts_meta["filename"] == "tracklens_accounts_template.csv"
    assert [c["name"] for c in accounts_meta["columns"] if c["required"]] == ["platform_uid", "nickname"]
    assert accounts_meta["notes"]

    download = client.get("/api/imports/templates/accounts")
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("text/csv")
    assert "tracklens_accounts_template.csv" in download.headers["content-disposition"]
    assert download.content.startswith(b"\xef\xbb\xbf")
    text = download.content.decode("utf-8-sig")
    lines = text.strip().split("\n")
    assert len(lines) == 2 and lines[0].startswith("platform_uid,nickname") and "复古大教官" in lines[1]

    assert client.get("/api/imports/templates/unknown").status_code == 404
    unknown_kind = _upload(client, "unknown", "x.csv", b"a\n1\n")
    assert unknown_kind.status_code == 404 and unknown_kind.json()["error"]["code"] == "NOT_FOUND"


# --------------------------------------------------------------------------- 账号导入


def test_accounts_import_200_rows_reimport_and_source_marking(conn, test_dsn):
    client = _client(test_dsn)
    # 已存在的 collector 账号（role=me，带赛道），用于验证保留原 source / role / track
    track_id = conn.execute("INSERT INTO tracks (name) VALUES ('已有赛道') RETURNING id::text").fetchone()[0]
    conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, track_id, source)
        VALUES ('douyin', 'existing_me', '原昵称', 999, 'me', %s, 'collector')
        """,
        (track_id,),
    )

    header = ["platform_uid", "nickname", "followers", "total_likes", "works_count", "role", "track", "note"]
    rows: list[list[object]] = []
    for i in range(200):
        rows.append([f"import_u{i:03d}", f"导入账号{i}", 1000 + i, 5000 + i, i % 10, "", "家装改造" if i % 2 == 0 else "美食探店", f"备注{i}" if i % 3 == 0 else ""])
    started = time.perf_counter()
    resp = _upload(client, "accounts", "accounts.csv", _csv_bytes(header, rows))
    elapsed = time.perf_counter() - started
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "accounts" and body["total_rows"] == 200
    assert body["created"] == 200 and body["updated"] == 0 and body["imported"] == 200
    assert body["source"] == "import"
    assert sorted(body.get("tracks_created", [])) == ["家装改造", "美食探店"]
    assert elapsed <= 5.0, f"200 行导入耗时 {elapsed:.2f}s 超过 5s"

    assert conn.execute("SELECT count(*) FROM accounts WHERE platform_uid LIKE 'import_u%'").fetchone()[0] == 200
    sample = conn.execute(
        "SELECT nickname, followers, total_likes, works_count, role, source, track_id::text, build_status FROM accounts WHERE platform_uid = 'import_u001'"
    ).fetchone()
    assert sample[0] == "导入账号1" and sample[1] == 1001 and sample[2] == 5001 and sample[3] == 1
    assert sample[4] == "benchmark" and sample[5] == "import" and sample[6] is not None and sample[7] == "ready"
    assert conn.execute("SELECT count(*) FROM tracks WHERE name IN ('家装改造', '美食探店')").fetchone()[0] == 2
    # 列表接口返回 source 标记
    listed = client.get("/api/accounts", params={"q": "导入账号1", "page_size": 50}).json()
    assert listed["total"] >= 1 and all(item["source"] == "import" for item in listed["items"])

    # 重复导入同一批（首行粉丝数更新、昵称变更）→ 不新增行，数值更新
    rows2 = [list(r) for r in rows]
    rows2[0][1] = "改名后的账号0"
    rows2[0][2] = 8888
    resp2 = _upload(client, "accounts", "accounts.csv", _csv_bytes(header, rows2))
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert body2["created"] == 0 and body2["updated"] == 200 and "tracks_created" not in body2
    assert conn.execute("SELECT count(*) FROM accounts WHERE platform_uid LIKE 'import_u%'").fetchone()[0] == 200
    changed = conn.execute("SELECT nickname, followers, source FROM accounts WHERE platform_uid = 'import_u000'").fetchone()
    assert changed == ("改名后的账号0", 8888, "import")

    # 导入已有 collector 账号：role/track 留空不覆盖原值，source 保持 collector
    overwrite = _upload(
        client,
        "accounts",
        "one.csv",
        _csv_bytes(header, [["existing_me", "新昵称", "1200", "", "", "", "", ""]]),
    )
    assert overwrite.status_code == 200, overwrite.text
    assert overwrite.json()["created"] == 0 and overwrite.json()["updated"] == 1
    existing = conn.execute("SELECT nickname, followers, role, track_id::text, source FROM accounts WHERE platform_uid = 'existing_me'").fetchone()
    assert existing == ("新昵称", 1200, "me", track_id, "collector")
    listed_existing = client.get("/api/accounts", params={"q": "新昵称"}).json()
    assert listed_existing["items"][0]["source"] == "collector"


# --------------------------------------------------------------------------- 作品导入


def test_works_import_validation_errors_rollback_and_idempotency(conn, test_dsn):
    client = _client(test_dsn)
    conn.execute(
        "INSERT INTO accounts (platform, platform_uid, nickname, source) VALUES ('douyin', 'acc_1', '作者一', 'import')"
    )
    header = [
        "platform_work_id", "account_platform_uid", "title", "description", "hashtags", "work_type",
        "duration_sec", "publish_time", "digg", "comment_count", "collect_count", "share_count",
        "play_count", "share_url",
    ]
    valid_rows = [
        ["w1", "acc_1", "标题一", "文案,带逗号与#话题", "#家装, 装修避坑 家装", "video", "45", "2026-12-20 19:30:00", "1200", "80", "300", "40", "", "https://www.douyin.com/video/w1"],
        ["w2", "acc_1", "标题二", "", "", "image", "", "2026-12-21", "10", "", "", "", "5000", ""],
    ]
    resp = _upload(client, "works", "works.csv", _csv_bytes(header, valid_rows))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 2 and body["updated"] == 0 and body["total_rows"] == 2

    row = conn.execute(
        """
        SELECT account_id::text, title, description, hashtags, work_type, duration_sec, publish_time, digg,
               comment_count, collect_count, share_count, play_count, share_url, source, metrics_computed_at
        FROM works WHERE platform_work_id = 'w1'
        """
    ).fetchone()
    assert row[0] and row[1] == "标题一" and row[2] == "文案,带逗号与#话题"
    assert row[3] == ["家装", "装修避坑"] and row[4] == "video" and row[5] == 45
    assert row[6] == datetime(2026, 12, 20, 11, 30, tzinfo=timezone.utc)
    assert row[7] == 1200 and row[8] == 80 and row[9] == 300 and row[10] == 40 and row[11] is None
    assert row[12] == "https://www.douyin.com/video/w1" and row[13] == "import" and row[14] is None
    row2 = conn.execute("SELECT work_type, publish_time, play_count, digg, source FROM works WHERE platform_work_id = 'w2'").fetchone()
    assert row2[0] == "image" and row2[1] == datetime(2026, 12, 20, 16, 0, tzinfo=timezone.utc)
    assert row2[2] == 5000 and row2[3] == 10 and row2[4] == "import"

    # 重复导入：不新增行，更新提供的字段；留空字段不覆盖旧值
    updated_rows = [
        ["w1", "acc_1", "", "", "", "", "", "", "1500", "", "", "", "", ""],
        ["w2", "acc_1", "标题二改", "", "", "", "", "", "", "", "", "", "", ""],
    ]
    again = _upload(client, "works", "works.csv", _csv_bytes(header, updated_rows))
    assert again.status_code == 200, again.text
    assert again.json()["created"] == 0 and again.json()["updated"] == 2
    assert conn.execute("SELECT count(*) FROM works").fetchone()[0] == 2
    kept = conn.execute("SELECT title, digg, work_type, hashtags, source FROM works WHERE platform_work_id = 'w1'").fetchone()
    assert kept == ("标题一", 1500, "video", ["家装", "装修避坑"], "import")

    # 三类错误（缺必填 / 类型错 / 未知账号 / 文件内重复）→ 整批拒绝 + 行级错误，不写入任何行
    def _expect_reject(rows: list[list[object]], expect_field: str, expect_row: int, expect_text: str, header_override=None):
        r = _upload(client, "works", "bad.csv", _csv_bytes(header_override or header, rows))
        assert r.status_code == 422, r.text
        payload = r.json()
        assert payload["error"]["code"] == "IMPORT_VALIDATION_FAILED"
        details = payload["error"]["details"]
        assert details["kind"] == "works" and details["error_count"] >= 1
        matched = [e for e in details["errors"] if e["row"] == expect_row and e["field"] == expect_field]
        assert matched, details["errors"]
        assert expect_text in matched[0]["message"]
        return details

    # 缺必填（第 2 行 platform_work_id 为空）且同批含一条合法新行 w_valid → 失败后 w_valid 不入库
    _expect_reject(
        [
            ["", "acc_1", "无ID", "", "", "", "", "", "", "", "", "", "", ""],
            ["w_valid", "acc_1", "本应被拒绝", "", "", "", "", "", "", "", "", "", "", ""],
        ],
        "platform_work_id", 2, "不能为空",
    )
    # 类型错（digg 不是整数）
    _expect_reject(
        [["w_valid", "acc_1", "x", "", "", "", "", "", "一万", "", "", "", "", ""]],
        "digg", 2, "必须是整数",
    )
    # 未知作者账号
    _expect_reject(
        [["w_valid", "no_such_account", "x", "", "", "", "", "", "", "", "", "", "", ""]],
        "account_platform_uid", 2, "作者账号不存在",
    )
    # 文件内重复 platform_work_id
    details = _expect_reject(
        [
            ["w3", "acc_1", "第一次", "", "", "", "", "", "", "", "", "", "", ""],
            ["w3", "acc_1", "第二次", "", "", "", "", "", "", "", "", "", "", ""],
        ],
        "platform_work_id", 3, "文件内重复",
    )
    assert details["error_count"] == 1 and "第 2 行" in details["errors"][0]["message"]
    # 表头缺少必填列
    _expect_reject([["w9", "x", "", "", "", "", "", "", "", "", "", "", ""]], "account_platform_uid", 1, "缺少必填列", header_override=header[0:1] + header[2:])

    # 整批拒绝后：库中仍为原来的 2 条，w_valid / w3 均不存在
    assert conn.execute("SELECT count(*) FROM works").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM works WHERE platform_work_id IN ('w_valid', 'w3')").fetchone()[0] == 0


# --------------------------------------------------------------------------- 评论导入


def test_comments_import_replies_upsert_and_errors(conn, test_dsn):
    client = _client(test_dsn)
    account_id = conn.execute(
        "INSERT INTO accounts (platform, platform_uid, nickname) VALUES ('douyin', 'c_acc', '作者') RETURNING id::text"
    ).fetchone()[0]
    work_ids = {}
    for pid in ("cw1", "cw2"):
        work_ids[pid] = conn.execute(
            "INSERT INTO works (platform, platform_work_id, account_id) VALUES ('douyin', %s, %s) RETURNING id::text",
            (pid, account_id),
        ).fetchone()[0]

    header = [
        "work_platform_work_id", "platform_comment_id", "content", "parent_platform_comment_id",
        "author_name", "digg_count", "reply_count", "ip_location", "publish_time", "is_author_reply",
    ]
    rows = [
        ["cw1", "c1", "求一份完整报价清单", "", "装修小白", "1860", "12", "上海", "2026-12-21 09:15:00", ""],
        ["cw1", "c2", "同求，最好带品牌", "c1", "另一个网友", "300", "1", "北京", "2026-12-21 10:00", "否"],
        ["cw1", "c3", "作者回复：清单在置顶", "c1", "作者本人", "260", "", "", "2026/12/21 10:30:00", "是"],
        ["cw2", "c1", "第二个作品下的同名评论ID", "", "路人", "5", "", "", "", "0"],
    ]
    resp = _upload(client, "comments", "comments.csv", _csv_bytes(header, rows))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["created"] == 4 and body["updated"] == 0 and body["total_rows"] == 4
    assert conn.execute("SELECT count(*) FROM comments").fetchone()[0] == 4

    main = conn.execute(
        """
        SELECT work_id::text, parent_id, author_name, content, digg_count, reply_count, ip_location,
               publish_time, is_author_reply, source
        FROM comments WHERE work_id = %s AND platform_comment_id = 'c1'
        """,
        (work_ids["cw1"],),
    ).fetchone()
    assert main[0] == work_ids["cw1"] and main[1] is None and main[2] == "装修小白" and main[3] == "求一份完整报价清单"
    assert main[4] == 1860 and main[5] == 12 and main[6] == "上海"
    assert main[7] == datetime(2026, 12, 21, 1, 15, tzinfo=timezone.utc)
    assert main[8] is False and main[9] == "import"
    reply = conn.execute(
        "SELECT parent_id, is_author_reply, publish_time FROM comments WHERE work_id = %s AND platform_comment_id = 'c3'",
        (work_ids["cw1"],),
    ).fetchone()
    assert reply[0] == "c1" and reply[1] is True and reply[2] == datetime(2026, 12, 21, 2, 30, tzinfo=timezone.utc)
    second_work_c1 = conn.execute(
        "SELECT parent_id, is_author_reply FROM comments WHERE work_id = %s AND platform_comment_id = 'c1'",
        (work_ids["cw2"],),
    ).fetchone()
    assert second_work_c1 == (None, False)
    assert conn.execute("SELECT count(*) FROM comments WHERE work_id = %s", (work_ids["cw1"],)).fetchone()[0] == 3

    # 重复导入：更新内容；digg 留空保留原值；source 保持 import
    update = _upload(
        client,
        "comments",
        "comments.csv",
        _csv_bytes(
            header,
            [["cw1", "c1", "清单已更新：求报价单模板", "", "", "", "", "", "", ""]],
        ),
    )
    assert update.status_code == 200, update.text
    assert update.json()["created"] == 0 and update.json()["updated"] == 1
    assert conn.execute("SELECT count(*) FROM comments").fetchone()[0] == 4
    changed = conn.execute(
        "SELECT content, digg_count, author_name, source FROM comments WHERE work_id = %s AND platform_comment_id = 'c1'",
        (work_ids["cw1"],),
    ).fetchone()
    assert changed == ("清单已更新：求报价单模板", 1860, "装修小白", "import")

    # 错误：父评论 ID 等于自身、所属作品不存在、文件内重复
    bad_parent = _upload(
        client,
        "comments",
        "bad.csv",
        _csv_bytes(header, [["cw1", "c9", "x", "c9", "", "", "", "", "", ""]]),
    )
    assert bad_parent.status_code == 422
    err = bad_parent.json()["error"]["details"]["errors"][0]
    assert err["row"] == 2 and err["field"] == "parent_platform_comment_id" and "不能等于自身" in err["message"]

    missing_work = _upload(
        client,
        "comments",
        "bad.csv",
        _csv_bytes(header, [["no_such_work", "c9", "x", "", "", "", "", "", "", ""]]),
    )
    assert missing_work.status_code == 422
    err = missing_work.json()["error"]["details"]["errors"][0]
    assert err["row"] == 2 and err["field"] == "work_platform_work_id" and "所属作品不存在" in err["message"]

    dup = _upload(
        client,
        "comments",
        "bad.csv",
        _csv_bytes(
            header,
            [
                ["cw1", "dup1", "第一条", "", "", "", "", "", "", ""],
                ["cw1", "dup1", "第二条", "", "", "", "", "", "", ""],
            ],
        ),
    )
    assert dup.status_code == 422
    err = dup.json()["error"]["details"]["errors"][0]
    assert err["row"] == 3 and err["field"] == "work_platform_work_id" and "文件内重复" in err["message"]
    assert conn.execute("SELECT count(*) FROM comments").fetchone()[0] == 4
    assert conn.execute("SELECT count(*) FROM comments WHERE platform_comment_id = 'dup1'").fetchone()[0] == 0


# --------------------------------------------------------------------------- XLSX 与文件级错误


def test_xlsx_import_and_file_level_errors(conn, test_dsn):
    from openpyxl import Workbook

    client = _client(test_dsn)
    wb = Workbook()
    ws = wb.active
    ws.append(["sec_uid", "昵称", "粉丝数", "角色", "赛道"])  # 别名表头
    ws.append(["xlsx_u1", "表格账号1", 3200, "", "表格赛道"])
    ws.append(["xlsx_u2", "表格账号2", None, "observe", ""])
    buffer = io.BytesIO()
    wb.save(buffer)
    resp = _upload(
        client,
        "accounts",
        "accounts.xlsx",
        buffer.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["created"] == 2 and "表格赛道" in resp.json().get("tracks_created", [])
    row = conn.execute("SELECT nickname, followers, role, source FROM accounts WHERE platform_uid = 'xlsx_u2'").fetchone()
    assert row == ("表格账号2", None, "observe", "import")

    # 不支持扩展名
    bad_ext = _upload(client, "accounts", "legacy.xls", b"whatever")
    assert bad_ext.status_code == 400 and bad_ext.json()["error"]["code"] == "IMPORT_FILE_INVALID"
    assert "仅支持" in bad_ext.json()["error"]["message"]
    # 空文件
    empty = _upload(client, "accounts", "empty.csv", b"")
    assert empty.status_code == 400 and empty.json()["error"]["code"] == "IMPORT_FILE_INVALID"
    # 只有表头没有数据行
    header_only = _upload(client, "accounts", "h.csv", "platform_uid,nickname\n".encode("utf-8"))
    assert header_only.status_code == 400 and "没有数据行" in header_only.json()["error"]["message"]
    # 超过行数上限
    many_rows = [[f"u{i}", f"n{i}"] for i in range(5001)]
    too_many = _upload(client, "accounts", "many.csv", _csv_bytes(["platform_uid", "nickname"], many_rows))
    assert too_many.status_code == 400 and "超过上限" in too_many.json()["error"]["message"]
    assert conn.execute("SELECT count(*) FROM accounts").fetchone()[0] == 2
