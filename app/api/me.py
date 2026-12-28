"""我的账号复盘路由（T8-F1–F5 / P1-F7/F8）：绑定/概览、多账号切换、我的作品导入与维护、快照/超预期、对标分位、复盘计划。"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, File, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from app import db
from app.errors import AppError, bad_request, not_found
from app.exports import collect_pages, tabular_response
from app.imports import service as import_service
from app.me import reviews as review_service
from app.me import service as me_service

router = APIRouter(prefix="/api/me", tags=["me"])


class MeBindRequest(BaseModel):
    account_id: str = Field(min_length=1, max_length=64)


class MeSwitchRequest(BaseModel):
    account_id: str = Field(min_length=1, max_length=64)


class MeUnbindRequest(BaseModel):
    account_id: str | None = Field(default=None, max_length=64)


class MyWorkCreateRequest(BaseModel):
    account_id: str | None = Field(default=None, max_length=64)
    share_url: str | None = Field(default=None, max_length=1000)
    platform_work_id: str | None = Field(default=None, max_length=64)
    title: str = Field(min_length=1, max_length=500)
    publish_time: Any = None
    duration_sec: Any = None
    play_count: Any = None
    digg_count: Any = None
    comment_count: Any = None
    collect_count: Any = None
    share_count: Any = None
    follower_gain: Any = None
    completion_rate: Any = None
    avg_watch_sec: Any = None
    bounce_2s_rate: Any = None
    attribution_tags: list[str] | None = Field(default=None, max_length=20)


class MyWorkUpdateRequest(BaseModel):
    account_id: str | None = Field(default=None, max_length=64)
    title: str | None = None
    publish_time: Any = None
    duration_sec: Any = None
    play_count: Any = None
    digg_count: Any = None
    comment_count: Any = None
    collect_count: Any = None
    share_count: Any = None
    follower_gain: Any = None
    completion_rate: Any = None
    avg_watch_sec: Any = None
    bounce_2s_rate: Any = None
    attribution_tags: list[str] | None = Field(default=None, max_length=20)


class SnapshotCreateRequest(BaseModel):
    account_id: str | None = Field(default=None, max_length=64)
    stage: Literal["2h", "24h", "72h", "7d", "manual", "import"] = "manual"
    captured_at: str | None = None
    play_count: Any = None
    digg_count: Any = None
    comment_count: Any = None
    collect_count: Any = None
    share_count: Any = None
    follower_gain: Any = None
    completion_rate: Any = None


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def _pick_account_id(query_value: str | None, body_value: str | None = None) -> str | None:
    return body_value or query_value or None


@router.get("/accounts")
def me_accounts(request: Request) -> dict:
    """全部 role=me 的我的账号（按创建时间升序），标注 is_active 与作品数。"""
    with _connect(request) as conn:
        return me_service.list_me_accounts(conn)


@router.post("/switch")
def me_switch(payload: MeSwitchRequest, request: Request) -> dict:
    """切换当前激活我的账号（目标须存在且 role=me），返回切换后的概览。"""
    with _connect(request) as conn:
        try:
            return me_service.switch_me_account(conn, payload.account_id)
        except me_service.NotFoundError:
            raise not_found("me_account", payload.account_id) from None


@router.get("/overview")
def me_overview(request: Request, account_id: str | None = Query(default=None, max_length=64)) -> dict:
    """我的账号概览（账号资料/工作指标概览/来源状态/基线分布/复盘汇总/多账号列表）；未绑定时返回引导提示。"""
    with _connect(request) as conn:
        try:
            return me_service.get_overview(conn, account_id=account_id)
        except me_service.NotFoundError:
            raise not_found("me_account", account_id or "") from None


@router.post("/bind")
def me_bind(payload: MeBindRequest, request: Request) -> dict:
    """将账号设为我的账号（role=me）并激活；不降级其他已有 me 账号，返回概览。"""
    with _connect(request) as conn:
        try:
            return me_service.bind_me_account(conn, payload.account_id)
        except me_service.NotFoundError as exc:
            raise not_found("account", payload.account_id) from None
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None


@router.post("/unbind")
def me_unbind(
    request: Request,
    payload: MeUnbindRequest | None = None,
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    """解绑我的账号（缺省当前激活账号）：role 改回 benchmark，不删除历史；解绑激活账号时自动回退其他 me。"""
    target = _pick_account_id(account_id, payload.account_id if payload else None)
    with _connect(request) as conn:
        try:
            return me_service.unbind_me_account(conn, account_id=target)
        except me_service.NotFoundError:
            raise not_found("me_account", target or "") from None


@router.get("/reviews")
def my_reviews(
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
    status: str | None = Query(default=None),
    stage: str | None = Query(default=None),
) -> dict:
    """T+3/T+7 复盘占位列表与汇总（按激活账号，支持 account_id / status / stage 过滤）。"""
    with _connect(request) as conn:
        try:
            return review_service.list_reviews(conn, account_id=account_id, status=status, stage=stage)
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None
        except me_service.NotFoundError:
            raise not_found("me_account", account_id or "") from None


@router.post("/reviews/scan")
def my_reviews_scan(
    request: Request,
    payload: MeUnbindRequest | None = None,
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    """手动扫描复盘占位：补齐占位、标 due / missed，并回填到期项。"""
    target = _pick_account_id(account_id, payload.account_id if payload else None)
    with _connect(request) as conn:
        try:
            result = review_service.scan_review_slots(conn, account_id=target)
            listed = review_service.list_reviews(conn, account_id=target)
            result["reviews_summary"] = listed["summary"]
            return result
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None
        except me_service.NotFoundError:
            raise not_found("me_account", target or "") from None


@router.get("/works/template")
def my_works_template() -> Response:
    """我的作品导入模板 CSV（UTF-8 BOM，表头 + 示例行）。"""
    content = ("\ufeff" + me_service.template_csv()).encode("utf-8")
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="tracklens_my_works_template.csv"'},
    )


@router.get("/works")
def my_works_list(
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
    attribution_tag: str | None = Query(default=None, max_length=30),
    baseline_state: str | None = Query(default=None),
    source: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict:
    """我的作品列表（归因标签 / 超预期判定 / 来源 / 关键词筛选 + 分页）。"""
    with _connect(request) as conn:
        try:
            return me_service.list_my_works(
                conn,
                attribution_tag=attribution_tag,
                baseline_state=baseline_state,
                source=source,
                q=q,
                page=page,
                page_size=page_size,
                account_id=account_id,
            )
        except me_service.NotFoundError:
            raise not_found("me_account", account_id or "") from None
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None


@router.post("/works", status_code=201)
def my_works_create(payload: MyWorkCreateRequest, request: Request) -> dict:
    """手动新建我的作品（source=manual）；自动关联/创建 works 行并重算判定。"""
    data = payload.model_dump()
    account_id = data.pop("account_id", None)
    with _connect(request) as conn:
        try:
            return me_service.create_my_work(conn, data, account_id=account_id)
        except me_service.NotFoundError:
            raise not_found("me_account", account_id or "") from None
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None


@router.post("/works/import")
async def my_works_import(
    request: Request,
    file: UploadFile = File(...),
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    """导入我的作品（CSV/XLSX）：整批校验（任一行错误整批拒绝 + 行级错误），按 (账号, 作品ID) 幂等 upsert。"""
    raw = await file.read(me_service.MAX_FILE_BYTES + 1)
    with _connect(request) as conn:
        try:
            return me_service.import_my_works(conn, filename=file.filename or "", data=raw, account_id=account_id)
        except me_service.NotFoundError:
            raise not_found("me_account", account_id or "") from None
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None
        except import_service.ImportFileError as exc:
            raise AppError("IMPORT_FILE_INVALID", str(exc), status_code=400, details={"kind": "my_works"}) from None
        except import_service.ImportValidationError as exc:
            raise AppError(
                "IMPORT_VALIDATION_FAILED", str(exc), status_code=422, details=exc.to_details()
            ) from None


@router.get("/works/export")
def my_works_export(
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
    attribution_tag: str | None = Query(default=None, max_length=30),
    baseline_state: str | None = Query(default=None),
    source: str | None = Query(default=None),
    q: str | None = Query(default=None, max_length=100),
    format: Literal["csv", "xlsx"] = Query(default="csv"),
) -> Response:
    """按我的作品列表同一组筛选导出 CSV/Excel（沿用筛选/排序）。"""
    with _connect(request) as conn:
        try:
            items = collect_pages(
                lambda page: me_service.list_my_works(
                    conn,
                    attribution_tag=attribution_tag,
                    baseline_state=baseline_state,
                    source=source,
                    q=q,
                    page=page,
                    page_size=100,
                    account_id=account_id,
                )
            )
        except me_service.NotFoundError:
            raise not_found("me_account", account_id or "") from None
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None
    headers = ["我的作品ID", "平台作品ID", "标题", "发布时间", "时长(秒)", "播放量", "点赞", "评论", "收藏", "分享", "涨粉", "完播率", "平均播放时长", "2秒跳出率", "互动量E", "来源", "归因标签", "超预期判定", "基线比值", "关联worksID", "创建时间", "更新时间"]
    rows = [
        [
            item["id"], item["platform_work_id"], item["title"], item["publish_time"], item["duration_sec"],
            item["play_count"], item["digg_count"], item["comment_count"], item["collect_count"], item["share_count"],
            item["follower_gain"], item["completion_rate"], item["avg_watch_sec"], item["bounce_2s_rate"],
            item["engagement"], item["source"], item["attribution_tags"], item["baseline_state_label"],
            item["baseline_ratio"], item["work_id"], item["created_at"], item["updated_at"],
        ]
        for item in items
    ]
    return tabular_response(headers=headers, rows=rows, filename_base="tracklens-my-works", fmt=format)


@router.get("/works/{work_id}")
def my_works_detail(
    work_id: str,
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    """我的作品详情（含快照、T+1/3/7 时间线、超预期判定、归因标签与关联 works 行）。"""
    with _connect(request) as conn:
        try:
            detail = me_service.get_my_work_detail(conn, work_id, account_id=account_id)
        except me_service.NotFoundError:
            raise not_found("my_work", work_id) from None
    if detail is None:
        raise not_found("my_work", work_id)
    return detail


@router.patch("/works/{work_id}")
def my_works_update(
    work_id: str,
    payload: MyWorkUpdateRequest,
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    """编辑我的作品字段与归因标签；数值/标签更新后自动重算超预期判定。"""
    patch = payload.model_dump(exclude_unset=True)
    body_account_id = patch.pop("account_id", None)
    effective_account_id = _pick_account_id(account_id, body_account_id)
    if not patch:
        raise bad_request("没有可更新的字段")
    with _connect(request) as conn:
        try:
            return me_service.update_my_work(conn, work_id, patch, account_id=effective_account_id)
        except me_service.NotFoundError:
            raise not_found("my_work", work_id) from None
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None


@router.delete("/works/{work_id}")
def my_works_delete(
    work_id: str,
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    with _connect(request) as conn:
        try:
            return me_service.delete_my_work(conn, work_id, account_id=account_id)
        except me_service.NotFoundError:
            raise not_found("my_work", work_id) from None


@router.post("/works/{work_id}/snapshots", status_code=201)
def my_work_snapshot(
    work_id: str,
    payload: SnapshotCreateRequest,
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    """记录阶段快照（2h/24h/72h/7d 每阶段一条最新；manual/import 追加）；同步刷新超预期判定与复盘回填。"""
    data = payload.model_dump()
    body_account_id = data.pop("account_id", None)
    effective_account_id = _pick_account_id(account_id, body_account_id)
    with _connect(request) as conn:
        try:
            return me_service.add_snapshot(conn, work_id, data, account_id=effective_account_id)
        except me_service.NotFoundError:
            raise not_found("my_work", work_id) from None
        except me_service.MeError as exc:
            raise bad_request(str(exc)) from None


@router.post("/works/{work_id}/baseline/recompute")
def my_work_baseline_recompute(
    work_id: str,
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    """手动重算超预期判定（个人近 20 条中位数基线）。"""
    with _connect(request) as conn:
        try:
            evaluation = me_service.recompute_work_baseline(conn, work_id, account_id=account_id)
        except me_service.NotFoundError:
            raise not_found("my_work", work_id) from None
        return {"work_id": work_id, **evaluation}


@router.get("/works/{work_id}/benchmark")
def my_work_benchmark(
    work_id: str,
    request: Request,
    account_id: str | None = Query(default=None, max_length=64),
) -> dict:
    """对标分位对比（同平台/近 90 天/同赛道已采作品池；样本不足 30 标注「样本不足」不给分位）。"""
    with _connect(request) as conn:
        try:
            result = me_service.get_benchmark(conn, work_id, account_id=account_id)
        except me_service.NotFoundError:
            raise not_found("my_work", work_id) from None
    if result is None:
        raise not_found("my_work", work_id)
    return result