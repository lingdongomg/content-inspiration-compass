"""TrackLens API 入口。

T0-F1 仅提供最小可运行骨架与存活探针；
T0-F3 将把这里扩展为应用工厂、配置、日志脱敏与统一错误模型，但保持 `GET /api/health` 的路径与语义不变。
"""

from fastapi import FastAPI

APP_NAME = "TrackLens API"
APP_VERSION = "0.1.0"

app = FastAPI(title=APP_NAME, version=APP_VERSION)


@app.get("/api/health")
def health() -> dict[str, str]:
    """存活探针：T0 阶段不依赖数据库；数据层检查在 T0-F2/T0-F3 接入。"""
    return {"status": "ok", "service": "api", "version": APP_VERSION}
