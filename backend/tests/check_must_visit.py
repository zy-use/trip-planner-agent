"""指定景点（must_visit）相关逻辑的自检 —— 不联网、不调模型

用法（在 backend/ 目录下）：
    python tests/check_must_visit.py

覆盖四件事：
  1. 请求字段解析：字符串/数组/空值/去重/上限；
  2. 名称匹配打分：完全一致 > 前缀 > 包含 > 不相关；
  3. POI 挑选：面对"人民公园地铁站"这类结果不张冠李戴；
  4. 漏掉的必去景点补回：补到"最近且最空"的那天，且不重复补。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.agents.trip_planner import (                                       # noqa: E402
    _inject_missing,
    _name_score,
    _pick_poi,
    _unscheduled_must_visit,
)
from app.models.schemas import TripPlanRequest                              # noqa: E402

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def check_request_parsing():
    print("\n===== 请求字段解析 =====")
    base = dict(city="成都", start_date="2026-12-15", end_date="2026-12-17", days=3)

    r = TripPlanRequest(**base, must_visit="武侯祠, 杜甫草堂、锦里\n宽窄巷子")
    check("字符串按逗号/顿号/换行切分", r.must_visit == ["武侯祠", "杜甫草堂", "锦里", "宽窄巷子"],
          str(r.must_visit))

    r = TripPlanRequest(**base, must_visit=["武侯祠", " 武侯祠 ", "", "  "])
    check("数组去重去空", r.must_visit == ["武侯祠"], str(r.must_visit))

    r = TripPlanRequest(**base)
    check("不传时为空列表", r.must_visit == [] and r.auto_fill is True)

    r = TripPlanRequest(**base, must_visit=[f"景点{i}" for i in range(20)])
    check("最多保留 10 个", len(r.must_visit) == 10, str(len(r.must_visit)))

    r = TripPlanRequest(**base, must_visit="武侯祠", auto_fill=False)
    check("auto_fill 可关掉", r.auto_fill is False)


def check_name_matching():
    print("\n===== 名称匹配 =====")
    check("完全一致得 3 分", _name_score("武侯祠", "武侯祠") == 3)
    check("前缀一致得 2 分", _name_score("武侯祠博物馆", "武侯祠") == 2)
    check("包含但非前缀得 1 分", _name_score("地铁人民公园站", "人民公园") == 1)
    check("不相关得 0 分", _name_score("天府广场", "武侯祠") == 0)
    check("空值得 0 分", _name_score("", "武侯祠") == 0)

    pois = [
        {"id": "B1", "name": "人民公园地铁站"},
        {"id": "A1", "name": "人民公园"},
        {"id": "C1", "name": "人民公园东门"},
    ]
    picked = _pick_poi(pois, "人民公园")
    check("优先选完全一致的那个", picked and picked["id"] == "A1", str(picked))

    picked = _pick_poi([{"id": "X", "name": "天府广场"}], "武侯祠")
    check("对不上就返回 None（宁缺毋滥）", picked is None)


def check_injection():
    print("\n===== 必去景点补回 =====")
    days = [
        {"day_index": 0, "attractions": [
            {"name": "锦里", "location": {"longitude": 104.0490, "latitude": 30.6440}},
            {"name": "武侯祠", "location": {"longitude": 104.0475, "latitude": 30.6455}},
        ]},
        {"day_index": 1, "attractions": [
            {"name": "宽窄巷子", "location": {"longitude": 104.0555, "latitude": 30.6690}},
        ]},
    ]
    facts = [
        # 已经在行程里：不该重复加
        {"name": "武侯祠", "location": {"longitude": 104.0475, "latitude": 30.6455}},
        # 漏掉的：离第 1 天（宽窄巷子那带）更近，应该补到第 2 天
        {"name": "文殊院", "address": "文殊院街66号",
         "location": {"longitude": 104.0730, "latitude": 30.6760}},
    ]
    added = _inject_missing(days, facts, ["武侯祠", "文殊院"])
    check("只补漏掉的，不重复补已有的", added == ["文殊院"], str(added))
    check("补到地理最近的第 2 天",
          any(a["name"] == "文殊院" for a in days[1]["attractions"]),
          str([a["name"] for a in days[1]["attractions"]]))
    check("补入的条目带说明",
          days[1]["attractions"][-1].get("description") == "用户指定的必去景点")

    # 所有天都没有坐标时，退化为"补到景点最少的一天"
    days2 = [{"day_index": 0, "attractions": [
        {"name": "A", "location": {"longitude": 0.0, "latitude": 0.0}},
        {"name": "B", "location": {"longitude": 0.0, "latitude": 0.0}}]},
        {"day_index": 1, "attractions": []}]
    _inject_missing(days2, facts[1:], ["文殊院"])
    check("没有坐标时补到最空的一天", len(days2[1]["attractions"]) == 1)

    empty = _inject_missing([], facts, ["文殊院"])
    check("没有天可补时不崩", empty == [])


def check_unscheduled():
    """必去景点补回了内容、但没排进时间轴 → 必须能被捞出来告警"""
    print("\n===== 必去景点没排进日程 =====")
    days = [
        {"day_index": 0, "attractions": [
            {"name": "武侯祠", "user_specified": True},
            {"name": "某博物馆", "user_specified": True},      # 闭馆/时间不够，未进 items
            {"name": "锦里", "user_specified": False},
        ], "items": [
            {"type": "attraction", "name": "武侯祠"},
            {"type": "attraction", "name": "锦里"},
        ]},
    ]
    missed = _unscheduled_must_visit(days)
    check("只报必去且漏排的那个", missed == ["某博物馆"], str(missed))

    days[0]["items"].append({"type": "attraction", "name": "某博物馆"})
    check("排上了就不再报", _unscheduled_must_visit(days) == [])

    check("无 items 时全部必去都算漏排",
          _unscheduled_must_visit([{"attractions": [
              {"name": "A", "user_specified": True}], "items": []}]) == ["A"])


def main():
    check_request_parsing()
    check_name_matching()
    check_injection()
    check_unscheduled()
    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
