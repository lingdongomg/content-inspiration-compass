"""pytest 共享配置（T0-F3）：保证从仓库根导入 app 包，并清理宿主机同名环境变量干扰。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

for _key in (
    "LLM_DAILY_TOKEN_LIMIT",
    "LOG_LEVEL",
    "CORS_ORIGINS",
    "DATABASE_URL",
    "REDIS_URL",
):
    os.environ.pop(_key, None)
