"""T1-F5 手动与 CSV/Excel 导入通道路由：模板清单 / 模板下载 / 上传导入。"""

from __future__ import annotations

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import Response

from app import db
from app.config import Settings
from app.errors import AppError, not_found
from app.imports import service as import_service

router = APIRouter(prefix="/api/imports", tags=["imports"])


def _spec_or_404(kind: str) -> import_service.KindSpec:
    try:
        return import_service.get_spec(kind)
    except KeyError:
        raise not_found("import_kind", kind) from None


@router.get("/templates")
def list_import_templates() -> dict:
    """三类导入模板的列定义、示例与规则说明（供前端导入面板展示）。"""
    return {
        "templates": import_service.templates_metadata(),
        "supported_formats": [".csv", ".xlsx"],
        "max_rows": import_service.MAX_ROWS,
        "max_file_mb": import_service.MAX_FILE_BYTES // (1024 * 1024),
    }


@router.get("/templates/{kind}")
def download_import_template(kind: str) -> Response:
    """下载模板 CSV（UTF-8 BOM，首行表头 + 一行示例）。"""
    spec = _spec_or_404(kind)
    content = ("\ufeff" + import_service.build_template_csv(kind)).encode("utf-8")
    filename = import_service.template_filename(kind)
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/{kind}")
async def import_data(kind: str, request: Request, file: UploadFile = File(...)) -> dict:
    """上传 CSV/XLSX 并导入：全部行通过校验才在单事务内写入；否则整批拒绝并返回行级错误。"""
    spec = _spec_or_404(kind)
    settings: Settings = request.app.state.settings
    raw = await file.read(import_service.MAX_FILE_BYTES + 1)
    if len(raw) > import_service.MAX_FILE_BYTES:
        raise AppError(
            "IMPORT_FILE_TOO_LARGE",
            f"文件超过大小上限（{import_service.MAX_FILE_BYTES // (1024 * 1024)} MB）",
            status_code=413,
        )
    try:
        with db.connect(settings.database_url, connect_timeout=3) as conn:
            return import_service.run_import(conn, kind, file.filename or "", raw)
    except import_service.ImportFileError as exc:
        raise AppError("IMPORT_FILE_INVALID", str(exc), status_code=400, details={"kind": spec.kind}) from None
    except import_service.ImportValidationError as exc:
        raise AppError(
            "IMPORT_VALIDATION_FAILED",
            str(exc),
            status_code=422,
            details=exc.to_details(),
        ) from None
