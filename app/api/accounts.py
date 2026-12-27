"""账号采集状态与恢复路由（T1-F4）。

- GET  /api/accounts/{account_id}/collect-status → 状态、是否需要处理、中文指引
- POST /api/accounts/{account_id}/resume         → 重新登录（采集器控制台导入 Cookie）后恢复采集
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Request

from app import db
from app.config import Settings
from app.errors import conflict, not_found

router = APIRouter(prefix="/api/accounts", tags=["accounts"])

_HINTS: dict[str, str | None] = {
    "active": None,
    "login_required": (
        "登录态已失效或触发风控：请在采集器控制台（默认 http://127.0.0.1:8000）重新导入登录态 Cookie，"
        "确认采集器身份池恢复可用后，点击「已重新登录，恢复采集」。"
    ),
    "paused": "采集已暂停：可在账号池中恢复采集，或确认后调用恢复接口重新开始采集。",
    "error": "采集异常：请检查采集任务中心的最近错误与采集器状态，处理后恢复采集。",
}


def _parse_account_id(raw: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError, TypeError):
        raise not_found("account", raw) from None


def _connect(request: Request):
    settings: Settings = request.app.state.settings
    return db.connect(settings.database_url, connect_timeout=3)


@router.get("/{account_id}/collect-status")
def collect_status(account_id: str, request: Request) -> dict:
    """返回账号当前采集状态与处理指引（不包含任何凭据）。"""
    normalized = _parse_account_id(account_id)
    with _connect(request) as conn:
        row = conn.execute(
            "SELECT id::text, status, role FROM accounts WHERE id = %s",
            (normalized,),
        ).fetchone()
    if row is None:
        raise not_found("account", account_id)
    status, role = str(row[1]), str(row[2])
    if role == "dropped":
        return {
            "account_id": str(row[0]),
            "status": status,
            "action_required": False,
            "hint": "该账号已弃用（dropped），不再参与自动采集，也不会生成新的定时任务。",
        }
    hint = _HINTS.get(status, "未知状态：请检查采集任务中心。")
    return {
        "account_id": str(row[0]),
        "status": status,
        "action_required": status != "active",
        "hint": hint,
    }


@router.post("/{account_id}/resume")
def resume(account_id: str, request: Request) -> dict:
    """人工确认已完成重新登录后，将账号恢复为 active（login_required / error / paused 可恢复）。"""
    normalized = _parse_account_id(account_id)
    with _connect(request) as conn:
        current = conn.execute(
            "SELECT status, role FROM accounts WHERE id = %s",
            (normalized,),
        ).fetchone()
        if current is None:
            raise not_found("account", account_id)
        status, role = str(current[0]), str(current[1])
        if role == "dropped":
            raise conflict("已弃用的账号不可恢复采集", details={"account_id": normalized, "status": status})
        if status != "active":
            conn.execute("UPDATE accounts SET status = 'active' WHERE id = %s", (normalized,))
    return {"account_id": normalized, "status": "active"}
