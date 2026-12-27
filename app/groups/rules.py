"""智能分组规则：固定 schema 校验与 SQL 谓词编译（T2-F4）。

规则 JSON（固定 schema，version=1）：

    {
      "version": 1,
      "match": "all" | "any",          # 默认 all
      "conditions": [
        {"field": "followers", "op": "lt", "value": 50000},
        {"field": "burst_rate_30d", "op": "gte", "value": 0.2},
        {"field": "weekly_posts_30d", "op": "gte", "value": 2},
        {"field": "role", "op": "in", "value": ["benchmark", "cross"]},
        {"field": "tag_id", "op": "has", "value": "<tag uuid>"},
        {"field": "track_id", "op": "eq", "value": "<track uuid>"}
      ]
    }

边界语义：数值字段为 NULL（粉丝数未知 / 近 30 天爆款样本 < 5）时比较结果为 NULL，
该条件不成立；因此空值账号不会被数值条件命中（`match=any` 时仍可由其他条件命中）。
"""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Any

RULE_VERSION = 1
MAX_CONDITIONS = 10
ROLE_VALUES = ("me", "benchmark", "cross", "observe", "dropped")

NUMERIC_FIELDS: dict[str, dict[str, Any]] = {
    "followers": {"integer": True, "min": 0, "max": 10**11},
    "weekly_posts_30d": {"integer": False, "min": 0, "max": 100000},
    "burst_rate_30d": {"integer": False, "min": 0, "max": 1},
}
NUMERIC_OPS = {"lt": "<", "lte": "<=", "gt": ">", "gte": ">=", "eq": "="}
ROLE_OPS = ("eq", "in")
TAG_OPS = ("has",)
TRACK_OPS = ("eq",)
_TOP_KEYS = {"version", "match", "conditions"}
_CONDITION_KEYS = {"field", "op", "value"}


class GroupRuleError(ValueError):
    """规则不符合固定 schema（结构、字段、操作符或取值非法）。"""


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _normalize_uuid(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise GroupRuleError(f"{field} 的 value 必须是 UUID 字符串")
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise GroupRuleError(f"{field} 的 value 不是合法 UUID：{value!r}") from None


def _validate_condition(condition: Any, index: int) -> dict[str, Any]:
    where = f"conditions[{index}]"
    if not isinstance(condition, dict):
        raise GroupRuleError(f"{where} 必须是对象")
    missing = _CONDITION_KEYS - set(condition)
    if missing:
        raise GroupRuleError(f"{where} 缺少字段：{', '.join(sorted(missing))}")
    unknown = set(condition) - _CONDITION_KEYS
    if unknown:
        raise GroupRuleError(f"{where} 包含未知字段：{', '.join(sorted(unknown))}")
    field = condition["field"]
    op = condition["op"]
    value = condition["value"]
    if not isinstance(field, str) or not isinstance(op, str):
        raise GroupRuleError(f"{where} 的 field/op 必须是字符串")

    if field in NUMERIC_FIELDS:
        spec = NUMERIC_FIELDS[field]
        if op not in NUMERIC_OPS:
            raise GroupRuleError(f"{where} 字段 {field} 不支持操作符 {op!r}（允许：{', '.join(NUMERIC_OPS)}）")
        if not _is_number(value):
            raise GroupRuleError(f"{where} 字段 {field} 的 value 必须是数字")
        if spec["integer"]:
            if isinstance(value, float) and not value.is_integer():
                raise GroupRuleError(f"{where} 字段 {field} 的 value 必须是整数")
            value = int(value)
        else:
            value = float(value)
        if value < spec["min"] or value > spec["max"]:
            raise GroupRuleError(f"{where} 字段 {field} 的 value 超出范围 [{spec['min']}, {spec['max']}]")
        return {"field": field, "op": op, "value": value}

    if field == "role":
        if op not in ROLE_OPS:
            raise GroupRuleError(f"{where} 字段 role 不支持操作符 {op!r}（允许：{', '.join(ROLE_OPS)}）")
        if op == "eq":
            if not isinstance(value, str) or value not in ROLE_VALUES:
                raise GroupRuleError(f"{where} role 取值非法（允许：{', '.join(ROLE_VALUES)}）")
            return {"field": field, "op": op, "value": value}
        if not isinstance(value, list) or not value or len(value) > len(ROLE_VALUES):
            raise GroupRuleError(f"{where} role 的 in 值必须是非空角色数组")
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str) or item not in ROLE_VALUES:
                raise GroupRuleError(f"{where} role 数组包含非法角色：{item!r}")
            if item not in cleaned:
                cleaned.append(item)
        return {"field": field, "op": op, "value": cleaned}

    if field == "tag_id":
        if op not in TAG_OPS:
            raise GroupRuleError(f"{where} 字段 tag_id 仅支持操作符 has")
        return {"field": field, "op": op, "value": _normalize_uuid(value, field="tag_id")}

    if field == "track_id":
        if op not in TRACK_OPS:
            raise GroupRuleError(f"{where} 字段 track_id 仅支持操作符 eq")
        return {"field": field, "op": op, "value": _normalize_uuid(value, field="track_id")}

    raise GroupRuleError(
        f"{where} 字段 {field!r} 不受支持（允许：followers / weekly_posts_30d / burst_rate_30d / role / tag_id / track_id）"
    )


def validate_rule(rule: Any) -> dict[str, Any]:
    """校验并归一化规则（返回仅含已知键的新对象；不修改入参）。"""
    if not isinstance(rule, dict):
        raise GroupRuleError("rule 必须是 JSON 对象")
    unknown = set(rule) - _TOP_KEYS
    if unknown:
        raise GroupRuleError(f"rule 包含未知字段：{', '.join(sorted(unknown))}")
    version = rule.get("version", RULE_VERSION)
    if version != RULE_VERSION or isinstance(version, bool):
        raise GroupRuleError(f"不支持的规则版本：{version!r}（当前仅支持 {RULE_VERSION}）")
    match = rule.get("match", "all")
    if match not in ("all", "any"):
        raise GroupRuleError("match 只能是 'all' 或 'any'")
    conditions = rule.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        raise GroupRuleError("conditions 必须是非空数组")
    if len(conditions) > MAX_CONDITIONS:
        raise GroupRuleError(f"conditions 最多 {MAX_CONDITIONS} 条条件")
    normalized = [_validate_condition(item, index) for index, item in enumerate(conditions)]

    # 同一数值字段重复使用相同操作符没有意义（区间用两个不同操作符表达即可）
    seen: set[tuple[str, str]] = set()
    for condition in normalized:
        key = (condition["field"], condition["op"])
        if key in seen:
            raise GroupRuleError(f"字段 {condition['field']} 的 {condition['op']} 条件重复")
        seen.add(key)
    return {"version": RULE_VERSION, "match": match, "conditions": normalized}


@dataclass(frozen=True)
class CompiledPredicate:
    sql: str
    params: list[Any]


def compile_predicate(rule: Any) -> CompiledPredicate:
    """把规则编译为针对 metrics CTE 的 SQL 谓词与参数列表。"""
    normalized = validate_rule(rule)
    clauses: list[str] = []
    params: list[Any] = []
    for condition in normalized["conditions"]:
        field = condition["field"]
        op = condition["op"]
        value = condition["value"]
        if field in NUMERIC_FIELDS:
            clauses.append(f"{field} {NUMERIC_OPS[op]} %s")
            params.append(value)
        elif field == "role":
            if op == "eq":
                clauses.append("role = %s")
                params.append(value)
            else:
                clauses.append("role = ANY(%s)")
                params.append(list(value))
        elif field == "tag_id":
            clauses.append(
                "EXISTS (SELECT 1 FROM account_tags at "
                "WHERE at.account_id = metrics.account_id AND at.tag_id = %s::uuid AND at.confirmed)"
            )
            params.append(value)
        else:  # track_id
            clauses.append("track_id = %s::uuid")
            params.append(value)
    joiner = " AND " if normalized["match"] == "all" else " OR "
    return CompiledPredicate(sql="(" + joiner.join(clauses) + ")", params=params)
