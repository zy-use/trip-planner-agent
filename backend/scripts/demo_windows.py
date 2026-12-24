"""演示：到达/返程时间如何改变每天的时间窗（不联网、不调模型）

用法：python scripts/demo_windows.py
"""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from app.agents.trip_planner import build_day_windows   # noqa: E402
from app.tools.scheduler import hhmm                     # noqa: E402

CASES = [
    (3, None, None),
    (3, "14:30", None),
    (3, None, "18:00"),
    (3, "14:30", "18:00"),
    (1, "14:00", "20:00"),
    (2, "22:00", None),
]

for days, arrival, departure in CASES:
    windows, warns = build_day_windows(days, arrival, departure)
    span = " | ".join("%s-%s" % (hhmm(s), hhmm(e)) for s, e in windows)
    print("天数%d  到达 %-6s 返程 %-6s -> %s"
          % (days, arrival or "-", departure or "-", span))
    for w in warns:
        print("    ·", w)
    print()
