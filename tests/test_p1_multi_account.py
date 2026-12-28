"""P1-F8 多账号矩阵测试（真实 PostgreSQL tracklens_test + TestClient）。"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _client(test_dsn: str, **overrides) -> TestClient:
    return TestClient(create_app(Settings(database_url=test_dsn, log_level="WARNING", **overrides)))


def _insert_account(conn, uid: str, *, role: str = "benchmark", followers: int = 1000) -> str:
    row = conn.execute(
        """
        INSERT INTO accounts (platform, platform_uid, nickname, followers, role, status, build_status)
        VALUES ('douyin', %s, %s, %s, %s, 'active', 'ready') RETURNING id::text
        """,
        (uid, f"账号-{uid}", followers, role),
    ).fetchone()
    return str(row[0])


def _create_work(client: TestClient, pid: str, title: str, **extra):
    payload = {"platform_work_id": pid, "title": title, **extra}
    return client.post("/api/me/works", json=payload)


def _csv_bytes(rows: list[list[object]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["作品ID", "标题", "发布时间", "点赞"])
    for row in rows:
        writer.writerow(row)
    return buffer.getvalue().encode("utf-8")


def test_bind_keeps_multiple_me_accounts_and_switches_active(conn, test_dsn):
    client = _client(test_dsn)
    account_a = _insert_account(conn, "matrix_a")
    account_b = _insert_account(conn, "matrix_b")
    account_c = _insert_account(conn, "matrix_c")

    bind_a = client.post("/api/me/bind", json={"account_id": account_a})
    assert bind_a.status_code == 200 and bind_a.json()["active_account_id"] == account_a
    assert bind_a.json()["account"]["is_active"] is True

    # 绑定 B：A 仍为 me，不降级；激活账号变为 B
    bind_b = client.post("/api/me/bind", json={"account_id": account_b})
    assert bind_b.status_code == 200
    body = bind_b.json()
    assert body["account"]["id"] == account_b and body["active_account_id"] == account_b
    roles = dict(conn.execute("SELECT id::text, role FROM accounts WHERE id = ANY(%s::uuid[])", ([account_a, account_b],)).fetchall())
    assert roles == {account_a: "me", account_b: "me"}
    stored = conn.execute("SELECT value #>> '{}' FROM app_settings WHERE key = 'me.active_account_id'").fetchone()
    assert stored is not None and stored[0] == account_b

    listed = client.get("/api/me/accounts").json()
    assert listed["active_account_id"] == account_b and listed["total"] == 2
    assert [item["id"] for item in listed["items"]] == [account_a, account_b]
    assert [item["is_active"] for item in listed["items"]] == [False, True]
    assert all("works_total" in item for item in listed["items"])

    # 切回 A：概览与 is_active 同步变化
    switched = client.post("/api/me/switch", json={"account_id": account_a})
    assert switched.status_code == 200 and switched.json()["account"]["id"] == account_a
    assert switched.json()["active_account_id"] == account_a
    listed = client.get("/api/me/accounts").json()
    assert [item["is_active"] for item in listed["items"]] == [True, False]
    overview = client.get("/api/me/overview").json()
    assert overview["account"]["id"] == account_a and overview["active_account_id"] == account_a
    assert {item["id"] for item in overview["accounts"]} == {account_a, account_b}

    # 切换目标不存在 / 非 me / 非法 UUID → 404
    assert client.post("/api/me/switch", json={"account_id": str(uuid.uuid4())}).status_code == 404
    assert client.post("/api/me/switch", json={"account_id": account_c}).status_code == 404
    assert client.post("/api/me/switch", json={"account_id": "bad-uuid"}).status_code == 404
    assert client.post("/api/me/switch", json={}).status_code == 422


def test_actions_scoped_to_active_account_and_explicit_account_id(conn, test_dsn):
    client = _client(test_dsn)
    account_a = _insert_account(conn, "iso_a")
    account_b = _insert_account(conn, "iso_b")
    outsider = _insert_account(conn, "iso_c", role="benchmark")
    client.post("/api/me/bind", json={"account_id": account_a})
    for index in range(3):
        assert _create_work(client, f"iso_a_000{index}", f"A 作品 {index}").status_code == 201
    client.post("/api/me/bind", json={"account_id": account_b})
    created_b = _create_work(client, "iso_b_0000", "B 作品 0")
    assert created_b.status_code == 201
    work_b = created_b.json()["id"]

    # 激活 B：不传 account_id 只看到 B 的 1 条；显式 A 看到 3 条
    plain = client.get("/api/me/works").json()
    assert plain["total"] == 1 and plain["items"][0]["account_id"] == account_b
    scoped_a = client.get("/api/me/works", params={"account_id": account_a}).json()
    assert scoped_a["total"] == 3 and all(item["account_id"] == account_a for item in scoped_a["items"])
    # 非 me / 不存在 / 非法 account_id → 404
    assert client.get("/api/me/works", params={"account_id": outsider}).status_code == 404
    assert client.get("/api/me/works", params={"account_id": str(uuid.uuid4())}).status_code == 404
    assert client.get("/api/me/overview", params={"account_id": outsider}).status_code == 404
    assert client.get("/api/me/reviews", params={"account_id": outsider}).status_code == 404
    assert client.get("/api/me/works/export", params={"account_id": outsider}).status_code == 404

    # 新建：不传 account_id 写入激活账号 B；显式 account_id=A 写入 A
    assert client.post("/api/me/works", json={"account_id": outsider, "platform_work_id": "outsider_work_1", "title": "x"}).status_code == 404
    created_a = client.post("/api/me/works", json={"account_id": account_a, "platform_work_id": "iso_a_0003", "title": "A 作品 3"})
    assert created_a.status_code == 201 and created_a.json()["account_id"] == account_a
    assert client.get("/api/me/works").json()["total"] == 1
    assert client.get("/api/me/works", params={"account_id": account_a}).json()["total"] == 4

    # 导入：激活账号 B 导入写 B；显式 account_id=A 导入写 A
    now_local = (datetime.now(timezone.utc) + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S")
    import_b = client.post("/api/me/works/import", files={"file": ("b.csv", _csv_bytes([["b_import_1", "B 导入", now_local, "5"]]), "text/csv")})
    assert import_b.status_code == 200 and import_b.json()["created"] == 1
    assert client.get("/api/me/works").json()["total"] == 2
    import_a = client.post(
        "/api/me/works/import",
        params={"account_id": account_a},
        files={"file": ("a.csv", _csv_bytes([["a_import_1", "A 导入", now_local, "7"]]), "text/csv")},
    )
    assert import_a.status_code == 200 and import_a.json()["created"] == 1
    assert client.get("/api/me/works", params={"account_id": account_a}).json()["total"] == 5
    assert client.get("/api/me/works").json()["total"] == 2
    assert client.post(
        "/api/me/works/import",
        params={"account_id": outsider},
        files={"file": ("c.csv", _csv_bytes([["c_import_1", "C 导入", now_local, "1"]]), "text/csv")},
    ).status_code == 404

    # 作品级接口跨账号隔离：激活 B 访问 A 的作品 → 404；带 account_id=A 可访问
    assert client.get(f"/api/me/works/{work_b}").status_code == 200
    a_work_id = scoped_a["items"][0]["id"]
    assert client.get(f"/api/me/works/{a_work_id}").status_code == 404
    assert client.patch(f"/api/me/works/{a_work_id}", json={"digg_count": 11}).status_code == 404
    assert client.post(f"/api/me/works/{a_work_id}/snapshots", json={"stage": "24h", "digg_count": 11}).status_code == 404
    assert client.post(f"/api/me/works/{a_work_id}/baseline/recompute").status_code == 404
    assert client.get(f"/api/me/works/{a_work_id}/benchmark").status_code == 404
    assert client.delete(f"/api/me/works/{a_work_id}").status_code == 404

    assert client.get(f"/api/me/works/{a_work_id}", params={"account_id": account_a}).status_code == 200
    patched = client.patch(f"/api/me/works/{a_work_id}", json={"account_id": account_a, "digg_count": 33})
    assert patched.status_code == 200 and patched.json()["digg_count"] == 33
    snap = client.post(
        f"/api/me/works/{a_work_id}/snapshots",
        json={"account_id": account_a, "stage": "24h", "digg_count": 44},
    )
    assert snap.status_code == 201
    assert client.get(f"/api/me/works/{a_work_id}/benchmark", params={"account_id": account_a}).status_code == 200
    assert client.delete(f"/api/me/works/{a_work_id}", params={"account_id": account_a}).status_code == 200
    assert client.get("/api/me/works", params={"account_id": account_a}).json()["total"] == 4

    # 复盘计划按账号隔离：各账号的作品都带发布时间，槽位只出现在各自账号下
    a_works = client.get("/api/me/works", params={"account_id": account_a, "page_size": 100}).json()["items"]
    b_works = client.get("/api/me/works").json()["items"]
    with_time_a = [item["id"] for item in a_works if item["publish_time"]][0]
    with_time_b = [item["id"] for item in b_works if item["publish_time"]][0]
    assert client.get("/api/me/reviews").json()["summary"]["pending"] + client.get("/api/me/reviews").json()["summary"]["filled"] >= 2
    reviews_b = client.get("/api/me/reviews").json()
    assert all(item["my_work_id"] != with_time_a for item in reviews_b["items"])
    assert any(item["my_work_id"] == with_time_b for item in reviews_b["items"])
    reviews_a = client.get("/api/me/reviews", params={"account_id": account_a}).json()
    assert any(item["my_work_id"] == with_time_a for item in reviews_a["items"])
    assert all(item["my_work_id"] != with_time_b for item in reviews_a["items"])
    scan_a = client.post("/api/me/reviews/scan", params={"account_id": account_a})
    assert scan_a.status_code == 200
    assert "pending" in scan_a.json()["reviews_summary"]


def test_unbind_optional_account_id_and_fallback_order(conn, test_dsn):
    client = _client(test_dsn)
    account_a = _insert_account(conn, "fb_a")
    account_b = _insert_account(conn, "fb_b")
    account_c = _insert_account(conn, "fb_c")
    client.post("/api/me/bind", json={"account_id": account_a})
    client.post("/api/me/bind", json={"account_id": account_b})
    work_b = _create_work(client, "fb_work_b_1", "B 的作品").json()["id"]

    # 激活 B：缺省解绑 B → B 变 benchmark；自动回退最早创建的其他 me 账号 A
    unbound = client.post("/api/me/unbind")
    assert unbound.status_code == 200
    body = unbound.json()
    assert body["unbound_account_id"] == account_b and body["active_account_id"] == account_a
    assert body["works_preserved"] == 1
    assert dict(conn.execute("SELECT id::text, role FROM accounts WHERE id = ANY(%s::uuid[])", ([account_a, account_b],)).fetchall()) == {
        account_a: "me",
        account_b: "benchmark",
    }
    overview = client.get("/api/me/overview").json()
    assert overview["account"]["id"] == account_a and overview["account"]["is_active"] is True
    assert [item["id"] for item in overview["accounts"]] == [account_a]
    assert conn.execute("SELECT count(*) FROM my_works WHERE id = %s", (work_b,)).fetchone()[0] == 1

    # 解绑非当前激活账号（显式 account_id）：不影响激活指针
    client.post("/api/me/bind", json={"account_id": account_c})
    # 当前激活 C；显式解绑 A → A 变 benchmark，C 仍为激活
    res = client.post("/api/me/unbind", json={"account_id": account_a})
    assert res.status_code == 200 and res.json()["active_account_id"] == account_c
    assert conn.execute("SELECT role FROM accounts WHERE id = %s", (account_a,)).fetchone()[0] == "benchmark"
    assert client.get("/api/me/overview").json()["account"]["id"] == account_c

    # 解绑最后一个 me 账号 C → 激活清空，概览未绑定
    last = client.post("/api/me/unbind", params={"account_id": account_c})
    assert last.status_code == 200 and last.json()["active_account_id"] is None
    assert client.get("/api/me/overview").json()["account"] is None
    assert conn.execute("SELECT value FROM app_settings WHERE key = 'me.active_account_id'").fetchone() is None
    assert client.post("/api/me/unbind").json()["unbound_account_id"] is None

    # 显式解绑非 me / 不存在 → 404
    assert client.post("/api/me/unbind", json={"account_id": account_b}).status_code == 404
    assert client.post("/api/me/unbind", json={"account_id": str(uuid.uuid4())}).status_code == 404
    assert client.post("/api/me/unbind", json={"account_id": "bad-uuid"}).status_code == 404