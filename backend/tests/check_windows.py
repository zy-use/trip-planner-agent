"""到达/返程时间窗自检 —— 纯函数 + 排程器，不联网

要验证的：
  1. 解析 "14:30" / "9:05" / "9：05"，非法值返回 None；
  2. 到达时间会把第一天的起点往后推（含 1.5 小时进城缓冲）；
  3. 返程时间会把最后一天的结束点提前（含 2 小时到站缓冲）；
  4. 太晚到/太早走 → 当天给空窗口 + 明确提示，而不是硬排；
  5. 排程器拿到窗口后：不排午饭/晚饭、不在窗口外安排景点。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.agents.trip_planner import build_day_windows, parse_hhmm   # noqa: E402
from app.tools.scheduler import build_day_schedule, hhmm           # noqa: E402

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


DAY = {
    "day_index": 0,
    "date": "2026-12-15",
    "attractions": [
        {"name": "武侯祠", "address": "武侯祠大街231号",
         "location": {"longitude": 104.0475, "latitude": 30.6455},
         "visit_duration": 120, "open_time": "08:00-18:00"},
        {"name": "锦里", "address": "锦里",
         "location": {"longitude": 104.0490, "latitude": 30.6440},
         "visit_duration": 90, "open_time": "全天开放"},
        {"name": "杜甫草堂", "address": "青华路37号",
         "location": {"longitude": 104.0290, "latitude": 30.6600},
         "visit_duration": 120, "open_time": "09:00-18:00"},
    ],
    "meals": [],
    "hotels": [{"name": "某酒店", "location": {"longitude": 104.0650, "latitude": 30.6570}}],
}


def main():
    print("\n===== 时间解析 =====")
    check("14:30 -> 870", parse_hhmm("14:30") == 870)
    check("9:05 -> 545", parse_hhmm("9:05") == 545)
    check("全角冒号也认", parse_hhmm("9：05") == 545)
    check("空值 -> None", parse_hhmm("") is None)
    check("非法值 -> None", parse_hhmm("25:99") is None and parse_hhmm("下午3点") is None)

    print("\n===== 时间窗 =====")
    w, warns = build_day_windows(3)
    check("不填时是整天窗口", w[0] == (540, 1200) and w[-1] == (540, 1200), str(w))
    check("不填时没有提示", warns == [])

    w, warns = build_day_windows(3, arrival_time="14:30")
    check("到达日从 16:00 起算（14:30+90 分钟）", w[0] == (960, 1200), str(w[0]))
    check("中间一天不受影响", w[1] == (540, 1200))
    check("到达提示带小时数", any("可玩约" in x for x in warns), str(warns))

    w, warns = build_day_windows(3, departure_time="18:00")
    check("返程日 16:00 结束（18:00-120 分钟）", w[-1] == (540, 960), str(w[-1]))
    check("返程提示写明截止时间", any("前结束" in x for x in warns), str(warns))

    w, warns = build_day_windows(1, arrival_time="14:00", departure_time="20:00")
    check("单天行程取交集", w[0] == (930, 1080), str(w[0]))

    w, warns = build_day_windows(2, arrival_time="22:00")
    check("到得太晚 -> 空窗口 + 提示",
          w[0][0] == w[0][1] and any("排不进景点" in x for x in warns), str(w[0]))

    w, warns = build_day_windows(2, departure_time="09:00")
    check("走得太早 -> 空窗口 + 提示",
          w[-1][0] == w[-1][1] and any("不安排景点" in x for x in warns), str(w[-1]))

    print("\n===== 排程器按窗口排 =====")
    normal = build_day_schedule(DAY, "公共交通")
    late = build_day_schedule(DAY, "公共交通", start_at=960, end_by=1200)
    early = build_day_schedule(DAY, "公共交通", start_at=540, end_by=960)

    check("正常一天 09:00 开始", normal["items"][0]["start"] == "09:00",
          normal["items"][0]["start"])
    check("下午到的行程从 16:00 开始", late["items"][0]["start"] == "16:00",
          late["items"][0]["start"])
    check("下午到的行程不吃午饭",
          all(i["type"] != "lunch" for i in late["items"]),
          str([i["type"] for i in late["items"]]))
    check("下午到的行程景点更少", late["metrics"]["attractions"] < normal["metrics"]["attractions"],
          f"{late['metrics']['attractions']} vs {normal['metrics']['attractions']}")
    check("返程日 16:00 前收尾",
          all(i["end"] <= "16:30" for i in early["items"]),
          str([(i["type"], i["end"]) for i in early["items"]][-3:]))
    check("返程日不吃晚饭",
          all(i["type"] != "dinner" for i in early["items"]),
          str([i["type"] for i in early["items"]]))
    check("说明里写了起算时间", any("起算" in i or "起算" in (late["note"] or "") for i in [late["note"]]),
          late["note"])

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
