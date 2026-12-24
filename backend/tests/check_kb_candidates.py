"""推荐模式候选自检 —— 只从知识库挑点（不联网）

规则（用户定的）：推荐优先用"有资料的热门景点"；
外部检索只在两种情况下用：① 用户点名要去某个景点；② 该城市知识库还没建立。

要验证：
  1. 候选按评分从高到低；
  2. 城市卡/通用卡不会被当成景点推荐；
  3. 候选带上类型和评分（模型据此匹配用户偏好）；
  4. 知识库太少的城市（<10 张）返回空 -> 上层退回外部检索并告警；
  5. 候选全部是知识库里真实存在的景点。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

import app.agents.trip_planner as tp                            # noqa: E402
from app.agents.trip_planner import KB_MIN_CANDIDATES, kb_candidates  # noqa: E402
from app.rag.index import KnowledgeBase                          # noqa: E402

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def main():
    kb = KnowledgeBase()
    cards = [c for c in kb.cards if (c["meta"].get("city") or "") == "成都"]

    print("\n===== 候选排序与过滤 =====")
    rows = kb_candidates(cards)
    check("候选非空且不超过上限", 0 < len(rows) <= 80, str(len(rows)))
    ratings = [r["rating"] for r in rows]
    check("按评分从高到低排序", ratings == sorted(ratings, reverse=True), str(ratings[:5]))
    check("不含城市卡", all(r["type"] != "城市" for r in rows))
    check("每条都有名称和类型",
          all(r["name"] and r["type"] is not None for r in rows))
    check("最高分是 4.8", rows[0]["rating"] == 4.8, str(rows[0]))

    print("\n===== 候选都来自知识库 =====")
    names = {r["name"] for r in rows[:20]}
    check("前 20 个都能在卡库里找到",
          all(kb.has_card(n, "成都") for n in names), str(sorted(names)[:5]))

    print("\n===== 城市知识库为空时的退化 =====")
    agent = object.__new__(tp.TripPlannerAgent)
    agent._kb_cache = kb
    check("成都有候选", bool(agent._kb_brief("成都")))
    check("西安没建库 -> 空（上层会退回外部检索）",
          agent._kb_brief("西安") == "")
    brief = agent._kb_brief("成都")
    check("候选清单带类型和评分", "评分" in brief and "景点" in brief, brief.splitlines()[0])
    check("清单条数不少于门槛",
          brief.count("\n") + 1 >= KB_MIN_CANDIDATES, str(brief.count("\n") + 1))

    print("\n===== 推荐候选里没有『商场/展演空间』这类点 =====")
    # 规则层面只能保证"来自知识库"，而知识库本身只收景点类 POI；
    # 这条断言防止以后有人把非景点类卡片放进 kb 而没注意。
    bad = [r for r in rows if r["type"] in ("城市", "通用", "社区中心")]
    check("没有明显非景点类型", bad == [], str(bad[:3]))

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
