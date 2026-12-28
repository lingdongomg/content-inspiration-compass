FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/tracklens

RUN useradd --create-home --shell /usr/sbin/nologin appuser \
    && chown -R appuser:appuser /srv/tracklens

COPY app/requirements.txt app/requirements-analysis.txt ./app/
RUN pip install --no-cache-dir -r app/requirements.txt
# T5-F1：本地 Whisper 转写依赖体积较大（约 120MB），通过构建参数按需安装
ARG INSTALL_ANALYSIS=0
RUN if [ "$INSTALL_ANALYSIS" = "1" ]; then pip install --no-cache-dir -r app/requirements-analysis.txt; fi

COPY --chown=appuser:appuser app ./app

USER appuser
EXPOSE 8100

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
