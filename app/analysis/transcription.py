"""本地 Whisper 文案转写服务（T5-F1）。

- 接口：`Transcriber` 协议 + `FasterWhisperTranscriber`（惰性导入 faster-whisper，模型按进程缓存，CPU int8 默认）；
- 媒体获取：通过 `work_detail` 能力拿 `media_url`（不落库），下载到临时目录（大小上限 `TRANSCRIPT_MAX_MEDIA_MB`，默认 200MB）；
- 缓存键：`work_id + media_fingerprint`（`sha256(media_url)[:32]`）；指纹一致且已有转写 → 直接命中缓存不重转；
  媒体地址变化或 `payload.force=true` → 重新下载并转写，覆盖 `work_transcripts` 行（仍保持每作品一行）；
- 状态机（`works.transcript_status`）：`none → pending → running → done | failed`，失败原因写 `works.transcript_error`，
  再次 POST 即重试；临时文件无论成功失败都在 finally 清理；
- 本函数不阻塞 API：由 worker 通过 `work_transcript` 任务执行，`POST /api/works/{id}/transcript` 仅入队/命中缓存。
"""

from __future__ import annotations

import hashlib
import logging
import tempfile
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from app.collectors.errors import CollectorError
from app.config import Settings, get_settings
from app.jobs.handlers import HandlerResult, PermanentJobError
from app.jobs.queue import JobRow, ensure_utc

logger = logging.getLogger("tracklens.transcription")

MEDIA_CHUNK_SIZE = 64 * 1024
DEFAULT_MEDIA_SUBDIR = "tracklens-media"
_MODEL_CACHE: dict[tuple[str, str, str], Any] = {}


class TranscriptionError(RuntimeError):
    """转写过程中的可预期失败（下载失败、模型输出为空等）。"""


class TranscriptionUnavailableError(TranscriptionError):
    """本机转写依赖不可用（未安装 faster-whisper 或模型加载失败）。"""


class MediaUnavailableError(TranscriptionError):
    """作品没有可用的媒体地址（图文作品或上游未返回 media_url）。"""


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    language: str | None = None
    duration_sec: int | None = None
    model: str | None = None


class Transcriber(Protocol):
    def transcribe(self, media_path: str) -> TranscriptResult: ...


class FasterWhisperTranscriber:
    """本地 faster-whisper 转写器：模型首次使用时加载并按 (model, device, compute_type) 进程内缓存。"""

    def __init__(self, model_name: str = "small", device: str = "cpu", compute_type: str = "int8") -> None:
        self.model_name = model_name
        self.device = device
        self.compute_type = compute_type
        self._model: Any | None = None

    def _load_model(self) -> Any:
        if self._model is not None:
            return self._model
        key = (self.model_name, self.device, self.compute_type)
        cached = _MODEL_CACHE.get(key)
        if cached is None:
            try:
                from faster_whisper import WhisperModel  # 惰性导入：仅 worker 执行转写任务时加载
            except ImportError:
                raise TranscriptionUnavailableError(
                    "未安装 faster-whisper：请执行 pip install -r app/requirements-analysis.txt"
                    "（Docker 环境设置 INSTALL_ANALYSIS=1 后重建 api/worker 镜像）"
                ) from None
            try:
                cached = WhisperModel(self.model_name, device=self.device, compute_type=self.compute_type)
            except Exception as exc:  # noqa: BLE001
                raise TranscriptionUnavailableError(f"加载 faster-whisper 模型失败（{self.model_name}）：{type(exc).__name__}") from None
            _MODEL_CACHE[key] = cached
        self._model = cached
        return cached

    def transcribe(self, media_path: str) -> TranscriptResult:
        model = self._load_model()
        try:
            segments, info = model.transcribe(media_path, beam_size=5, vad_filter=True)
            text = "".join(str(getattr(segment, "text", "") or "") for segment in segments).strip()
        except TranscriptionUnavailableError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise TranscriptionError(f"Whisper 转写失败：{type(exc).__name__}") from None
        language = getattr(info, "language", None)
        duration = getattr(info, "duration", None)
        duration_sec = int(round(float(duration))) if isinstance(duration, (int, float)) and duration > 0 else None
        return TranscriptResult(
            text=text,
            language=str(language) if language else None,
            duration_sec=duration_sec,
            model=f"faster-whisper-{self.model_name}",
        )


def media_fingerprint(media_url: str) -> str:
    """媒体指纹：对 media_url 取 sha256 前 32 位（缓存键 = work_id + 指纹）。"""
    return hashlib.sha256(str(media_url).encode("utf-8")).hexdigest()[:32]


def default_media_dir() -> Path:
    return Path(tempfile.gettempdir()) / DEFAULT_MEDIA_SUBDIR


def download_media(
    url: str,
    dest: Path,
    *,
    timeout: float = 60.0,
    max_bytes: int = 200 * 1024 * 1024,
    opener: Any | None = None,
) -> Path:
    """流式下载媒体到临时文件；超过大小上限或失败时删除残文件并抛 TranscriptionError。"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 TrackLens/0.1"})
    open_fn = opener or urllib.request.urlopen
    total = 0
    try:
        with open_fn(request, timeout=timeout) as response, open(dest, "wb") as handle:
            while True:
                chunk = response.read(MEDIA_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise TranscriptionError(f"媒体文件超过大小上限（{max_bytes // (1024 * 1024)} MB）")
                handle.write(chunk)
    except TranscriptionError:
        dest.unlink(missing_ok=True)
        raise
    except Exception as exc:  # noqa: BLE001
        dest.unlink(missing_ok=True)
        raise TranscriptionError(f"媒体下载失败：{type(exc).__name__}") from None
    if total <= 0:
        dest.unlink(missing_ok=True)
        raise TranscriptionError("媒体下载失败：文件为空")
    return dest


def _adapter_for_work_detail(platform: str | None = None) -> Any:
    from app.collectors import get_registry

    return get_registry().backend_for("work_detail", platform=platform)


def _set_status(conn: Any, work_id: str, status: str, error: str | None) -> None:
    conn.execute(
        "UPDATE works SET transcript_status = %s, transcript_error = %s WHERE id = %s",
        (status, error[:1000] if error else None, work_id),
    )


def _mark_failed(conn: Any, work_id: str, reason: str) -> None:
    try:
        _set_status(conn, work_id, "failed", reason)
    except Exception:  # noqa: BLE001
        logger.exception("transcript.mark_failed_error", extra={"event": "transcript_mark_failed_error", "work_id": work_id})


def update_transcript_text(conn: Any, work_id: str, transcript: str, *, now: datetime | None = None) -> bool:
    """人工编辑转写文案：仅更新文本与 updated_at，保留媒体指纹与模型信息；无转写记录返回 False。"""
    cleaned = (transcript or "").strip()
    if not cleaned:
        raise ValueError("转写文案不能为空")
    if len(cleaned) > 20000:
        raise ValueError("转写文案不能超过 20000 个字符")
    current = ensure_utc(now)
    row = conn.execute(
        "UPDATE work_transcripts SET transcript = %s, updated_at = %s WHERE work_id = %s RETURNING work_id",
        (cleaned, current, work_id),
    ).fetchone()
    if row is None:
        return False
    conn.execute("UPDATE works SET transcript_status = 'done', transcript_error = NULL WHERE id = %s", (work_id,))
    return True


def run_work_transcript(
    conn: Any,
    job: JobRow,
    *,
    adapter: Any | None = None,
    transcriber: Transcriber | None = None,
    fetch_media: Any | None = None,
    media_dir: Path | None = None,
    now: datetime | None = None,
    settings: Settings | None = None,
) -> HandlerResult:
    """执行一条 work_transcript 任务：获取媒体 → 指纹/缓存判断 → 转写 → 落库 + 更新状态。"""
    current = ensure_utc(now)
    try:
        work_id = str(uuid.UUID(str(job.target_id)))
    except (ValueError, AttributeError, TypeError):
        raise PermanentJobError(f"work_transcript job has invalid target_id: {job.target_id!r}") from None
    row = conn.execute(
        "SELECT id::text, platform, platform_work_id, title FROM works WHERE id = %s",
        (work_id,),
    ).fetchone()
    if row is None:
        raise PermanentJobError(f"work not found: {work_id}")
    platform_work_id = str(row[2])
    work_platform = str(row[1]) if row[1] else None
    payload = job.payload if isinstance(job.payload, dict) else {}
    force = bool(payload.get("force"))
    settings = settings or get_settings()
    if transcriber is None:
        transcriber = FasterWhisperTranscriber(
            settings.transcript_model, settings.transcript_device, settings.transcript_compute_type
        )

    _set_status(conn, work_id, "running", None)
    temp_path: Path | None = None
    downloaded = False
    adapter_name: str | None = None
    try:
        if adapter is None:
            adapter = _adapter_for_work_detail(work_platform)
        adapter_name = getattr(adapter, "name", None)
        detail = adapter.fetch_work(platform_work_id)
        media_url = getattr(detail, "media_url", None)
        if not media_url:
            raise MediaUnavailableError("作品没有可用的视频流地址（可能是图文作品或上游未返回 media_url）")
        fingerprint = media_fingerprint(media_url)

        if not force:
            cached = conn.execute(
                "SELECT transcript, language, model, duration_sec, media_fingerprint FROM work_transcripts WHERE work_id = %s",
                (work_id,),
            ).fetchone()
            if cached is not None and cached[4] == fingerprint and (cached[0] or "").strip():
                _set_status(conn, work_id, "done", None)
                return HandlerResult(
                    items_count=1,
                    adapter=adapter_name,
                    http_status=None,
                    request_info={
                        "work_transcript": {
                            "work_id": work_id,
                            "cached": True,
                            "model": cached[2],
                            "language": cached[1],
                            "chars": len(cached[0]),
                        }
                    },
                )

        if fetch_media is not None:
            temp_path = Path(fetch_media(media_url))
        else:
            directory = media_dir or default_media_dir()
            temp_path = download_media(
                media_url,
                Path(directory) / f"transcript-{work_id}-{fingerprint}.media",
                max_bytes=int(settings.transcript_max_media_mb) * 1024 * 1024,
            )
            downloaded = True

        result = transcriber.transcribe(str(temp_path))
        text = (result.text or "").strip()
        if not text:
            raise TranscriptionError("转写结果为空（未识别到语音内容）")
        duration_sec = result.duration_sec
        if duration_sec is None:
            duration_ms = getattr(detail, "duration_ms", None)
            duration_sec = int(round(duration_ms / 1000.0)) if isinstance(duration_ms, (int, float)) and duration_ms > 0 else None
        model_name = result.model or f"faster-whisper-{settings.transcript_model}"

        with conn.transaction():
            conn.execute(
                """
                INSERT INTO work_transcripts
                    (work_id, transcript, language, model, duration_sec, media_fingerprint, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (work_id) DO UPDATE SET
                    transcript = EXCLUDED.transcript,
                    language = EXCLUDED.language,
                    model = EXCLUDED.model,
                    duration_sec = EXCLUDED.duration_sec,
                    media_fingerprint = EXCLUDED.media_fingerprint,
                    updated_at = EXCLUDED.updated_at
                """,
                (work_id, text, result.language, model_name, duration_sec, fingerprint, current, current),
            )
            _set_status(conn, work_id, "done", None)

        logger.info(
            "transcript.done",
            extra={
                "event": "transcript_done",
                "work_id": work_id,
                "model": model_name,
                "chars": len(text),
                "duration_sec": duration_sec,
                "cached": False,
            },
        )
        return HandlerResult(
            items_count=1,
            adapter=adapter_name,
            http_status=200,
            request_info={
                "work_transcript": {
                    "work_id": work_id,
                    "cached": False,
                    "model": model_name,
                    "language": result.language,
                    "duration_sec": duration_sec,
                    "chars": len(text),
                }
            },
        )
    except PermanentJobError:
        raise
    except CollectorError as exc:
        reason = f"collector_error: {exc.code}: {exc.message}"
        _mark_failed(conn, work_id, reason)
        raise
    except (TranscriptionUnavailableError, MediaUnavailableError, TranscriptionError) as exc:
        reason = str(exc) or type(exc).__name__
        _mark_failed(conn, work_id, reason)
        raise PermanentJobError(reason[:1000]) from None
    except Exception as exc:  # noqa: BLE001
        reason = f"转写失败：{exc.__class__.__name__}: {exc}"
        _mark_failed(conn, work_id, reason)
        raise PermanentJobError(reason[:1000]) from None
    finally:
        if downloaded and temp_path is not None:
            try:
                Path(temp_path).unlink(missing_ok=True)
            except OSError:  # pragma: no cover - 清理失败不影响任务结果
                logger.warning("transcript.temp_cleanup_failed", extra={"event": "transcript_temp_cleanup_failed", "work_id": work_id})


__all__ = [
    "TranscriptionError",
    "TranscriptionUnavailableError",
    "MediaUnavailableError",
    "TranscriptResult",
    "Transcriber",
    "FasterWhisperTranscriber",
    "media_fingerprint",
    "default_media_dir",
    "download_media",
    "update_transcript_text",
    "run_work_transcript",
]
