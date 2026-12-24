"""排程器自检 —— 不需要网络、不需要模型、不需要 pytest

用法（在 backend/ 目录下）：
    python tests/check_scheduler.py

它做三件事：
  1. 用合成数据跑三种交通方式，打印时间轴，肉眼确认顺序和时长合理；
  2. 检查时间轴是否连续（相邻条目首尾衔接，允许 ≤15 分钟的等待）；
  3. 校验纯函数（营业时间解析、闭馆日判断）和 Pydantic 模型能接受输出。

改排程逻辑后先跑这个，比直接调 /plan 快得多（秒级 vs 一分钟起）。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.models.schemas import DayPlan                      # noqa: E402
from app.tools.scheduler import (                            # noqa: E402
    build_day_schedule,
    closed_on,
    parse_window,
)
from app.tools.demo_plan import build_demo_plan              # noqa: E402

GAP_TOLERANCE = 15   # 分钟：等待开门/等饭点允许的空白


def _attr(name, lng, lat, minutes, open_time, note="", desc="测试简介"):
    return {
        "name": name, "address": f"{name}的地址", "description": desc,
        "location": {"longitude": lng, "latitude": lat},
        "visit_duration": minutes, "open_time": open_time, "open_time_note": note,
    }


def _meal(kind, name, lng, lat, cost):
    return {"type": kind, "name": name, "address": f"{name}的地址",
            "location": {"longitude": lng, "latitude": lat}, "estimated_cost": cost}


DAY = {
    "date": "2026-12-15",     # 周二
    "day_index": 0,
    "attractions": [
        _attr("武侯祠", 104.0475, 30.6455, 120, "09:00-18:00"),
        _attr("杜甫草堂", 104.0290, 30.6600, 120, "09:00-18:00"),
        _attr("锦里", 104.0490, 30.6440, 90, "全天开放"),
        _attr("某博物馆", 104.0600, 30.6700, 150, "09:00-17:00", "周一闭馆"),
        _attr("没坐标的景点", 0.0, 0.0, 60, ""),
    ],
    "meals": [
        _meal("lunch", "陈麻婆豆腐", 104.0700, 30.6680, 65),
        _meal("dinner", "蜀九香火锅", 104.0560, 30.6410, 120),
    ],
    "hotels": [{"name": "天府广场某酒店",
                "location": {"longitude": 104.0650, "latitude": 30.6570}}],
}


def check_continuity(items, label):
    prev = None
    ok = True
    for it in items:
        if prev is not None:
            gap = _to_min(it["start"]) - _to_min(prev)
            if gap < 0 or gap > GAP_TOLERANCE:
                print(f"  [!] {label} 断档/重叠：{prev} -> {it['start']}")
                ok = False
        prev = it["end"]
    return ok


def _to_min(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


# 候选餐厅池：验证"按当前位置挑最近的 + 当天不重复 + 跨天不重复"
# 故意放两家挨得很近的（武侯祠边上），看午餐是不是选了更近的那家
POOL = [
    {"name": "武侯祠旁的豆花", "address": "武侯祠大街",
     "location": {"longitude": 104.0480, "latitude": 30.6450}, "estimated_cost": 25},
    {"name": "天府广场的麻婆豆腐", "address": "西玉龙街",
     "location": {"longitude": 104.0700, "latitude": 30.6680}, "estimated_cost": 65},
    {"name": "一环路火锅", "address": "一环路南三段",
     "location": {"longitude": 104.0560, "latitude": 30.6410}, "estimated_cost": 120},
    {"name": "琴台路的川菜", "address": "琴台路",
     "location": {"longitude": 104.0390, "latitude": 30.6520}, "estimated_cost": 50},
]


def check_meal_picking():
    """候选池选餐：选最近的、当天两顿不同、跨天也不重复"""
    ok = True
    used: set = set()
    picked_by_day = []
    for idx, date in enumerate(("2026-12-15", "2026-12-16")):
        day = {
            "date": date, "day_index": idx,
            "attractions": [
                _attr("武侯祠", 104.0475, 30.6455, 120, "09:00-18:00"),
                _attr("锦里", 104.0490, 30.6440, 90, "全天开放"),
            ],
            "meals": [],
            "hotels": [{"name": "天府广场某酒店",
                        "location": {"longitude": 104.0650, "latitude": 30.6570}}],
        }
        result = build_day_schedule(day, "公共交通", meal_pool=POOL, used_names=used)
        names = [m["name"] for m in result["meals"]]
        picked_by_day.append(names)
        used.update(names)
        print(f"  第{idx + 1}天选餐：{names}")
        if len(names) != 2:
            print("    [!] 应该有午餐和晚餐各一条")
            ok = False
        if len(set(names)) != len(names):
            print("    [!] 当天午餐晚餐重复了")
            ok = False

    # 第一天中午在武侯祠，应该选中"武侯祠旁的豆花"（0.1 公里），而不是 2 公里外的麻婆豆腐
    if picked_by_day and picked_by_day[0][0] != "武侯祠旁的豆花":
        print(f"    [!] 第一天午餐应选最近的“武侯祠旁的豆花”，实际是 {picked_by_day[0][0]}")
        ok = False
    # 跨天去重：第二天的餐食不应再出现第一天的名字
    if set(picked_by_day[0]) & set(picked_by_day[1]):
        print("    [!] 跨天重复推荐了同一家餐厅")
        ok = False
    return ok


def check_ui_contract():
    """界面契约：items 里的每个名字，都必须在 attractions 或 meals 里找到

    前端把时间轴条目变成卡片时，是按"名字"回查景点/餐食详情的。
    名字对不上，卡片就会变成没有评分、没有门票的空壳——这类问题在
    界面上很难发现（看起来只是"信息少"），所以放到自检里卡住。
    """
    plan = build_demo_plan()
    ok = True
    for day in plan.days:
        attrs = {a.name for a in day.attractions}
        meals = {m.name for m in day.meals}
        for item in day.items:
            if item.type in ("attraction", "lunch", "dinner", "snack"):
                if item.name not in attrs and item.name not in meals:
                    print(f"  [!] 第{day.day_index + 1}天 {item.type}「{item.name}」在详情里查不到")
                    ok = False
        if not day.items:
            print(f"  [!] 第{day.day_index + 1}天没有 items，前端会显示空")
            ok = False
    print(f"  {'OK  ' if ok else 'FAIL'} items 名称全部可解析为景点或餐食")
    return ok


def check_route():
    """路线契约：每天要有完整分段（酒店出发 → … → 回酒店），距离能对上汇总

    这一段是给地图画线和"路程合理性"用的：
      - 第一段的起点必须是酒店（否则地图上画不出从哪出发）；
      - 最后一段要回到酒店（否则看不出当天绕了多远）；
      - 各段距离之和要等于 metrics.distance_km（对不上说明两处算法分叉了）。
    """
    plan = build_demo_plan()
    ok = True
    for day in plan.days:
        route = day.route
        label = f"第{day.day_index + 1}天"
        if not route:
            print(f"  [!] {label} 没有 route")
            ok = False
            continue
        hotel = day.hotels[0].name if day.hotels else ""
        if hotel and route[0].from_name != hotel:
            print(f"  [!] {label} 首段起点应是酒店「{hotel}」，实际「{route[0].from_name}」")
            ok = False
        if hotel and route[-1].to_name != hotel:
            print(f"  [!] {label} 末段终点应是酒店「{hotel}」，实际「{route[-1].to_name}」")
            ok = False
        total = round(sum(l.distance_km for l in route), 2)
        if abs(total - day.metrics.distance_km) > 0.05:
            print(f"  [!] {label} 分段合计 {total} != metrics {day.metrics.distance_km}")
            ok = False
        if any(l.from_location is None or l.to_location is None for l in route):
            print(f"  [!] {label} 有路段缺坐标，画不出线")
            ok = False
    print(f"  {'OK  ' if ok else 'FAIL'} 每天路线首尾是酒店、分段合计与汇总一致、坐标齐全")
    return ok


def main():
    all_ok = True

    for mode in ("步行", "公共交通", "自驾"):
        result = build_day_schedule(DAY, mode)
        print(f"\n===== 交通方式：{mode} =====")
        for it in result["items"]:
            km = f"{it['distance_km']}km" if it["distance_km"] else ""
            name = it["name"] or it["title"]
            note = f"  « {it['note']}" if it["note"] else ""
            print(f"  {it['start']}-{it['end']}  {it['type']:<10} {km:<7} {name}{note}")
        print(f"  说明：{result['note']}")
        all_ok &= check_continuity(result["items"], mode)

    print("\n===== 纯函数 =====")
    cases = [
        ("parse_window('09:00-18:00')", parse_window("09:00-18:00") == (540, 1080)),
        ("parse_window('全天开放')", parse_window("全天开放") == (0, 1440)),
        ("parse_window('')", parse_window("") is None),
        ("'周一闭馆' 命中周一", closed_on("周一闭馆", "2026-12-14") is True),
        ("'周一闭馆' 不误伤周二", closed_on("周一闭馆", "2026-12-15") is False),
        ("'周五至周一闭馆' 命中周日", closed_on("周五至周一闭馆", "2026-12-13") is True),
        ("'全年无休' 不误判", closed_on("全年无休", "2026-12-14") is False),
    ]
    for label, passed in cases:
        print(f"  {'OK ' if passed else 'FAIL'} {label}")
        all_ok &= passed

    print("\n===== 候选池选餐 =====")
    all_ok &= check_meal_picking()

    print("\n===== 界面契约 =====")
    all_ok &= check_ui_contract()

    print("\n===== 路线契约 =====")
    all_ok &= check_route()

    print("\n===== Pydantic 校验 =====")
    result = build_day_schedule(DAY, "公共交通", meal_pool=POOL)
    payload = {
        **DAY,
        "description": "测试",
        "transportation": "公共交通",
        "accommodation": "天府广场某酒店",
        "items": result["items"],
        "schedule_note": result["note"],
        "meals": result["meals"],
    }
    try:
        day = DayPlan(**payload)
        print(f"  OK   DayPlan 接受 {len(day.items)} 条日程，"
              f"类型都在枚举内：{sorted({i.type for i in day.items})}")
    except Exception as e:                                # noqa: BLE001
        print(f"  FAIL DayPlan 校验失败：{e}")
        all_ok = False

    print("\n结果：" + ("全部通过" if all_ok else "有失败项，见上面的 [!]/FAIL"))
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
