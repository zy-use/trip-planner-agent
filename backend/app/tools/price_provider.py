"""价格装配层 —— 把"查得到的"和"只能估的"统一成 PriceQuote

三种价格的现实（实测结论，不是猜的）：
  餐饮  → 高德 POI 详情 cost[0] 是真实人均        → confirmed
  门票  → 高德 cost 恒为 []，没有免费权威源        → unknown（提示以景区公示为准）
  房价  → 高德不提供，且随日期/房型浮动，离线值必假 → estimated（档位参考区间）

这一层的目标不是"把数字变准"，而是保证每个数字都能回答三个问题：
  哪来的（source）、什么口径（basis）、可信到什么程度（confidence）。

档位表也放在这里：价格口径只该有一个来源，业务层从这里 import，不再各写一份。
"""
import re
from typing import Optional

from app.models.schemas import Budget, BudgetLine, PriceQuote

COST_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def parse_cost(raw) -> Optional[int]:
    """把高德的 cost 字段解析成整数（元）

    实测结论：该字段是**字符串**，例如 "140.00"，不是列表。
    所以 `cost[0]` 取到的是第一个字符 —— "140.00"[0] == "1"，
    140 元的店会显示成 1 元。这是本项目最隐蔽的一个 bug：
    数字看着像真的，只是少了两三位。

    兼容四种形态：None / "140.00" / ["140.00"] / 140
    区间写法（"50-80"）取第一个数字，即下限。
    """
    if raw is None:
        return None
    values = raw if isinstance(raw, (list, tuple)) else [raw]
    for v in values:
        m = COST_NUMBER.search(str(v))
        if not m:
            continue
        try:
            return int(float(m.group()))
        except ValueError:
            continue
    return None


# 餐饮档位 -> 人均区间（元/人·餐）
MEAL_TIERS = {
    "经济": (0, 70),
    "中等": (70, 150),
    "舒适": (150, 99999),
}

# 住宿档位 -> 每晚参考区间（元/晚）。高德不提供房价，这是估算口径，不是报价。
HOTEL_NIGHT_RANGE = {
    "经济": (150, 300),
    "中等": (300, 600),
    "舒适": (600, 1200),
}

# 市内交通 -> 每天参考区间（元/天）
TRANSPORT_DAY_RANGE = (20, 50)


# ----------------------------------------------------------------------
# 单条价格的构造
# ----------------------------------------------------------------------
def meal_quote(cost: Optional[int]) -> PriceQuote:
    """餐饮人均：高德 POI 的 cost 字段，是真实值"""
    if cost is None:
        return PriceQuote(basis="人均", source="amap.poi", confidence="unknown",
                          note="高德未收录该餐厅人均")
    return PriceQuote(value=float(cost), basis="人均", source="amap.poi.cost",
                      confidence="confirmed")


def ticket_quote(ticket_price: Optional[int]) -> PriceQuote:
    """门票：高德不提供票价，这里只能如实标注"未收录"

    以后接入第三方门票接口时，只需把 confidence 改成 static、
    source 改成具体 provider、note 写上"挂牌价，以景区公示为准"，上层代码不用动。
    """
    if ticket_price is None:
        return PriceQuote(basis="挂牌价", source="none", confidence="unknown",
                          note="高德不提供票价，以景区/购票平台公示为准")
    if ticket_price == 0:
        return PriceQuote(value=0.0, basis="挂牌价", source="amap.poi.cost",
                          confidence="confirmed", note="确认免费")
    return PriceQuote(value=float(ticket_price), basis="挂牌价", source="amap.poi.cost",
                      confidence="confirmed")


def hotel_quote(budget_tier: str) -> PriceQuote:
    """房价：按档位给区间，明确标注"非实时报价" """
    lo, hi = HOTEL_NIGHT_RANGE.get(budget_tier, HOTEL_NIGHT_RANGE["中等"])
    return PriceQuote(min_value=lo, max_value=hi, basis="商圈参考价",
                      source="estimate.tier", confidence="estimated",
                      note="非实时报价，以预订平台当日价为准")


def transport_quote() -> PriceQuote:
    lo, hi = TRANSPORT_DAY_RANGE
    return PriceQuote(min_value=lo, max_value=hi, basis="每日参考",
                      source="estimate.range", confidence="estimated",
                      note="按城市公共交通/短途打车粗估")


# ----------------------------------------------------------------------
# 预算汇总
# ----------------------------------------------------------------------
def build_budget(days: list, budget_tier: str) -> dict:
    """把一天的明细汇总成"已确认 + 预估值"两段式预算

    返回 dict 而不是 Budget，是为了直接塞进模型输出的原始 JSON 里，
    最后由 TripPlan(**data) 统一校验一次。
    """
    n_days = len(days)

    # ① 餐饮：全是实测人均
    meal_costs = [m.get("estimated_cost") for d in days for m in d.get("meals", [])]
    known_meals = [c for c in meal_costs if c is not None]
    meals_total = sum(int(c) for c in known_meals)

    # ② 门票：高德基本查不到
    tickets = [a.get("ticket_price") for d in days for a in d.get("attractions", [])]
    known_tickets = [t for t in tickets if t is not None]
    tickets_total = sum(int(t) for t in known_tickets)
    missing_tickets = len(tickets) - len(known_tickets)

    # ③ 住宿 / ④ 交通：按档位估
    nights = max(n_days - 1, 0)
    h_lo, h_hi = HOTEL_NIGHT_RANGE.get(budget_tier, HOTEL_NIGHT_RANGE["中等"])
    t_lo, t_hi = TRANSPORT_DAY_RANGE

    if not meals_total:
        meal_confidence = "unknown"
    else:
        meal_confidence = "confirmed"

    if tickets and not missing_tickets:
        ticket_confidence = "confirmed"
    elif known_tickets:
        ticket_confidence = "estimated"
    else:
        ticket_confidence = "unknown"

    lines = [
        BudgetLine(
            item="餐饮",
            min_value=meals_total, max_value=meals_total,
            basis=f"{len(known_meals)} 餐 × 高德 POI 人均"
                  + (f"（{len(meal_costs) - len(known_meals)} 餐未收录）"
                     if len(meal_costs) > len(known_meals) else ""),
            confidence=meal_confidence),
        BudgetLine(
            item="门票",
            min_value=tickets_total, max_value=tickets_total,
            basis=(f"{len(known_tickets)}/{len(tickets)} 个景点已收录票价"
                   if tickets else "无景点"),
            confidence=ticket_confidence),
        BudgetLine(
            item="住宿",
            min_value=h_lo * nights, max_value=h_hi * nights,
            basis=f"{budget_tier}档 {h_lo}–{h_hi} 元/晚 × {nights} 晚",
            confidence="estimated" if nights else "unknown"),
        BudgetLine(
            item="市内交通",
            min_value=t_lo * n_days, max_value=t_hi * n_days,
            basis=f"{t_lo}–{t_hi} 元/天 × {n_days} 天",
            confidence="estimated" if n_days else "unknown"),
    ]

    confirmed_total = sum(l.min_value for l in lines if l.confidence == "confirmed")
    total_min = sum(l.min_value for l in lines)
    total_max = sum(l.max_value for l in lines)

    coverage = (f"门票 {len(known_tickets)}/{len(tickets)} 已收录票价；"
                "住宿与交通为档位估算，房价未实时报价")
    note = ("餐饮为高德 POI 人均实测；门票高德不提供票价，未收录部分不计入；"
            f"住宿按「{budget_tier}」{h_lo}–{h_hi} 元/晚估算，交通按 {t_lo}–{t_hi} 元/天估算。"
            "合计为参考区间，实际以预订/购票页面为准。")
    if missing_tickets:
        note += f"（{missing_tickets} 个景点票价未收录）"

    return Budget(
        lines=lines,
        confirmed_total=confirmed_total,
        estimated_min=total_min,
        estimated_max=total_max,
        coverage=coverage,
        note=note,
    ).model_dump()