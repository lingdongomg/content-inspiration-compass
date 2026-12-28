"""账号采集状态与恢复路由（T1-F4）。

- GET  /api/accounts/{account_id}/collect-status → 状态、是否需要处理、中文指引
- POST /api/accounts/{account_id}/resume         → 重新登录（采集器控制台导入 Cookie）后恢复采集
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Query, Request, Response
from pydantic import BaseModel, Field

from app import db
from app.accounts import pool as accounts_pool
from app.accounts import service as accounts_service
from app.config import Settings
from app.errors import AppError, bad_request, conflict, not_found

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


class AccountCreateRequest(BaseModel):
    input: str = Field(min_length=1, max_length=4096, description="抖音主页链接、分享口令或 sec_uid")
    role: Literal["me", "benchmark", "cross", "observe"] = "benchmark"
    track_id: uuid.UUID | None = None
    note: str | None = Field(default=None, max_length=500)


class AccountUpdateRequest(BaseModel):
    role: Literal["me", "benchmark", "cross", "observe", "dropped"] | None = None
    status: Literal["active", "paused"] | None = None
    note: str | None = Field(default=None, max_length=500)


class BatchAccountsRequest(BaseModel):
    account_ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal[
        "add_tags",
        "remove_tags",
        "add_to_groups",
        "remove_from_groups",
        "set_role",
        "pause",
        "resume",
    ]
    tag_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    group_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    role: Literal["me", "benchmark", "cross", "observe", "dropped"] | None = None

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


@router.get("/{account_id}/profile-card")
def profile_card(account_id: str, request: Request, days: int = 30) -> dict:
    """账号画像卡：基础信息 + 粉丝走势（7/30/90 日）+ 更新频率 + 近 30 天爆款率 + 内容形式分布
    + 发布时段分布 + 高频热词 + 最近 20 条作品。"""
    from app.accounts import profile_card as profile_card_service

    if days not in (7, 30, 90):
        raise AppError(
            "VALIDATION_ERROR",
            "请求参数校验失败",
            status_code=422,
            details={"errors": [{"loc": "query.days", "msg": "days 仅支持 7 / 30 / 90"}]},
        )
    normalized = _parse_account_id(account_id)
    with _connect(request) as conn:
        card = profile_card_service.get_profile_card(conn, normalized, days=days)
    if card is None:
        raise not_found("account", account_id)
    return card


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


@router.post("", status_code=201)
def create_account(payload: AccountCreateRequest, request: Request, response: Response) -> dict:
    """添加账号：可直接识别的链接/ID 同步建档（新建 201 / 已存在 200）；
    短链或分享口令转入后台解析任务（202 + resolve_id，轮询 /api/accounts/resolves/{id}）。"""
    with _connect(request) as conn:
        try:
            result = accounts_service.submit_account_input(
                conn,
                payload.input,
                role=payload.role,
                note=payload.note,
                track_id=str(payload.track_id) if payload.track_id else None,
            )
        except accounts_service.AccountInputError as exc:
            raise AppError("INVALID_ACCOUNT_INPUT", str(exc), status_code=400) from None
        except accounts_service.TrackNotFoundError:
            raise bad_request("指定的赛道不存在", details={"track_id": str(payload.track_id)}) from None
    if result.get("status") == "resolving":
        response.status_code = 202
    elif not result["created"]:
        response.status_code = 200
    return result


@router.get("")
def list_accounts(
    request: Request,
    role: str | None = None,
    status: str | None = None,
    size: str | None = None,
    tags: str | None = None,
    tag_match: Literal["all", "any"] = "all",
    groups: str | None = None,
    group_match: Literal["any", "all"] = "any",
    q: str | None = None,
    sort: Literal["created_at", "followers", "last_synced_at", "nickname", "burst_rate_30d"] = "created_at",
    order: Literal["asc", "desc"] | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """账号池列表：多维筛选（角色/状态/量级/标签/分组/关键词）+ 排序 + 分页。

    多个取值用英文逗号分隔；标签/分组筛选只认 confirmed 标签与已有成员关系。
    """
    with _connect(request) as conn:
        try:
            filters = accounts_pool.parse_filters(
                role=role,
                status=status,
                size=size,
                tags=tags,
                tag_match=tag_match,
                groups=groups,
                group_match=group_match,
                q=q,
            )
            return accounts_pool.list_accounts(
                conn,
                filters,
                sort=sort,
                order=order,
                page=page,
                page_size=page_size,
            )
        except accounts_pool.PoolValidationError as exc:
            raise bad_request(str(exc)) from None


@router.get("/export")
def export_accounts(
    request: Request,
    role: str | None = None,
    status: str | None = None,
    size: str | None = None,
    tags: str | None = None,
    tag_match: Literal["all", "any"] = "all",
    groups: str | None = None,
    group_match: Literal["any", "all"] = "any",
    q: str | None = None,
    sort: Literal["created_at", "followers", "last_synced_at", "nickname", "burst_rate_30d"] = "created_at",
    order: Literal["asc", "desc"] | None = None,
    format: Literal["csv", "xlsx"] = "csv",
) -> Response:
    """按与列表相同的筛选/排序条件导出全部匹配账号（CSV UTF-8 BOM / XLSX，含公式注入防护）。"""
    with _connect(request) as conn:
        try:
            filters = accounts_pool.parse_filters(
                role=role,
                status=status,
                size=size,
                tags=tags,
                tag_match=tag_match,
                groups=groups,
                group_match=group_match,
                q=q,
            )
            items = accounts_pool.export_accounts(conn, filters, sort=sort, order=order)
        except accounts_pool.PoolValidationError as exc:
            raise bad_request(str(exc)) from None
    content = accounts_pool.accounts_to_csv(items)
    if format == "xlsx":
        import csv as _csv
        import io as _io

        from app.exports import to_xlsx_bytes

        parsed = list(_csv.reader(_io.StringIO(content.lstrip("\ufeff"))))
        xlsx_bytes = to_xlsx_bytes(parsed[0], parsed[1:])
        filename = f"tracklens-accounts-{datetime.now().strftime('%Y%m%d-%H%M%S')}.xlsx"
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Export-Rows": str(len(items))},
        )
    filename = f"tracklens-accounts-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "X-Export-Rows": str(len(items))},
    )


@router.post("/batch")
def batch_accounts(payload: BatchAccountsRequest, request: Request) -> dict:
    """批量操作：add_tags / remove_tags / add_to_groups / remove_from_groups / set_role / pause / resume。

    整批单事务执行；账号、标签、分组任一不存在则整批 404 拒绝（无部分写入）。
    """
    with _connect(request) as conn:
        try:
            return accounts_pool.batch_accounts(
                conn,
                account_ids=[str(value) for value in payload.account_ids],
                action=payload.action,
                tag_ids=[str(value) for value in payload.tag_ids] if payload.tag_ids is not None else None,
                group_ids=[str(value) for value in payload.group_ids] if payload.group_ids is not None else None,
                role=payload.role,
            )
        except accounts_pool.PoolNotFoundError as exc:
            raise AppError(
                "NOT_FOUND",
                "资源不存在",
                status_code=404,
                details={"resource": exc.resource, "ids": exc.ids},
            ) from None
        except accounts_pool.PoolValidationError as exc:
            raise bad_request(str(exc)) from None


@router.get("/me-binding")
def get_me_binding(request: Request) -> dict:
    """当前「我的账号」（role=me）绑定情况；未设置时返回提示文案。必须定义在 /{account_id} 之前。"""
    with _connect(request) as conn:
        return accounts_service.me_binding(conn)


@router.get("/resolves/{resolve_id}")
def get_account_resolve(resolve_id: str, request: Request) -> dict:
    """查询异步链接解析请求状态：pending/resolving/succeeded/failed（成功后返回 account 摘要）。"""
    normalized = _parse_account_id(resolve_id)
    with _connect(request) as conn:
        result = accounts_service.get_resolve_request(conn, normalized)
    if result is None:
        raise not_found("account_resolve", resolve_id)
    return result


@router.get("/{account_id}")
def account_detail(account_id: str, request: Request) -> dict:
    """账号详情：基础资料、建档状态与最近作品（≤10 条）。"""
    normalized = _parse_account_id(account_id)
    with _connect(request) as conn:
        detail = accounts_service.get_account_detail(conn, normalized)
    if detail is None:
        raise not_found("account", account_id)
    return detail


@router.post("/{account_id}/rebuild")
def rebuild(account_id: str, request: Request) -> dict:
    """建档失败或未完成时重新入队 account_sync（已弃用账号不可重建）。"""
    normalized = _parse_account_id(account_id)
    with _connect(request) as conn:
        try:
            return accounts_service.rebuild_account(conn, normalized)
        except accounts_service.AccountNotFoundError:
            raise not_found("account", account_id) from None
        except accounts_service.AccountDroppedError:
            raise conflict("已弃用的账号不可重新建档", details={"account_id": normalized}) from None


@router.patch("/{account_id}")
def patch_account(account_id: str, payload: AccountUpdateRequest, request: Request) -> dict:
    """部分更新账号角色 / 采集状态 / 备注；返回更新后的账号、原 me 账号与 me 绑定提示。"""
    normalized = _parse_account_id(account_id)
    fields = payload.model_fields_set
    kwargs: dict[str, object] = {}
    if "role" in fields:
        if payload.role is None:
            raise bad_request("role 不能为空", details={"field": "role"})
        kwargs["role"] = payload.role
    if "status" in fields:
        if payload.status is None:
            raise bad_request("status 不能为空", details={"field": "status"})
        kwargs["status"] = payload.status
    if "note" in fields:
        kwargs["note"] = payload.note
    if not kwargs:
        raise bad_request("至少提供一个要更新的字段：role / status / note")

    with _connect(request) as conn:
        try:
            return accounts_service.update_account(conn, normalized, **kwargs)
        except accounts_service.AccountNotFoundError:
            raise not_found("account", account_id) from None
        except accounts_service.AccountStateError as exc:
            raise conflict(str(exc), details={"account_id": normalized}) from None
        except ValueError as exc:
            raise bad_request(str(exc)) from None
