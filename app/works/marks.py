"""作品收藏与拆解标记（T3-F5）。"""

from __future__ import annotations

from typing import Any

ANALYSIS_MARKS = ("none", "pending", "done", "referenced")
_UNSET: Any = object()


class MarksValidationError(ValueError):
    """标记参数不合法。"""


def update_work_marks(
    conn: Any,
    work_id: str,
    *,
    is_favorited: Any = _UNSET,
    analysis_mark: Any = _UNSET,
) -> dict[str, Any] | None:
    """部分更新作品收藏/拆解标记；至少提供一个字段；作品不存在返回 None。"""
    fields: dict[str, Any] = {}
    if is_favorited is not _UNSET:
        if not isinstance(is_favorited, bool):
            raise MarksValidationError("is_favorited 必须是布尔值")
        fields["is_favorited"] = is_favorited
    if analysis_mark is not _UNSET:
        if analysis_mark not in ANALYSIS_MARKS:
            raise MarksValidationError(f"analysis_mark 只能是：{', '.join(ANALYSIS_MARKS)}")
        fields["analysis_mark"] = analysis_mark
    if not fields:
        raise MarksValidationError("至少提供 is_favorited 或 analysis_mark 之一")

    assignments = ", ".join(f"{column} = %s" for column in fields)
    row = conn.execute(
        f"""
        UPDATE works SET {assignments}
        WHERE id = %s
        RETURNING id::text, is_favorited, analysis_mark, analysis_status
        """,
        (*fields.values(), work_id),
    ).fetchone()
    if row is None:
        return None
    return {
        "work_id": row[0],
        "is_favorited": bool(row[1]),
        "analysis_mark": row[2],
        "analysis_status": row[3],
    }


__all__ = ["ANALYSIS_MARKS", "MarksValidationError", "update_work_marks"]
