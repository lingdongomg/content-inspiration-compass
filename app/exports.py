"""列表导出公共层（T9-F2）：CSV（UTF-8 BOM + 表格公式注入防护）与 XLSX（openpyxl）统一响应。

- `tabular_response(headers, rows, filename_base, fmt)`：fmt ∈ csv / xlsx；Content-Disposition attachment；
- `collect_pages(fetch_page, max_rows=5000)`：按页收集列表（沿用手写筛选/排序），最多 max_rows 行；
- 单元格值：None → 空串；CSV 对以 = + - @ TAB CR 开头的文本前置单引号防公式注入。
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from typing import Any, Callable

from fastapi import Response

MAX_EXPORT_ROWS = 5000
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".") if value != int(value) else str(int(value))
    if isinstance(value, (list, tuple)):
        return "；".join(_cell_text(item) for item in value)
    return str(value)


def _csv_safe(text: str) -> str:
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def to_csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(headers)
    for row in rows:
        writer.writerow([_csv_safe(_cell_text(value)) for value in row])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def to_xlsx_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "export"
    sheet.append(headers)
    for row in rows:
        prepared: list[Any] = []
        for value in row:
            if isinstance(value, bool) or value is None:
                prepared.append(value)
            elif isinstance(value, datetime):
                prepared.append(value.replace(tzinfo=None) if value.tzinfo else value)
            elif isinstance(value, date):
                prepared.append(value.isoformat())
            elif isinstance(value, (list, tuple)):
                prepared.append("；".join(_cell_text(item) for item in value))
            elif isinstance(value, (int, float)):
                prepared.append(value)
            else:
                text = str(value)
                if text and text[0] in _FORMULA_PREFIXES:
                    text = "'" + text
                prepared.append(text)
        sheet.append(prepared)
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def tabular_response(
    *,
    headers: list[str],
    rows: list[list[Any]],
    filename_base: str,
    fmt: str = "csv",
) -> Response:
    fmt = (fmt or "csv").lower()
    if fmt not in ("csv", "xlsx"):
        raise ValueError("format 仅支持 csv 或 xlsx")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if fmt == "csv":
        content = to_csv_bytes(headers, rows)
        media_type = "text/csv; charset=utf-8"
        filename = f"{filename_base}-{stamp}.csv"
    else:
        content = to_xlsx_bytes(headers, rows)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        filename = f"{filename_base}-{stamp}.xlsx"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Export-Rows": str(len(rows)),
        },
    )


def collect_pages(
    fetch_page: Callable[[int], dict[str, Any]],
    *,
    page_size: int = 100,
    max_rows: int = MAX_EXPORT_ROWS,
) -> list[dict[str, Any]]:
    """按页收集列表项：fetch_page(page) 返回 {items, pages}；最多 max_rows 行。"""
    collected: list[dict[str, Any]] = []
    page = 1
    while len(collected) < max_rows:
        payload = fetch_page(page)
        items = payload.get("items") or []
        collected.extend(items)
        pages = int(payload.get("pages") or 0)
        if not items or page >= pages or len(items) < page_size:
            break
        page += 1
    return collected[:max_rows]


__all__ = ["MAX_EXPORT_ROWS", "to_csv_bytes", "to_xlsx_bytes", "tabular_response", "collect_pages"]
