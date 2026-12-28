"""手动与 CSV/Excel 导入通道（T1-F5）。

- 三类固定模板：accounts（账号）/ works（作品）/ comments（评论）；表头兼容常见别名与全半角/大小写差异；
- 解析：CSV（UTF-8 BOM / UTF-8 / GB18030）与 XLSX（openpyxl 只读），三种数据类型分别校验；
- 校验：表头缺必填列或任一行不合法 → **整批拒绝**（不写任何行），返回行级错误清单（最多 200 条）；
  文件内重复主键亦视为行级错误；
- 写入：单事务幂等 upsert；新行 `source='import'`，已存在行保留原 `source`；空单元格不覆盖已有非空值；
- 关联校验：作品必须关联已存在的账号（按 sec_uid），评论必须关联已存在的作品（按 platform_work_id）；
  赛道按名称匹配，不存在则自动创建。
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Iterable
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_ROWS = 5000
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ERRORS = 200
SUPPORTED_SUFFIXES = (".csv", ".xlsx")


class ImportFileError(ValueError):
    """文件级错误（不可读、空文件、扩展名不支持、超过行数/大小上限）。"""


class ImportValidationError(ValueError):
    """校验失败（整批拒绝）：携带行级错误清单。"""

    def __init__(self, kind: str, total_rows: int, errors: list[dict[str, Any]], total_errors: int | None = None) -> None:
        self.kind = kind
        self.total_rows = total_rows
        self.errors = errors[:MAX_ERRORS]
        self.total_errors = total_errors if total_errors is not None else len(errors)
        super().__init__(
            f"导入校验失败：共 {self.total_errors} 处错误（展示前 {len(self.errors)} 条），整批未写入"
        )

    def to_details(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "total_rows": self.total_rows,
            "error_count": self.total_errors,
            "errors": self.errors,
        }

    def to_errors_text(self) -> str:
        return "; ".join(
            f"第{item['row']}行{('·' + item['field']) if item.get('field') else ''}: {item['message']}"
            for item in self.errors[:20]
        )


class FieldError(ValueError):
    """单字段校验错误。"""

    def __init__(self, field_name: str, message: str) -> None:
        self.field = field_name
        self.message = message
        super().__init__(f"{field_name}：{message}")


@dataclass(frozen=True)
class ColumnSpec:
    name: str
    required: bool
    description: str
    example: str
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class KindSpec:
    kind: str
    label: str
    description: str
    columns: tuple[ColumnSpec, ...]
    notes: tuple[str, ...]
    key_fields: tuple[str, ...]


KINDS: dict[str, KindSpec] = {
    "accounts": KindSpec(
        kind="accounts",
        label="账号",
        description="批量导入对标/我的账号基础资料；按 platform_uid（sec_uid）幂等 upsert，新账号 source=import。",
        columns=(
            ColumnSpec("platform_uid", True, "抖音 sec_uid（唯一标识，也可填主页链接中的 sec_uid）", "MS4wLjABAAAAexample", ("sec_uid", "uid", "用户id")),
            ColumnSpec("nickname", True, "账号昵称", "复古大教官", ("昵称", "账号昵称", "name")),
            ColumnSpec("douyin_id", False, "抖音号（对外展示 ID）", "laowang0712", ("抖音号",)),
            ColumnSpec("followers", False, "粉丝数（非负整数）", "68361", ("粉丝数", "粉丝")),
            ColumnSpec("total_likes", False, "获赞数（非负整数）", "26281", ("获赞数", "获赞")),
            ColumnSpec("works_count", False, "作品数（非负整数）", "8", ("作品数",)),
            ColumnSpec("following_count", False, "关注数（非负整数）", "120", ("关注数",)),
            ColumnSpec("role", False, "角色：me / benchmark / cross / observe / dropped（默认 benchmark；me 至多一个）", "benchmark", ("角色",)),
            ColumnSpec("track", False, "赛道名称（不存在时自动创建并关联）", "家装改造", ("赛道",)),
            ColumnSpec("note", False, "备注（≤500 字）", "重点拆解对标", ("备注",)),
            ColumnSpec("bio", False, "简介（≤2000 字）", "专注家装避坑 12 年", ("简介",)),
        ),
        notes=(
            "platform_uid 与 nickname 为必填列；其余列可整列省略。",
            "同一文件内 platform_uid 重复会被判为行级错误（整批拒绝）。",
            "已存在的账号再次导入视为更新：空单元格不会清空已有值，原 source 保持不变。",
            "role=me 至多一个；若账号库已有其他 me 账号，需要在账号页先调整。",
        ),
        key_fields=("platform_uid",),
    ),
    "works": KindSpec(
        kind="works",
        label="作品",
        description="批量导入作品及其当期互动数；按 platform_work_id 幂等 upsert，新作品 source=import。",
        columns=(
            ColumnSpec("platform_work_id", True, "抖音作品 ID（aweme_id）", "7430726516528401698", ("aweme_id", "作品id", "video_id")),
            ColumnSpec("account_platform_uid", True, "作者账号 sec_uid（需已存在于账号库）", "MS4wLjABAAAAexample", ("sec_uid", "author_sec_uid", "作者sec_uid", "作者账号")),
            ColumnSpec("title", False, "作品标题（≤500 字）", "装修避坑指南：预算翻倍的五个细节", ("标题",)),
            ColumnSpec("description", False, "作品文案（≤5000 字）", "三个常见增项，看完少花五万", ("文案", "描述")),
            ColumnSpec("hashtags", False, "话题标签（逗号/空格分隔，# 可省略，最多 30 个）", "家装,装修避坑", ("话题", "话题标签", "tags")),
            ColumnSpec("work_type", False, "作品类型：video / image / other（默认 video）", "video", ("作品类型", "类型")),
            ColumnSpec("duration_sec", False, "时长（秒，0–86400 整数）", "45", ("时长", "时长秒")),
            ColumnSpec("publish_time", False, "发布时间（YYYY-MM-DD / YYYY-MM-DD HH:MM[:SS] / ISO8601，无时区按 Asia/Shanghai）", "2026-12-20 19:30:00", ("发布时间",)),
            ColumnSpec("digg", False, "点赞数（非负整数）", "1200", ("点赞", "点赞数", "likes")),
            ColumnSpec("comment_count", False, "评论数（非负整数）", "80", ("评论", "评论数", "comments")),
            ColumnSpec("collect_count", False, "收藏数（非负整数）", "300", ("收藏", "收藏数", "collects")),
            ColumnSpec("share_count", False, "分享数（非负整数）", "40", ("分享", "分享数", "shares")),
            ColumnSpec("play_count", False, "播放数（非负整数，可空）", "", ("播放", "播放数", "plays")),
            ColumnSpec("share_url", False, "作品链接", "https://www.douyin.com/video/7430726516528401698", ("作品链接", "链接")),
            ColumnSpec("cover_url", False, "封面链接", "", ("封面", "封面链接")),
        ),
        notes=(
            "platform_work_id 与 account_platform_uid 为必填列；作者账号不存在该行报错（整批拒绝），请先导入/采集账号。",
            "同一文件内 platform_work_id 重复会被判为行级错误。",
            "已存在的作品再次导入视为更新：空单元格不覆盖已有值，原 source 保持不变；互动数为空不覆盖。",
            "导入的作品进入 works 表，指标状态为「待指标」，可后续在作品详情手动重算指标。",
        ),
        key_fields=("platform_work_id",),
    ),
    "comments": KindSpec(
        kind="comments",
        label="评论",
        description="批量导入主评论与二级回复；按 (work_id, platform_comment_id) 幂等 upsert，新评论 source=import。",
        columns=(
            ColumnSpec("work_platform_work_id", True, "所属作品 ID（aweme_id，需已存在于作品库）", "7430726516528401698", ("platform_work_id", "aweme_id", "作品id")),
            ColumnSpec("platform_comment_id", True, "评论 ID（唯一）", "7412345678901234567", ("comment_id", "评论id")),
            ColumnSpec("content", True, "评论内容（≤5000 字）", "求一份完整报价清单", ("评论内容", "评论")),
            ColumnSpec("parent_platform_comment_id", False, "父评论 ID（留空为主评论；不能等于本条评论 ID）", "", ("parent_id", "父评论id")),
            ColumnSpec("author_name", False, "评论者昵称", "装修小白", ("昵称", "作者", "评论者")),
            ColumnSpec("digg_count", False, "评论点赞数（非负整数）", "1860", ("点赞", "点赞数")),
            ColumnSpec("reply_count", False, "回复数（非负整数）", "12", ("回复数",)),
            ColumnSpec("ip_location", False, "IP 属地", "上海", ("ip属地", "属地")),
            ColumnSpec("publish_time", False, "评论时间（YYYY-MM-DD / YYYY-MM-DD HH:MM[:SS] / ISO8601）", "2026-12-21 09:15:00", ("发布时间",)),
            ColumnSpec("is_author_reply", False, "是否作者本人回复：true/false/1/0/是/否（默认 false）", "false", ("作者回复",)),
        ),
        notes=(
            "work_platform_work_id / platform_comment_id / content 为必填列；所属作品不存在该行报错（整批拒绝）。",
            "同一文件内 (work_platform_work_id, platform_comment_id) 重复会被判为行级错误。",
            "二级回复通过 parent_platform_comment_id 关联父评论 ID；parent_id 等于自身 ID 会被判为非法。",
            "已存在的评论再次导入视为更新：内容覆盖，空单元格不覆盖已有值，原 source 保持不变。",
        ),
        key_fields=("work_platform_work_id", "platform_comment_id"),
    ),
}

_GENERIC_ALIASES = ("kind", "label", "description", "columns", "notes", "filename")


def get_spec(kind: str) -> KindSpec:
    spec = KINDS.get(kind)
    if spec is None:
        raise KeyError(kind)
    return spec


def template_filename(kind: str) -> str:
    return f"tracklens_{kind}_template.csv"


def templates_metadata() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for spec in KINDS.values():
        result.append(
            {
                "kind": spec.kind,
                "label": spec.label,
                "description": spec.description,
                "filename": template_filename(spec.kind),
                "columns": [
                    {"name": c.name, "required": c.required, "description": c.description, "example": c.example}
                    for c in spec.columns
                ],
                "notes": list(spec.notes),
            }
        )
    return result


def _csv_line(values: Iterable[str]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(list(values))
    return buffer.getvalue()


def build_template_csv(kind: str) -> str:
    """生成模板 CSV 文本（表头 + 示例行）：UTF-8 BOM 由 API 层添加以兼容 Excel。"""
    spec = get_spec(kind)
    header = [c.name for c in spec.columns]
    example = [c.example for c in spec.columns]
    return _csv_line(header) + _csv_line(example)


# --------------------------------------------------------------------------- 解析


def _normalize_header(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    return re.sub(r"[\s_\-]+", "", text).strip().lower()


def _cell_to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, int):
        return str(value)
    return str(value).strip()


def _decode_csv(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ImportFileError("CSV 编码无法识别（请使用 UTF-8 或 GBK/GB18030）")


def parse_csv_bytes(data: bytes) -> list[list[str]]:
    text = _decode_csv(data)
    if "\x00" in text:
        raise ImportFileError("CSV 内容包含空字节，疑似二进制文件")
    rows = [[cell.strip() for cell in row] for row in csv.reader(io.StringIO(text))]
    while rows and not any(rows[-1]):
        rows.pop()
    return rows


def parse_xlsx_bytes(data: bytes) -> list[list[str]]:
    try:
        from openpyxl import load_workbook
    except ImportError:  # pragma: no cover - requirements.txt 已包含 openpyxl
        raise ImportFileError("服务端未安装 openpyxl，无法解析 Excel 文件") from None
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001
        raise ImportFileError(f"Excel 文件无法解析：{type(exc).__name__}") from None
    try:
        sheet = workbook.worksheets[0]
        rows: list[list[str]] = []
        for index, row in enumerate(sheet.iter_rows(values_only=True)):
            rows.append([_cell_to_text(cell) for cell in row])
            if index > MAX_ROWS + 1:
                raise ImportFileError(f"行数超过上限（最多 {MAX_ROWS} 行数据）")
        while rows and not any(rows[-1]):
            rows.pop()
        return rows
    finally:
        workbook.close()


def parse_table(filename: str, data: bytes) -> list[list[str]]:
    name = (filename or "").lower().strip()
    if name.endswith(".csv"):
        return parse_csv_bytes(data)
    if name.endswith(".xlsx"):
        return parse_xlsx_bytes(data)
    raise ImportFileError("仅支持 .csv 与 .xlsx 文件（.xls 旧格式请另存为 .xlsx 或 CSV）")


# --------------------------------------------------------------------------- 字段解析辅助


def _text(value: str | None, *, field: str, max_len: int) -> str | None:
    if value is None:
        return None
    if len(value) > max_len:
        raise FieldError(field, f"长度不能超过 {max_len} 个字符（当前 {len(value)}）")
    return value


def _parse_int(value: str | None, *, field: str, minimum: int = 0, maximum: int | None = None) -> int | None:
    if value is None:
        return None
    text = value.strip().replace(",", "").replace("，", "")
    if not re.fullmatch(r"[+-]?\d+", text):
        raise FieldError(field, f"必须是整数（收到「{value[:30]}」）")
    number = int(text)
    if number < minimum:
        raise FieldError(field, f"不能小于 {minimum}")
    if maximum is not None and number > maximum:
        raise FieldError(field, f"不能大于 {maximum}")
    return number


def _parse_enum(value: str | None, *, field: str, allowed: tuple[str, ...]) -> str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized not in allowed:
        raise FieldError(field, f"取值必须是 {' / '.join(allowed)} 之一（收到「{value[:30]}」）")
    return normalized


def _parse_datetime(value: str | None, *, field: str) -> datetime | None:
    if value is None:
        return None
    text = value.strip().replace("/", "-")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise FieldError(field, "时间格式无法识别（支持 YYYY-MM-DD / YYYY-MM-DD HH:MM[:SS] / ISO8601）") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(timezone.utc)


_TRUE_VALUES = {"true", "1", "yes", "y", "是", "真"}
_FALSE_VALUES = {"false", "0", "no", "n", "否", "假"}


def _parse_bool(value: str | None, *, field: str) -> bool | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in _TRUE_VALUES:
        return True
    if normalized in _FALSE_VALUES:
        return False
    raise FieldError(field, f"布尔值必须是 true/false/1/0/是/否（收到「{value[:30]}」）")


def _parse_hashtags(value: str | None, *, field: str = "hashtags") -> list[str]:
    if value is None:
        return []
    tags: list[str] = []
    for raw in re.split(r"[,，、;；\s]+", value.strip()):
        tag = raw.strip().lstrip("#").strip()
        if not tag:
            continue
        if len(tag) > 50:
            raise FieldError(field, f"单个话题不能超过 50 个字符（「{tag[:20]}…」）")
        if tag not in tags:
            tags.append(tag)
    if len(tags) > 30:
        raise FieldError(field, "话题最多 30 个")
    return tags


# --------------------------------------------------------------------------- 行校验


def _validate_account_row(raw: dict[str, str | None]) -> dict[str, Any]:
    uid = raw.get("platform_uid")
    if not uid:
        raise FieldError("platform_uid", "不能为空")
    _text(uid, field="platform_uid", max_len=128)
    nickname = raw.get("nickname")
    if not nickname:
        raise FieldError("nickname", "不能为空")
    _text(nickname, field="nickname", max_len=200)
    return {
        "platform_uid": uid,
        "nickname": nickname,
        "douyin_id": _text(raw.get("douyin_id"), field="douyin_id", max_len=100),
        "bio": _text(raw.get("bio"), field="bio", max_len=2000),
        "followers": _parse_int(raw.get("followers"), field="followers"),
        "total_likes": _parse_int(raw.get("total_likes"), field="total_likes"),
        "works_count": _parse_int(raw.get("works_count"), field="works_count", maximum=10_000_000),
        "following_count": _parse_int(raw.get("following_count"), field="following_count"),
        "role": _parse_enum(raw.get("role"), field="role", allowed=("me", "benchmark", "cross", "observe", "dropped")),
        "track": _text(raw.get("track"), field="track", max_len=100),
        "note": _text(raw.get("note"), field="note", max_len=500),
    }


def _validate_work_row(raw: dict[str, str | None]) -> dict[str, Any]:
    pid = raw.get("platform_work_id")
    if not pid:
        raise FieldError("platform_work_id", "不能为空")
    _text(pid, field="platform_work_id", max_len=64)
    account_uid = raw.get("account_platform_uid")
    if not account_uid:
        raise FieldError("account_platform_uid", "不能为空")
    _text(account_uid, field="account_platform_uid", max_len=128)
    return {
        "platform_work_id": pid,
        "account_platform_uid": account_uid,
        "title": _text(raw.get("title"), field="title", max_len=500),
        "description": _text(raw.get("description"), field="description", max_len=5000),
        "hashtags": _parse_hashtags(raw.get("hashtags")),
        "work_type": _parse_enum(raw.get("work_type"), field="work_type", allowed=("video", "image", "other")),
        "duration_sec": _parse_int(raw.get("duration_sec"), field="duration_sec", maximum=86_400),
        "publish_time": _parse_datetime(raw.get("publish_time"), field="publish_time"),
        "digg": _parse_int(raw.get("digg"), field="digg"),
        "comment_count": _parse_int(raw.get("comment_count"), field="comment_count", maximum=2_000_000_000),
        "collect_count": _parse_int(raw.get("collect_count"), field="collect_count"),
        "share_count": _parse_int(raw.get("share_count"), field="share_count"),
        "play_count": _parse_int(raw.get("play_count"), field="play_count"),
        "share_url": _text(raw.get("share_url"), field="share_url", max_len=1000),
        "cover_url": _text(raw.get("cover_url"), field="cover_url", max_len=1000),
    }


def _validate_comment_row(raw: dict[str, str | None]) -> dict[str, Any]:
    work_pid = raw.get("work_platform_work_id")
    if not work_pid:
        raise FieldError("work_platform_work_id", "不能为空")
    _text(work_pid, field="work_platform_work_id", max_len=64)
    cid = raw.get("platform_comment_id")
    if not cid:
        raise FieldError("platform_comment_id", "不能为空")
    _text(cid, field="platform_comment_id", max_len=64)
    content = raw.get("content")
    if not content:
        raise FieldError("content", "不能为空")
    _text(content, field="content", max_len=5000)
    parent_id = _text(raw.get("parent_platform_comment_id"), field="parent_platform_comment_id", max_len=64)
    if parent_id is not None and parent_id == cid:
        raise FieldError("parent_platform_comment_id", "父评论 ID 不能等于自身评论 ID")
    return {
        "work_platform_work_id": work_pid,
        "platform_comment_id": cid,
        "content": content,
        "parent_platform_comment_id": parent_id,
        "author_name": _text(raw.get("author_name"), field="author_name", max_len=200),
        "digg_count": _parse_int(raw.get("digg_count"), field="digg_count"),
        "reply_count": _parse_int(raw.get("reply_count"), field="reply_count", maximum=2_000_000_000),
        "ip_location": _text(raw.get("ip_location"), field="ip_location", max_len=100),
        "publish_time": _parse_datetime(raw.get("publish_time"), field="publish_time"),
        "is_author_reply": _parse_bool(raw.get("is_author_reply"), field="is_author_reply"),
    }


_VALIDATORS = {
    "accounts": _validate_account_row,
    "works": _validate_work_row,
    "comments": _validate_comment_row,
}


# --------------------------------------------------------------------------- 解析 + 校验


def _canonical_columns(spec: KindSpec, header_row: list[str]) -> tuple[dict[str, int], list[dict[str, Any]]]:
    alias_map: dict[str, str] = {}
    for column in spec.columns:
        alias_map[_normalize_header(column.name)] = column.name
        for alias in column.aliases:
            alias_map[_normalize_header(alias)] = column.name
    canonical: dict[str, int] = {}
    errors: list[dict[str, Any]] = []
    for index, raw_header in enumerate(header_row):
        normalized = _normalize_header(raw_header)
        if not normalized:
            continue
        target = alias_map.get(normalized)
        if target is None:
            continue  # 未知列忽略（兼容第三方导出附加列）
        if target in canonical:
            errors.append(
                {
                    "row": 1,
                    "field": target,
                    "message": f"表头存在重复列（「{raw_header}」与「{header_row[canonical[target]]}」都映射到 {target}）",
                    "value": raw_header[:100],
                }
            )
            continue
        canonical[target] = index
    missing = [column.name for column in spec.columns if column.required and column.name not in canonical]
    if missing:
        errors.append(
            {
                "row": 1,
                "field": ",".join(missing),
                "message": "缺少必填列：" + "、".join(missing),
                "value": None,
            }
        )
    return canonical, errors


def parse_and_validate(conn: Any, kind: str, filename: str, data: bytes) -> tuple[list[dict[str, Any]], int]:
    """解析文件并完成全部校验；返回 (规范化后的行列表, 原始数据行数)。失败抛 ImportValidationError / ImportFileError。"""
    spec = get_spec(kind)
    if not data:
        raise ImportFileError("上传文件为空")
    if len(data) > MAX_FILE_BYTES:
        raise ImportFileError(f"文件超过大小上限（{MAX_FILE_BYTES // (1024 * 1024)} MB）")
    table = parse_table(filename, data)
    if not table or not any(table[0]):
        raise ImportFileError("文件缺少表头行")
    canonical, header_errors = _canonical_columns(spec, table[0])
    data_rows = [
        (line_no, row)
        for line_no, row in enumerate(table[1:], start=2)
        if any(str(cell).strip() for cell in row)
    ]
    total_rows = len(data_rows)
    if total_rows == 0:
        raise ImportFileError("文件没有数据行")
    if total_rows > MAX_ROWS:
        raise ImportFileError(f"数据行超过上限（{total_rows} 行 > {MAX_ROWS} 行），请分批导入")
    if header_errors:
        raise ImportValidationError(kind, total_rows, header_errors, total_errors=len(header_errors))

    validator = _VALIDATORS[kind]
    errors: list[dict[str, Any]] = []
    parsed: list[tuple[int, dict[str, Any]]] = []
    seen_keys: dict[tuple[str, ...], int] = {}
    for line_no, row in data_rows:
        raw: dict[str, str | None] = {}
        for column in spec.columns:
            index = canonical.get(column.name)
            value = ""
            if index is not None and index < len(row):
                value = str(row[index]).strip()
            raw[column.name] = value or None
        try:
            item = validator(raw)
        except FieldError as exc:
            errors.append(
                {
                    "row": line_no,
                    "field": exc.field,
                    "message": exc.message,
                    "value": (raw.get(exc.field) or "")[:100] or None,
                }
            )
            continue
        key = tuple(str(item[k]) for k in spec.key_fields)
        if key in seen_keys:
            first_line = seen_keys[key]
            errors.append(
                {
                    "row": line_no,
                    "field": spec.key_fields[0],
                    "message": f"文件内重复：与第 {first_line} 行的 {'+'.join(spec.key_fields)} 相同",
                    "value": " / ".join(key)[:100],
                }
            )
            continue
        seen_keys[key] = line_no
        parsed.append((line_no, item))

    # 跨表关联校验与业务约束（失败行单独记录，不再重复检查已出错的行）
    error_lines = {item["row"] for item in errors}
    if kind == "accounts":
        me_rows: list[tuple[int, dict[str, Any]]] = [(line, item) for line, item in parsed if item["role"] == "me"]
        if len(me_rows) > 1:
            for line, item in me_rows[1:]:
                errors.append(
                    {
                        "row": line,
                        "field": "role",
                        "message": f"文件内 role=me 至多一个（与第 {me_rows[0][0]} 行冲突）",
                        "value": "me",
                    }
                )
                error_lines.add(line)
        if len(me_rows) == 1:
            line, item = me_rows[0]
            existing_me = conn.execute(
                "SELECT platform_uid FROM accounts WHERE role = 'me' AND platform_uid <> %s LIMIT 1",
                (item["platform_uid"],),
            ).fetchone()
            if existing_me is not None:
                errors.append(
                    {
                        "row": line,
                        "field": "role",
                        "message": "账号库已存在其他「我的账号」，请先在账号页调整角色后再导入",
                        "value": "me",
                    }
                )
                error_lines.add(line)
    elif kind == "works":
        uids = {item["account_platform_uid"] for line, item in parsed if line not in error_lines}
        existing = set()
        if uids:
            rows = conn.execute(
                "SELECT platform_uid FROM accounts WHERE platform = 'douyin' AND platform_uid = ANY(%s)",
                (list(uids),),
            ).fetchall()
            existing = {row[0] for row in rows}
        for line, item in parsed:
            if line in error_lines:
                continue
            if item["account_platform_uid"] not in existing:
                errors.append(
                    {
                        "row": line,
                        "field": "account_platform_uid",
                        "message": f"作者账号不存在：{item['account_platform_uid']}（请先在账号池添加/导入该账号）",
                        "value": item["account_platform_uid"][:100],
                    }
                )
                error_lines.add(line)
    elif kind == "comments":
        work_pids = {item["work_platform_work_id"] for line, item in parsed if line not in error_lines}
        work_map: dict[str, str] = {}
        if work_pids:
            rows = conn.execute(
                "SELECT platform_work_id, id::text FROM works WHERE platform = 'douyin' AND platform_work_id = ANY(%s)",
                (list(work_pids),),
            ).fetchall()
            work_map = {row[0]: row[1] for row in rows}
        for line, item in parsed:
            if line in error_lines:
                continue
            if item["work_platform_work_id"] not in work_map:
                errors.append(
                    {
                        "row": line,
                        "field": "work_platform_work_id",
                        "message": f"所属作品不存在：{item['work_platform_work_id']}（请先导入或采集该作品）",
                        "value": item["work_platform_work_id"][:100],
                    }
                )
                error_lines.add(line)

    if errors:
        errors.sort(key=lambda item: (item["row"], str(item.get("field") or "")))
        raise ImportValidationError(kind, total_rows, errors, total_errors=len(errors))
    return [item for _line, item in parsed], total_rows


# --------------------------------------------------------------------------- 写入


def _resolve_track_id(conn: Any, name: str | None, cache: dict[str, str | None]) -> str | None:
    if not name:
        return None
    if name in cache:
        return cache[name]
    row = conn.execute("SELECT id::text FROM tracks WHERE name = %s", (name,)).fetchone()
    if row is None:
        row = conn.execute(
            "INSERT INTO tracks (name) VALUES (%s) ON CONFLICT (name) DO UPDATE SET name = EXCLUDED.name RETURNING id::text",
            (name,),
        ).fetchone()
    track_id = str(row[0])
    cache[name] = track_id
    return track_id


def _write_accounts(conn: Any, rows: list[dict[str, Any]]) -> tuple[int, int, list[str]]:
    created = updated = 0
    track_cache: dict[str, str | None] = {}
    created_tracks: list[str] = []
    for item in rows:
        if item["track"] and item["track"] not in track_cache:
            existed = conn.execute("SELECT 1 FROM tracks WHERE name = %s", (item["track"],)).fetchone()
            if existed is None:
                created_tracks.append(item["track"])
        track_id = _resolve_track_id(conn, item["track"], track_cache)
        row = conn.execute(
            """
            INSERT INTO accounts
                (platform, platform_uid, nickname, douyin_id, bio, followers, following_count, total_likes,
                 works_count, role, track_id, note, source, build_status)
            VALUES ('douyin', %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, 'benchmark'), %s, %s, 'import', 'ready')
            ON CONFLICT (platform, platform_uid) DO UPDATE SET
                nickname = EXCLUDED.nickname,
                douyin_id = COALESCE(EXCLUDED.douyin_id, accounts.douyin_id),
                bio = COALESCE(EXCLUDED.bio, accounts.bio),
                followers = COALESCE(EXCLUDED.followers, accounts.followers),
                following_count = COALESCE(EXCLUDED.following_count, accounts.following_count),
                total_likes = COALESCE(EXCLUDED.total_likes, accounts.total_likes),
                works_count = COALESCE(EXCLUDED.works_count, accounts.works_count),
                role = COALESCE(%s, accounts.role),
                track_id = COALESCE(%s, accounts.track_id),
                note = COALESCE(%s, accounts.note)
            RETURNING (xmax = 0) AS inserted
            """,
            (
                item["platform_uid"],
                item["nickname"],
                item["douyin_id"],
                item["bio"],
                item["followers"],
                item["following_count"],
                item["total_likes"],
                item["works_count"],
                item["role"],
                track_id,
                item["note"],
                item["role"],
                track_id,
                item["note"],
            ),
        ).fetchone()
        if row[0]:
            created += 1
        else:
            updated += 1
    return created, updated, created_tracks


def _write_works(conn: Any, rows: list[dict[str, Any]]) -> tuple[int, int, list[str]]:
    created = updated = 0
    uids = list({item["account_platform_uid"] for item in rows})
    account_rows = conn.execute(
        "SELECT platform_uid, id::text FROM accounts WHERE platform = 'douyin' AND platform_uid = ANY(%s)",
        (uids,),
    ).fetchall()
    account_map = {row[0]: row[1] for row in account_rows}
    for item in rows:
        account_id = account_map.get(item["account_platform_uid"])
        if account_id is None:  # 校验阶段已拦截；此处兜底防并发删除
            raise ImportValidationError(
                "works",
                1,
                [
                    {
                        "row": 0,
                        "field": "account_platform_uid",
                        "message": f"作者账号不存在：{item['account_platform_uid']}",
                        "value": item["account_platform_uid"][:100],
                    }
                ],
                1,
            )
        row = conn.execute(
            """
            INSERT INTO works
                (platform, platform_work_id, account_id, work_type, title, description, hashtags,
                 duration_sec, publish_time, cover_url, share_url, digg, comment_count, collect_count,
                 share_count, play_count, source, raw)
            VALUES ('douyin', %s, %s, COALESCE(%s, 'video'), %s, %s, %s, %s, %s, %s, %s,
                    COALESCE(%s, 0), COALESCE(%s, 0), COALESCE(%s, 0), COALESCE(%s, 0), %s, 'import', '{}'::jsonb)
            ON CONFLICT (platform, platform_work_id) DO UPDATE SET
                work_type = COALESCE(%s, works.work_type),
                title = COALESCE(EXCLUDED.title, works.title),
                description = COALESCE(EXCLUDED.description, works.description),
                hashtags = CASE WHEN cardinality(EXCLUDED.hashtags) > 0 THEN EXCLUDED.hashtags ELSE works.hashtags END,
                duration_sec = COALESCE(EXCLUDED.duration_sec, works.duration_sec),
                publish_time = COALESCE(EXCLUDED.publish_time, works.publish_time),
                cover_url = COALESCE(EXCLUDED.cover_url, works.cover_url),
                share_url = COALESCE(EXCLUDED.share_url, works.share_url),
                digg = COALESCE(%s, works.digg),
                comment_count = COALESCE(%s, works.comment_count),
                collect_count = COALESCE(%s, works.collect_count),
                share_count = COALESCE(%s, works.share_count),
                play_count = COALESCE(%s, works.play_count)
            RETURNING (xmax = 0) AS inserted
            """,
            (
                item["platform_work_id"],
                account_id,
                item["work_type"],
                item["title"],
                item["description"],
                item["hashtags"],
                item["duration_sec"],
                item["publish_time"],
                item["cover_url"],
                item["share_url"],
                item["digg"],
                item["comment_count"],
                item["collect_count"],
                item["share_count"],
                item["play_count"],
                item["work_type"],
                item["digg"],
                item["comment_count"],
                item["collect_count"],
                item["share_count"],
                item["play_count"],
            ),
        ).fetchone()
        if row[0]:
            created += 1
        else:
            updated += 1
    return created, updated, []


def _write_comments(conn: Any, rows: list[dict[str, Any]]) -> tuple[int, int, list[str]]:
    created = updated = 0
    pids = list({item["work_platform_work_id"] for item in rows})
    work_rows = conn.execute(
        "SELECT platform_work_id, id::text FROM works WHERE platform = 'douyin' AND platform_work_id = ANY(%s)",
        (pids,),
    ).fetchall()
    work_map = {row[0]: row[1] for row in work_rows}
    for item in rows:
        work_id = work_map.get(item["work_platform_work_id"])
        if work_id is None:
            raise ImportValidationError(
                "comments",
                1,
                [
                    {
                        "row": 0,
                        "field": "work_platform_work_id",
                        "message": f"所属作品不存在：{item['work_platform_work_id']}",
                        "value": item["work_platform_work_id"][:100],
                    }
                ],
                1,
            )
        row = conn.execute(
            """
            INSERT INTO comments
                (platform, platform_comment_id, work_id, parent_id, author_name, content, digg_count,
                 reply_count, ip_location, publish_time, is_author_reply, source, fetched_at)
            VALUES ('douyin', %s, %s, %s, %s, %s, COALESCE(%s, 0), COALESCE(%s, 0), %s, %s,
                    COALESCE(%s, false), 'import', now())
            ON CONFLICT (work_id, platform_comment_id) DO UPDATE SET
                parent_id = COALESCE(EXCLUDED.parent_id, comments.parent_id),
                author_name = COALESCE(EXCLUDED.author_name, comments.author_name),
                content = EXCLUDED.content,
                digg_count = COALESCE(%s, comments.digg_count),
                reply_count = COALESCE(%s, comments.reply_count),
                ip_location = COALESCE(EXCLUDED.ip_location, comments.ip_location),
                publish_time = COALESCE(EXCLUDED.publish_time, comments.publish_time),
                is_author_reply = COALESCE(%s, comments.is_author_reply)
            RETURNING (xmax = 0) AS inserted
            """,
            (
                item["platform_comment_id"],
                work_id,
                item["parent_platform_comment_id"],
                item["author_name"],
                item["content"],
                item["digg_count"],
                item["reply_count"],
                item["ip_location"],
                item["publish_time"],
                item["is_author_reply"],
                item["digg_count"],
                item["reply_count"],
                item["is_author_reply"],
            ),
        ).fetchone()
        if row[0]:
            created += 1
        else:
            updated += 1
    return created, updated, []


_WRITERS = {"accounts": _write_accounts, "works": _write_works, "comments": _write_comments}


def run_import(conn: Any, kind: str, filename: str, data: bytes) -> dict[str, Any]:
    """解析 → 校验 → 单事务幂等写入；任一行不合法则整批拒绝。"""
    spec = get_spec(kind)
    rows, total_rows = parse_and_validate(conn, kind, filename, data)
    with conn.transaction():
        created, updated, created_tracks = _WRITERS[kind](conn, rows)
    result: dict[str, Any] = {
        "kind": kind,
        "label": spec.label,
        "total_rows": total_rows,
        "created": created,
        "updated": updated,
        "imported": created + updated,
        "source": "import",
        "imported_at": datetime.now(timezone.utc).isoformat(),
    }
    if created_tracks:
        result["tracks_created"] = created_tracks
    return result


__all__ = [
    "ImportFileError",
    "ImportValidationError",
    "FieldError",
    "KINDS",
    "MAX_ROWS",
    "MAX_FILE_BYTES",
    "MAX_ERRORS",
    "get_spec",
    "template_filename",
    "templates_metadata",
    "build_template_csv",
    "parse_csv_bytes",
    "parse_xlsx_bytes",
    "parse_table",
    "parse_and_validate",
    "run_import",
]
