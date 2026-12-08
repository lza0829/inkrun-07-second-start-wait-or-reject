from __future__ import annotations
import os
from pathlib import Path

PROJECT_NAME = "印程"
DB_PATH = Path(os.environ.get("INKRUN_DB", "data/inkrun.db"))

# 争机裁决证据落盘根目录。默认落在仓库根（backend/app/config.py 的 parents[2]）。
# 部署时用 INKRUN_HOME 指到挂载盘内，保证 seat_wait_queue/ 与 seat_wait_reject/ 可核。
_HOME = Path(os.environ.get("INKRUN_HOME") or Path(__file__).resolve().parents[2])
SEAT_QUEUE_DIR = Path(os.environ.get("INKRUN_SEAT_QUEUE_DIR") or (_HOME / "seat_wait_queue"))
SEAT_REJECT_DIR = Path(os.environ.get("INKRUN_SEAT_REJECT_DIR") or (_HOME / "seat_wait_reject"))

SEAT_MODE_WAIT = "等候"
SEAT_MODE_FAIL = "失败"
DEFAULT_SEAT_MODE = os.environ.get("INKRUN_DEFAULT_SEAT_MODE", SEAT_MODE_WAIT)

# 仅测试用：把“开打/收口”事务提交前的窗口拉长，方便“飞行中杀 API”的 fixtures 命中。
START_DELAY_MS = int(os.environ.get("INKRUN_START_DELAY_MS", "0") or 0)

SEAT_QUEUE_DIR.mkdir(parents=True, exist_ok=True)
SEAT_REJECT_DIR.mkdir(parents=True, exist_ok=True)
