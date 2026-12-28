"""T5 分析任务 Handler 入口：打开数据库连接后调用转写 / 拆解服务。"""

from __future__ import annotations

from app import db
from app.analysis.breakdown import run_work_analysis
from app.analysis.transcription import run_work_transcript
from app.config import get_settings
from app.jobs.handlers import HandlerResult
from app.jobs.queue import JobRow


def work_transcript_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_work_transcript(conn, job)


def work_analysis_handler(job: JobRow) -> HandlerResult:
    settings = get_settings()
    with db.connect(settings.database_url, connect_timeout=5) as conn:
        return run_work_analysis(conn, job)
