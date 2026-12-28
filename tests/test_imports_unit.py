"""T1-F5 单元测试：模板生成、CSV/XLSX 解析与字段校验辅助。"""

from __future__ import annotations

import io

import pytest

from app.imports import service as imports


def test_templates_metadata_and_csv_contains_columns_and_example():
    meta = imports.templates_metadata()
    assert [item["kind"] for item in meta] == ["accounts", "works", "comments"]
    accounts = meta[0]
    assert accounts["filename"] == "tracklens_accounts_template.csv"
    required = [col["name"] for col in accounts["columns"] if col["required"]]
    assert required == ["platform_uid", "nickname"]
    assert accounts["notes"]

    text = imports.build_template_csv("accounts")
    lines = text.strip().split("\n")
    assert len(lines) == 2
    header = lines[0].split(",")
    assert header[:3] == ["platform_uid", "nickname", "douyin_id"]
    assert "复古大教官" in lines[1]
    for kind in ("works", "comments"):
        assert imports.build_template_csv(kind).startswith(imports.KINDS[kind].columns[0].name)
    with pytest.raises(KeyError):
        imports.get_spec("unknown")


def test_parse_csv_handles_bom_gbk_quotes_and_blank_rows():
    data = "\ufeffplatform_uid,nickname,followers\na1,老李,100\n\"a2\",\"昵称,带逗号\",200\n\n".encode("utf-8")
    rows = imports.parse_csv_bytes(data)
    assert rows[0][0] == "platform_uid"  # BOM 已去除
    assert rows[1] == ["a1", "老李", "100"]
    assert rows[2] == ["a2", "昵称,带逗号", "200"]
    assert len(rows) == 3  # 尾部空行被裁剪

    gbk = "platform_uid,nickname\na1,复古大教官\n".encode("gbk")
    assert imports.parse_csv_bytes(gbk)[1] == ["a1", "复古大教官"]

    with pytest.raises(imports.ImportFileError):
        imports.parse_csv_bytes(b"a,b\x00c\n")


def test_parse_xlsx_and_dispatch_by_suffix():
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["platform_uid", "nickname", "followers", "publish_time"])
    ws.append(["a1", "老李", 1234, None])
    ws.append(["a2", "老张", 12.5, "2026-12-20 08:00:00"])
    buffer = io.BytesIO()
    wb.save(buffer)
    rows = imports.parse_xlsx_bytes(buffer.getvalue())
    assert rows[0] == ["platform_uid", "nickname", "followers", "publish_time"]
    assert rows[1] == ["a1", "老李", "1234", ""]
    assert rows[2] == ["a2", "老张", "12.5", "2026-12-20 08:00:00"]

    assert imports.parse_table("x.CSV", b"a,b\n1,2\n")[1] == ["1", "2"]
    with pytest.raises(imports.ImportFileError) as bad_ext:
        imports.parse_table("legacy.xls", b"whatever")
    assert ".xlsx" in str(bad_ext.value)
    with pytest.raises(imports.ImportFileError):
        imports.parse_table("broken.xlsx", b"not-a-zip")


def test_field_parsers_cover_edges():
    assert imports._parse_int(None, field="x") is None
    assert imports._parse_int("1,234", field="x") == 1234
    assert imports._parse_int(" 42 ", field="x") == 42
    with pytest.raises(imports.FieldError):
        imports._parse_int("12.5", field="x")
    with pytest.raises(imports.FieldError):
        imports._parse_int("abc", field="x")
    with pytest.raises(imports.FieldError):
        imports._parse_int("-1", field="x")
    with pytest.raises(imports.FieldError):
        imports._parse_int("86401", field="x", maximum=86400)

    assert imports._parse_enum("  ME ", field="role", allowed=("me", "benchmark")) == "me"
    with pytest.raises(imports.FieldError):
        imports._parse_enum("boss", field="role", allowed=("me", "benchmark"))

    assert imports._parse_bool("是", field="b") is True
    assert imports._parse_bool("0", field="b") is False
    assert imports._parse_bool(None, field="b") is None
    with pytest.raises(imports.FieldError):
        imports._parse_bool("maybe", field="b")

    # 无时区时间按 Asia/Shanghai 解析并转 UTC
    parsed = imports._parse_datetime("2026-12-20 19:30", field="t")
    assert parsed.isoformat() == "2026-12-20T11:30:00+00:00"
    assert imports._parse_datetime("2026-12-21", field="t").isoformat() == "2026-12-20T16:00:00+00:00"
    assert imports._parse_datetime("2026/12/20 08:00:00", field="t").isoformat() == "2026-12-20T00:00:00+00:00"
    assert imports._parse_datetime("2026-12-20T00:00:00Z", field="t").isoformat() == "2026-12-20T00:00:00+00:00"
    with pytest.raises(imports.FieldError):
        imports._parse_datetime("昨天下午", field="t")

    assert imports._parse_hashtags("#家装, 装修避坑 家装") == ["家装", "装修避坑"]
    assert imports._parse_hashtags(None) == []
    with pytest.raises(imports.FieldError):
        imports._parse_hashtags(",".join(f"t{i}" for i in range(31)))
    with pytest.raises(imports.FieldError):
        imports._parse_hashtags("x" * 51)

    assert imports._normalize_header(" Ｓｅｃ＿Ｕｉｄ ") == "secuid"


def test_row_validators_required_fields_and_limits():
    with pytest.raises(imports.FieldError) as e:
        imports._validate_account_row({"platform_uid": None, "nickname": "n"})
    assert e.value.field == "platform_uid"
    with pytest.raises(imports.FieldError) as e:
        imports._validate_account_row({"platform_uid": "u", "nickname": None})
    assert e.value.field == "nickname"
    ok = imports._validate_account_row({"platform_uid": "u", "nickname": "昵称", "followers": "10", "role": None, "track": None})
    assert ok["followers"] == 10 and ok["role"] is None

    with pytest.raises(imports.FieldError) as e:
        imports._validate_work_row({"platform_work_id": "w", "account_platform_uid": None})
    assert e.value.field == "account_platform_uid"
    with pytest.raises(imports.FieldError) as e:
        imports._validate_comment_row({"work_platform_work_id": "w", "platform_comment_id": "c1", "content": None})
    assert e.value.field == "content"
    with pytest.raises(imports.FieldError) as e:
        imports._validate_comment_row(
            {"work_platform_work_id": "w", "platform_comment_id": "c1", "content": "x", "parent_platform_comment_id": "c1"}
        )
    assert e.value.field == "parent_platform_comment_id"
