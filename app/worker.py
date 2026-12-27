"""TrackLens worker 入口（T0-F1 占位循环）。

T1-F3 将在此接入真实任务队列（collection_jobs 轮询 / 调度器），当前仅做存活占位。
"""

import logging
import time

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
logger = logging.getLogger("tracklens.worker")


def main() -> None:
    logger.info("worker started (T0 skeleton); job loop will be added in T1-F3")
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()
