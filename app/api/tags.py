"""标签体系路由（T2-F3）。

- /api/tags：列表、创建/修改/删除自定义标签、合并、全量重算系统标签
- /api/accounts/{id}/tags：账号标签列表、挂载/移除自定义标签、重算、内容形式 AI 初判、人工确认/手动设置
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app import db
from app.analysis.budget import BudgetExceededError
from app.errors import AppError, bad_request, conflict, not_found
from app.llm import LLMCallError, LLMNotConfiguredError
from app.tags import service as tag_service
from app.tags.form_classifier import FormClassificationError

router = APIRouter(prefix="/api/tags", tags=["tags"])
account_tags_router = APIRouter(prefix="/api/accounts", tags=["tags"])

_FORM_LITERAL = Literal["口播", "剧情", "图文", "测评", "教程", "vlog", "切片", "混剪"]


class TagCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    category: str | None = Field(default=None, max_length=20)
    color: str | None = Field(default=None, max_length=7)
    description: str | None = Field(default=None, max_length=200)


class TagUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=30)
    category: str | None = Field(default=None, max_length=20)
    color: str | None = Field(default=None, max_length=7)
    description: str | None = Field(default=None, max_length=200)


class TagMergeRequest(BaseModel):
    target_tag_id: uuid.UUID


class TagAttachRequest(BaseModel):
    tag_id: uuid.UUID


class ContentFormRequest(BaseModel):
    form: _FORM_LITERAL


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def _parse_id(raw: str, resource: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError, TypeError):
        raise not_found(resource, raw) from None


# --------------------------------------------------------------------------- 标签库


@router.get("")
def list_tags(request: Request) -> dict:
    with _connect(request) as conn:
        items = tag_service.list_tags(conn)
    return {"items": items, "total": len(items)}


@router.post("", status_code=201)
def create_tag(payload: TagCreateRequest, request: Request) -> dict:
    with _connect(request) as conn:
        try:
            return tag_service.create_tag(
                conn,
                name=payload.name,
                category=payload.category,
                color=payload.color,
                description=payload.description,
            )
        except tag_service.TagValidationError as exc:
            raise bad_request(str(exc)) from None


@router.post("/recompute")
def recompute_all_tags(request: Request) -> dict:
    with _connect(request) as conn:
        results = tag_service.recompute_all_account_tags(conn)
    return {"accounts": len(results), "results": results}


@router.patch("/{tag_id}")
def update_tag(tag_id: str, payload: TagUpdateRequest, request: Request) -> dict:
    normalized = _parse_id(tag_id, "tag")
    fields = payload.model_fields_set
    kwargs: dict[str, object] = {}
    for field in ("name", "category", "color", "description"):
        if field in fields:
            kwargs[field] = getattr(payload, field)
    if not kwargs:
        raise bad_request("至少提供一个要更新的字段：name / category / color / description")
    with _connect(request) as conn:
        try:
            return tag_service.update_tag(conn, normalized, **kwargs)
        except tag_service.TagNotFoundError:
            raise not_found("tag", tag_id) from None
        except tag_service.TagProtectedError as exc:
            raise conflict(str(exc), details={"tag_id": normalized}) from None
        except tag_service.TagValidationError as exc:
            raise bad_request(str(exc)) from None


@router.delete("/{tag_id}")
def delete_tag(tag_id: str, request: Request) -> dict:
    normalized = _parse_id(tag_id, "tag")
    with _connect(request) as conn:
        try:
            return tag_service.delete_tag(conn, normalized)
        except tag_service.TagNotFoundError:
            raise not_found("tag", tag_id) from None
        except tag_service.TagProtectedError as exc:
            raise conflict(str(exc), details={"tag_id": normalized}) from None


@router.post("/{tag_id}/merge")
def merge_tag(tag_id: str, payload: TagMergeRequest, request: Request) -> dict:
    source_id = _parse_id(tag_id, "tag")
    target_id = str(payload.target_tag_id)
    with _connect(request) as conn:
        try:
            return tag_service.merge_tags(conn, source_id, target_id)
        except tag_service.TagNotFoundError as exc:
            raise not_found("tag", str(exc)) from None
        except tag_service.TagProtectedError as exc:
            raise conflict(str(exc), details={"tag_id": source_id}) from None
        except tag_service.TagValidationError as exc:
            raise bad_request(str(exc)) from None


# --------------------------------------------------------------------------- 账号标签


@account_tags_router.get("/{account_id}/tags")
def get_account_tags(account_id: str, request: Request) -> dict:
    normalized = _parse_id(account_id, "account")
    with _connect(request) as conn:
        try:
            items = tag_service.list_account_tags(conn, normalized)
        except tag_service.TagAccountNotFoundError:
            raise not_found("account", account_id) from None
    return {"account_id": normalized, "items": items, "total": len(items)}


@account_tags_router.post("/{account_id}/tags", status_code=201)
def attach_account_tag(account_id: str, payload: TagAttachRequest, request: Request) -> dict:
    normalized = _parse_id(account_id, "account")
    tag_id = str(payload.tag_id)
    with _connect(request) as conn:
        try:
            return tag_service.attach_custom_tag(conn, normalized, tag_id)
        except tag_service.TagAccountNotFoundError:
            raise not_found("account", account_id) from None
        except tag_service.TagNotFoundError:
            raise not_found("tag", tag_id) from None
        except tag_service.TagValidationError as exc:
            raise bad_request(str(exc)) from None


@account_tags_router.post("/{account_id}/tags/recompute")
def recompute_account_tags(account_id: str, request: Request) -> dict:
    normalized = _parse_id(account_id, "account")
    with _connect(request) as conn:
        try:
            return tag_service.recompute_account_tags(conn, normalized)
        except tag_service.TagAccountNotFoundError:
            raise not_found("account", account_id) from None


@account_tags_router.post("/{account_id}/tags/classify-form")
def classify_content_form(account_id: str, request: Request) -> dict:
    normalized = _parse_id(account_id, "account")
    with _connect(request) as conn:
        try:
            return tag_service.classify_account_form_ai(conn, normalized)
        except tag_service.TagAccountNotFoundError:
            raise not_found("account", account_id) from None
        except tag_service.TagNotFoundError as exc:
            raise not_found("tag", str(exc)) from None
        except LLMNotConfiguredError as exc:
            raise AppError("LLM_NOT_CONFIGURED", str(exc), status_code=503) from None
        except BudgetExceededError as exc:
            raise AppError("LLM_BUDGET_EXCEEDED", str(exc), status_code=429) from None
        except (LLMCallError, FormClassificationError) as exc:
            raise AppError("LLM_CLASSIFY_FAILED", str(exc), status_code=502) from None


@account_tags_router.delete("/{account_id}/tags/{tag_id}")
def detach_account_tag(account_id: str, tag_id: str, request: Request) -> dict:
    normalized = _parse_id(account_id, "account")
    normalized_tag = _parse_id(tag_id, "tag")
    with _connect(request) as conn:
        try:
            return tag_service.detach_tag(conn, normalized, normalized_tag)
        except tag_service.TagAccountNotFoundError:
            raise not_found("account", account_id) from None
        except tag_service.TagNotFoundError:
            raise not_found("tag", tag_id) from None


@account_tags_router.post("/{account_id}/tags/{tag_id}/confirm")
def confirm_account_tag(account_id: str, tag_id: str, request: Request) -> dict:
    normalized = _parse_id(account_id, "account")
    normalized_tag = _parse_id(tag_id, "tag")
    with _connect(request) as conn:
        try:
            return tag_service.confirm_account_tag(conn, normalized, normalized_tag)
        except tag_service.TagAccountNotFoundError:
            raise not_found("account", account_id) from None
        except tag_service.TagNotFoundError:
            raise not_found("tag", tag_id) from None


@account_tags_router.put("/{account_id}/form")
def set_account_form(account_id: str, payload: ContentFormRequest, request: Request) -> dict:
    normalized = _parse_id(account_id, "account")
    with _connect(request) as conn:
        try:
            return tag_service.set_content_form(conn, normalized, payload.form)
        except tag_service.TagAccountNotFoundError:
            raise not_found("account", account_id) from None
        except tag_service.TagNotFoundError as exc:
            raise not_found("tag", str(exc)) from None
        except tag_service.TagValidationError as exc:
            raise bad_request(str(exc)) from None
