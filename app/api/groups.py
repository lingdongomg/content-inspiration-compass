"""分组路由（T2-F4）：分组 CRUD、静态成员管理、智能分组规则与重算、组内账号列表与概览统计。"""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from app import db
from app.errors import bad_request, conflict, not_found
from app.groups import service as group_service

router = APIRouter(prefix="/api/groups", tags=["groups"])


class GroupCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    kind: Literal["static", "smart"] = "static"
    description: str | None = Field(default=None, max_length=200)
    color: str | None = Field(default=None, max_length=7)
    rule: dict[str, Any] | None = None


class GroupUpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=40)
    description: str | None = Field(default=None, max_length=200)
    color: str | None = Field(default=None, max_length=7)
    rule: dict[str, Any] | None = None


class GroupMemberRequest(BaseModel):
    account_id: uuid.UUID


def _connect(request: Request):
    return db.connect(request.app.state.settings.database_url, connect_timeout=3)


def _parse_id(raw: str, resource: str) -> str:
    try:
        return str(uuid.UUID(raw))
    except (ValueError, AttributeError, TypeError):
        raise not_found(resource, raw) from None


@router.get("")
def list_groups(request: Request) -> dict:
    with _connect(request) as conn:
        items = group_service.list_groups(conn)
    return {"items": items, "total": len(items)}


@router.post("", status_code=201)
def create_group(payload: GroupCreateRequest, request: Request) -> dict:
    with _connect(request) as conn:
        try:
            return group_service.create_group(
                conn,
                name=payload.name,
                kind=payload.kind,
                description=payload.description,
                color=payload.color,
                rule=payload.rule,
            )
        except group_service.GroupDuplicateNameError as exc:
            raise conflict(str(exc)) from None
        except group_service.GroupRuleError as exc:
            raise bad_request(str(exc)) from None
        except group_service.GroupValidationError as exc:
            raise bad_request(str(exc)) from None


@router.post("/recompute")
def recompute_all_groups(request: Request) -> dict:
    with _connect(request) as conn:
        results = group_service.recompute_all_smart_groups(conn)
    return {"groups": len(results), "results": results}


@router.get("/{group_id}")
def get_group(group_id: str, request: Request) -> dict:
    normalized = _parse_id(group_id, "group")
    with _connect(request) as conn:
        try:
            return group_service.get_group(conn, normalized)
        except group_service.GroupNotFoundError:
            raise not_found("group", group_id) from None


@router.patch("/{group_id}")
def update_group(group_id: str, payload: GroupUpdateRequest, request: Request) -> dict:
    normalized = _parse_id(group_id, "group")
    fields = payload.model_fields_set
    kwargs: dict[str, Any] = {}
    for field in ("name", "description", "color", "rule"):
        if field in fields:
            kwargs[field] = getattr(payload, field)
    if not kwargs:
        raise bad_request("至少提供一个要更新的字段：name / description / color / rule")
    with _connect(request) as conn:
        try:
            return group_service.update_group(conn, normalized, **kwargs)
        except group_service.GroupNotFoundError:
            raise not_found("group", group_id) from None
        except group_service.GroupDuplicateNameError as exc:
            raise conflict(str(exc)) from None
        except group_service.GroupStateError as exc:
            raise conflict(str(exc), details={"group_id": normalized}) from None
        except group_service.GroupRuleError as exc:
            raise bad_request(str(exc)) from None
        except group_service.GroupValidationError as exc:
            raise bad_request(str(exc)) from None


@router.delete("/{group_id}")
def delete_group(group_id: str, request: Request) -> dict:
    normalized = _parse_id(group_id, "group")
    with _connect(request) as conn:
        try:
            return group_service.delete_group(conn, normalized)
        except group_service.GroupNotFoundError:
            raise not_found("group", group_id) from None


@router.post("/{group_id}/members", status_code=201)
def add_group_member(group_id: str, payload: GroupMemberRequest, request: Request) -> dict:
    normalized = _parse_id(group_id, "group")
    account_id = str(payload.account_id)
    with _connect(request) as conn:
        try:
            return group_service.add_group_member(conn, normalized, account_id)
        except group_service.GroupNotFoundError:
            raise not_found("group", group_id) from None
        except group_service.GroupAccountNotFoundError:
            raise not_found("account", account_id) from None


@router.delete("/{group_id}/members/{account_id}")
def remove_group_member(group_id: str, account_id: str, request: Request) -> dict:
    normalized = _parse_id(group_id, "group")
    normalized_account = _parse_id(account_id, "account")
    with _connect(request) as conn:
        try:
            return group_service.remove_group_member(conn, normalized, normalized_account)
        except group_service.GroupNotFoundError:
            raise not_found("group", group_id) from None


@router.post("/{group_id}/recompute")
def recompute_group(group_id: str, request: Request) -> dict:
    normalized = _parse_id(group_id, "group")
    with _connect(request) as conn:
        try:
            return group_service.recompute_group(conn, normalized)
        except group_service.GroupNotFoundError:
            raise not_found("group", group_id) from None
        except group_service.GroupStateError as exc:
            raise conflict(str(exc), details={"group_id": normalized}) from None
        except group_service.GroupRuleError as exc:
            raise bad_request(str(exc)) from None
