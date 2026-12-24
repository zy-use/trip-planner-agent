"""事实合并自检：高德 × 知识库 —— 纯函数，不联网

用户要的规则是：高德有就用高德，高德没有用知识库，而且两边能互相校验。
这里把"两者组合"的全部情况都压一遍：

  都有且一致 / 都有但不一致 / 只有高德 / 只有知识库 / 都没有
  + 开放时间格式不同但语义相同（09:00-17:00 vs 9:00-17:00）
  + 知识库提供"周一闭馆"这种高德没有的信息（排程器要用）
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import app.agents.trip_planner as tp                        # noqa: E402
from app.rag.index import KnowledgeBase                     # noqa: E402
from app.tools.facts import (                               # noqa: E402
    conflicts_of,
    merge_open_time,
    merge_ticket,
    normalize_window,
    parse_ticket,
)

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


KB_50 = {"ticket": 50, "open_time": "08:00-18:00", "updated": "2026-12-01"}


def main():
    print("\n===== 票价值解析 =====")
    for text, want in (("免费", 0), ("50", 50), ("50元", 50), ("旺季60元", 60), ("", None), ("待定", None)):
        check(f"parse_ticket({text!r}) == {want}", parse_ticket(text) == want, str(parse_ticket(text)))

    print("\n===== 开放时间归一 =====")
    check("09:00-17:00 与 9:00-17:00 视为相同",
          normalize_window("09:00-17:00") == normalize_window("9:00-17:00"))
    check("全天开放 -> (0,1440)", normalize_window("全天开放") == (0, 1440))
    check("认不出来返回 None", normalize_window("需预约") is None)

    print("\n===== 门票合并：五种组合 =====")
    both_same = merge_ticket(50, KB_50)
    check("都有且一致 -> 用高德 + confirmed + amap+kb",
          both_same["value"] == 50 and both_same["confidence"] == "confirmed"
          and both_same["source"] == "amap+kb", str(both_same))

    only_amap = merge_ticket(80, None)
    check("只有高德 -> 保持 confirmed",
          only_amap["value"] == 80 and only_amap["confidence"] == "confirmed", str(only_amap))

    only_kb = merge_ticket(None, KB_50)
    check("只有知识库 -> 用知识库 + static",
          only_kb["value"] == 50 and only_kb["confidence"] == "static"
          and "知识库" in only_kb["note"], str(only_kb))

    conflict = merge_ticket(80, KB_50)
    check("两边不一致 -> 用高德 + conflict",
          conflict["value"] == 80 and conflict["confidence"] == "conflict", str(conflict))
    check("冲突说明里两边的值都在",
          "80" in conflict["note"] and "50" in conflict["note"], conflict["note"])

    none_both = merge_ticket(None, None)
    check("都没有 -> unknown",
          none_both["confidence"] == "unknown" and none_both["value"] is None, str(none_both))

    print("\n===== 开放时间合并 =====")
    main_t, note = merge_open_time("", "", KB_50)
    check("高德没有 -> 用知识库时间并注明来源",
          main_t == "08:00-18:00" and "知识库" in note, f"{main_t} | {note}")

    main_t, note = merge_open_time("09:00-17:00", "", {"open_time": "9:00-17:00", "updated": "2026-12-01"})
    # 一致是常态：不再往 note 里写"与知识库一致"（每个景点都挂等于噪音）
    check("格式不同但语义相同 -> 判定一致且不写噪音标签",
          "不一致" not in note and "一致" not in note, note)

    # 只有"谁都不包含谁"才算真冲突（早中晚场次不同）；包含关系只是口径不同
    main_t, conflict_note = merge_open_time(
        "09:00-17:00", "", {"open_time": "13:00-21:00", "updated": "2026-12-01"})
    check("真正不一致 -> 用高德并标明",
          main_t == "09:00-17:00" and "不一致" in conflict_note, conflict_note)

    _, sub_note = merge_open_time(
        "09:00-18:00", "", {"open_time": "09:00-17:00", "updated": "2026-12-01"})
    check("知识库更保守（包含关系）不算冲突",
          "不一致" not in sub_note and "更严" in sub_note, sub_note)

    main_t, note = merge_open_time("09:00-17:00", "", {"closed": "周一闭馆（法定节假日除外）"})
    check("知识库的闭馆日会拼进 note（排程器要用）",
          "周一闭馆" in note, note)

    print("\n===== 冲突汇总成人话 =====")
    c = conflicts_of(conflict, "")
    check("门票冲突能被单独拎出来", c and "门票" in c, str(c))
    c2 = conflicts_of(only_amap, conflict_note)
    check("开放时间冲突能被拎出来", c2 and "开放时间" in c2, str(c2))
    check("没有冲突返回 None", conflicts_of(only_amap, "") is None)

    print("\n===== 从卡片里取事实 =====")
    kb = KnowledgeBase()
    f = kb.fact_for("武侯祠", "成都")
    check("武侯祠取到门票 50", f and f.get("ticket") == "50", str(f))
    check("武侯祠取到开放时间", f and f.get("open_time") == "08:00-18:00", str(f))

    f = kb.fact_for("成都博物馆", "成都")
    check("成都博物馆取到闭馆日", f and "周一闭馆" in (f.get("closed") or ""), str(f))
    check("成都博物馆票价解析为免费", parse_ticket(f.get("ticket")) == 0)

    check("查不到的景点返回 None", kb.fact_for("不存在的景点", "成都") is None)
    check("城市不匹配返回 None", kb.fact_for("武侯祠", "杭州") is None)

    print("\n===== 端到端：回填时合并（不联网，高德详情用假数据） =====")
    # 假的高德详情：武侯祠 80 元（与卡片 50 冲突）；成都博物馆 cost 为空（高德没收录）
    details = {
        "武侯祠": {"name": "武侯祠", "location": "104.0475,30.6455", "cost": "80.00",
                   "opentime2": "08:00-18:00", "type": "风景名胜;景点"},
        "成都博物馆": {"name": "成都博物馆", "location": "104.0630,30.6570", "cost": [],
                       "open_time": "", "type": "科教文化服务;博物馆"},
    }
    agent = object.__new__(tp.TripPlannerAgent)
    agent._detail_cache = {}
    agent._detail_by_name = lambda name, city: details.get(name, {})
    agent._geocode = lambda name, address, city: None

    data = {"days": [{"day_index": 0, "attractions": [
        {"name": "武侯祠", "address": ""},
        {"name": "成都博物馆", "address": ""},
    ]}]}
    conflicts = agent._enrich_attractions(data, "成都")
    wu, museum = data["days"][0]["attractions"]

    check("冲突时用高德并标记 conflict",
          wu["ticket"]["confidence"] == "conflict" and wu["ticket_price"] == 80,
          f"{wu['ticket']['confidence']} / {wu['ticket_price']}")
    check("冲突进了告警清单", any("武侯祠" in c for c in conflicts), str(conflicts))

    check("高德没票价时用知识库（博物馆免费）",
          museum["ticket"]["confidence"] == "static" and museum["ticket_price"] == 0,
          f"{museum['ticket']['confidence']} / {museum['ticket_price']}")
    check("高德没开放时间时用知识库",
          museum["open_time"] == "09:00-17:00", museum["open_time"])
    check("知识库的闭馆日进了 note（排程器会读）",
          "周一闭馆" in museum["open_time_note"], museum["open_time_note"])
    check("室内景点标记正确（博物馆）", museum["indoor"] is True)

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
