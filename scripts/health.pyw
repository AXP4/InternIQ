# Windows Task Scheduler runs this every 30 minutes (the "Problem alerts" switch in the
# app): it posts to #log only when a problem is new or has cleared. .pyw = no console window.
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from interniq import health  # noqa: E402

try:
    health.alert()
except Exception as e:
    health.log_error("health", e)
