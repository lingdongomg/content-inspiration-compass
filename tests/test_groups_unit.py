"""T2-F4 智能分组规则校验与谓词编译单元测试（不依赖数据库）。"""

from __future__ import annotations

import uuid

import pytest

from app.groups.rules import GroupRuleError, compile_predicate, validate_rule

TAG_ID = "11111111-1111-4111-8111-111111111111"
TRACK_ID = "22222222-2222-4222-8222-222222222222"

SPEC_RULE = {
    "version": 1,
    "match": "all",
    "conditions": [
        {"field": "followers", "op": "lt", "value": 50000},
        {"field": "burst_rate_30d", "op": "gte", "value": 0.2},
        {"field": "weekly_posts_30d", "op": "gte", "value": 2},
    ],
}


def test_validate_rule_normalizes_spec_example_and_defaults():
    normalized = validate_rule(
        {
            "conditions": [
                {"field": "followers", "op": "lt", "value": 50000.0},
                {"field": "burst_rate_30d", "op": "gte", "value": 0.2},
                {"field": "weekly_posts_30d", "op": "gte", "value": 2},
            ]
        }
    )
    assert normalized["version"] == 1 and normalized["match"] == "all"
    # followers 为整数字段：50000.0 归一为 int；其它数值归一为 float
    assert normalized["conditions"][0] == {"field": "followers", "op": "lt", "value": 50000}
    assert normalized["conditions"][1] == {"field": "burst_rate_30d", "op": "gte", "value": 0.2}
    assert isinstance(normalized["conditions"][1]["value"], float)
    assert normalized["conditions"][2]["value"] == 2.0


def test_validate_rule_supports_role_tag_track_and_any():
    normalized = validate_rule(
        {
            "version": 1,
            "match": "any",
            "conditions": [
                {"field": "role", "op": "in", "value": ["benchmark", "cross", "benchmark"]},
                {"field": "role", "op": "eq", "value": "observe"},
                {"field": "tag_id", "op": "has", "value": TAG_ID.upper()},
                {"field": "track_id", "op": "eq", "value": TRACK_ID},
            ],
        }
    )
    assert normalized["match"] == "any"
    assert normalized["conditions"][0]["value"] == ["benchmark", "cross"]
    assert normalized["conditions"][2]["value"] == TAG_ID
    assert normalized["conditions"][3]["value"] == TRACK_ID


@pytest.mark.parametrize(
    "rule",
    [
        "not-a-dict",
        [],
        {"conditions": []},
        {"conditions": "followers<5"},
        {"version": 2, "conditions": [{"field": "followers", "op": "lt", "value": 1}]},
        {"version": True, "conditions": [{"field": "followers", "op": "lt", "value": 1}]},
        {"match": "xor", "conditions": [{"field": "followers", "op": "lt", "value": 1}]},
        {"extra": 1, "conditions": [{"field": "followers", "op": "lt", "value": 1}]},
        {"conditions": [{"field": "followers", "op": "lt", "value": 1}] * 11},
        {"conditions": [{"field": "followers", "op": "lt"}]},
        {"conditions": [{"field": "followers", "op": "lt", "value": 1, "x": 2}]},
        {"conditions": [{"field": "followers", "op": "lt", "value": 1}, {"field": "followers", "op": "lt", "value": 2}]},
        {"conditions": [{"field": "unknown", "op": "eq", "value": 1}]},
        {"conditions": [{"field": "followers", "op": "contains", "value": 1}]},
        {"conditions": [{"field": "followers", "op": "lt", "value": "5w"}]},
        {"conditions": [{"field": "followers", "op": "lt", "value": True}]},
        {"conditions": [{"field": "followers", "op": "lt", "value": -1}]},
        {"conditions": [{"field": "followers", "op": "lt", "value": 1.5}]},
        {"conditions": [{"field": "weekly_posts_30d", "op": "gte", "value": -0.1}]},
        {"conditions": [{"field": "burst_rate_30d", "op": "gte", "value": 1.01}]},
        {"conditions": [{"field": "burst_rate_30d", "op": "gte", "value": -0.01}]},
        {"conditions": [{"field": "role", "op": "has", "value": "benchmark"}]},
        {"conditions": [{"field": "role", "op": "eq", "value": "ceo"}]},
        {"conditions": [{"field": "role", "op": "in", "value": []}]},
        {"conditions": [{"field": "role", "op": "in", "value": ["benchmark", "ceo"]}]},
        {"conditions": [{"field": "tag_id", "op": "eq", "value": TAG_ID}]},
        {"conditions": [{"field": "tag_id", "op": "has", "value": "not-uuid"}]},
        {"conditions": [{"field": "track_id", "op": "has", "value": TRACK_ID}]},
        {"conditions": [{"field": "track_id", "op": "eq", "value": 123}]},
    ],
)
def test_validate_rule_rejects_invalid_schema(rule):
    with pytest.raises(GroupRuleError):
        validate_rule(rule)


def test_compile_predicate_builds_sql_and_params_in_order():
    compiled = compile_predicate(SPEC_RULE)
    assert compiled.sql == "(followers < %s AND burst_rate_30d >= %s AND weekly_posts_30d >= %s)"
    assert compiled.params == [50000, 0.2, 2.0]


def test_compile_predicate_role_tag_track_and_any():
    compiled = compile_predicate(
        {
            "match": "any",
            "conditions": [
                {"field": "role", "op": "in", "value": ["benchmark", "observe"]},
                {"field": "role", "op": "eq", "value": "me"},
                {"field": "tag_id", "op": "has", "value": TAG_ID},
                {"field": "track_id", "op": "eq", "value": TRACK_ID},
            ],
        }
    )
    assert compiled.sql.startswith("(") and " OR " in compiled.sql
    assert "role = ANY(%s)" in compiled.sql and "role = %s" in compiled.sql
    assert "at.confirmed" in compiled.sql and "at.tag_id = %s::uuid" in compiled.sql
    assert "track_id = %s::uuid" in compiled.sql
    assert compiled.params == [["benchmark", "observe"], "me", TAG_ID, TRACK_ID]
    assert len(compiled.params) == compiled.sql.count("%s")


def test_compile_predicate_does_not_mutate_input():
    original = {
        "conditions": [
            {"field": "role", "op": "in", "value": ["benchmark"]},
        ]
    }
    compiled = compile_predicate(original)
    assert compiled.params == [["benchmark"]]
    assert "version" not in original
    assert uuid.UUID(TAG_ID).version == 4
