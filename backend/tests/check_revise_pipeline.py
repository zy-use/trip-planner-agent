"""改单流水线自检：动作 -> 重排 -> 预算 -> 校验（MCP 与网络全部打桩）

为什么要单独测这一层：
  改单链路里，"模型翻译动作"和"应用动作"已经分开了，
  但真正的坑在后面：改完要重新排这一天、重算预算、再过一遍 Pydantic。
  这一段如果只在浏览器里点，出了 500 只能看到一行 KeyError。

这里把三样外部依赖换掉：
  - _enrich_attractions：不查高德（保留原有坐标）
  - _meal_pool_for：返回空（不搜餐厅）
  - AmapRouter：返回 None（走直线估算）
保留的全是真实代码：apply_day_actions、build_day_schedule、build_budget、TripPlan 校验。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import app.agents.trip_planner as tp                       # noqa: E402
from app.models.schemas import TripPlan, TripPlanRequest   # noqa: E402
from app.tools.demo_plan import build_demo_plan            # noqa: E402


class _NoRouter:
    """顶替真实路径规划：返回 None，让排程器退回直线估算"""

    def __init__(self, *args, **kwargs):
        self.calls = 0
        self.failures = 0

    def leg(self, a, b):
        return None


def make_agent():
    """不启动 MCP 的 agent：只保留改单需要的纯逻辑部分"""
    agent = object.__new__(tp.TripPlannerAgent)
    agent._enrich_attractions = lambda data, city: []      # 返回"冲突清单"，空表示没冲突
    agent._meal_pool_for = lambda day, city, tier: []
    agent._resolve_must_visit = lambda names, city: ([], [])
    # 模型这一层也打桩：固定返回一个 pace 动作，验证"动作被正确执行"
    agent._interpret_day_change = lambda day, weather, instruction: (
        [{"type": "pace", "value": "relaxed"}], "已把节奏调松",
        "武侯祠、锦里、杜甫草堂，慢慢逛")
    return agent


def main():
    plan = build_demo_plan()          # 离线示例：不走 MCP
    plan.request = TripPlanRequest(
        city=plan.city, start_date=plan.start_date, end_date=plan.end_date,
        days=len(plan.days), transportation="公共交通", budget="中等")

    before = [a.visit_duration for a in plan.days[0].attractions]
    before_second_day = [a.name for a in plan.days[1].attractions]

    tp.AmapRouter = _NoRouter          # 打桩后再调用
    agent = make_agent()
    result = agent.revise_day(plan, 0, "太赶了，松一点")

    after = [a.visit_duration for a in result.plan.days[0].attractions]
    checks = [
        ("返回的是完整行程", isinstance(result.plan, TripPlan)),
        ("第 1 天时长变长", all(a > b for a, b in zip(after, before)), f"{before} -> {after}"),
        ("改动写进了 changes", any("松一点" in c for c in result.changes), str(result.changes)),
        ("有回复文案", bool(result.reply)),
        ("第 2 天没被动过",
         [a.name for a in result.plan.days[1].attractions] == before_second_day),
        ("时间轴重新生成了", bool(result.plan.days[0].items)),
        ("路线重新生成了", bool(result.plan.days[0].route)),
        ("预算重新算了", result.plan.budget is not None),
        ("卡片标题（description）跟着改了",
         result.plan.days[0].description == "武侯祠、锦里、杜甫草堂，慢慢逛",
         result.plan.days[0].description),
        ("改动里记了『更新当天概述』", any("概述" in c for c in result.changes),
         str(result.changes)),
        ("原 plan 没被就地改坏", plan.days[0].attractions[0].visit_duration == before[0]),
    ]
    for item in checks:
        label, ok = item[0], item[1]
        detail = item[2] if len(item) > 2 else ""
        print(f"  {'OK  ' if ok else 'FAIL'} {label}{('  ' + detail) if detail and not ok else ''}")

    failed = [item[0] for item in checks if not item[1]]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
