"""当天概述 + 知识库覆盖检查自检 —— 不联网

要验证的（对应真实 bug："描述说东郊记忆和 The Gate 量子介，实际只排了东郊记忆"）：
  1. 概述只用**时间轴里真正排进去**的景点，被跳过的不算；
  2. 里程/在途写进概述，数字来自当天 metrics；
  3. 空白天有兜底文案；
  4. 知识库没收录的地点能被识别出来（要提示用户"讲不出玩法"）。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.agents.trip_planner import describe_day_from_content   # noqa: E402
from app.rag.index import KnowledgeBase                          # noqa: E402

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def main():
    print("\n===== 概述只提实际排入的景点 =====")
    # 模型原文提到两个点，但它写的描述被丢弃；实际时间轴只排了东郊记忆
    day = {
        "description": "东郊记忆与The Gate量子介均属城东文创商圈，就近安排展览、拍照和休闲。",
        "attractions": [
            {"name": "东郊记忆"},
            {"name": "The Gate量子介"},      # 这个点没被排进来
        ],
        "items": [
            {"type": "travel", "name": "东郊记忆"},
            {"type": "attraction", "name": "东郊记忆"},
        ],
        "metrics": {"attractions": 1, "distance_km": 4.2, "travel_minutes": 18},
    }
    text = describe_day_from_content(day)
    check("概述提到东郊记忆", "东郊记忆" in text, text)
    check("概述不再提没排进来的点", "The Gate" not in text and "量子介" not in text, text)
    check("带上里程和在途", "4.2 公里" in text and "18 分钟" in text, text)

    print("\n===== 没有时间轴时退回景点列表 =====")
    day2 = {"attractions": [{"name": "武侯祠"}, {"name": "锦里"}], "items": []}
    text2 = describe_day_from_content(day2)
    check("两个点都提到", "武侯祠" in text2 and "锦里" in text2, text2)
    check("没有 metrics 也不崩", "公里" not in text2, text2)

    print("\n===== 多点折叠 =====")
    day3 = {"attractions": [{"name": n} for n in ("A景点", "B景点", "C景点", "D景点")], "items": []}
    text3 = describe_day_from_content(day3)
    check("超过 3 个只列前 3 + 等 N 个", "等 4 个" in text3, text3)

    print("\n===== 空白天 =====")
    check("没景点给兜底文案",
          describe_day_from_content({"attractions": [], "items": []}) == "当天没有可安排的景点")

    print("\n===== 知识库覆盖检查 =====")
    kb = KnowledgeBase()
    check("东郊记忆已收录", kb.has_card("东郊记忆", "成都") is True)
    check("The Gate量子介未收录", kb.has_card("The Gate量子介", "成都") is False)
    check("名字带后缀也能认（武侯祠 vs 成都武侯祠博物馆）",
          kb.has_card("武侯祠", "成都") is True)
    check("城市不匹配 -> False", kb.has_card("东郊记忆", "西安") is False)
    check("空名字 -> False", kb.has_card("", "成都") is False)

    print("\n===== 校对策略：没失真就不动原文 =====")
    good_day = {
        "description": "上午去武侯祠看三国，下午逛锦里吃小吃。",
        "attractions": [{"name": "武侯祠"}, {"name": "锦里"}],
        "items": [{"type": "attraction", "name": "武侯祠"},
                  {"type": "attraction", "name": "锦里"}],
        "metrics": {"attractions": 2, "distance_km": 1.2},
    }
    scheduled = [i["name"] for i in good_day["items"]]
    mentioned = [a["name"] for a in good_day["attractions"]
                 if a["name"] in good_day["description"]]
    check("原文只提了已排入的点 -> 不需要重写",
          not any(n not in scheduled for n in mentioned), str(mentioned))

    bad_day = {
        "description": "东郊记忆与The Gate量子介均属城东文创商圈。",
        "attractions": [{"name": "东郊记忆"}, {"name": "The Gate量子介"}],
        "items": [{"type": "attraction", "name": "东郊记忆"}],
        "metrics": {"attractions": 1, "distance_km": 4.2},
    }
    mentioned_bad = [a["name"] for a in bad_day["attractions"]
                     if a["name"] in bad_day["description"]]
    check("原文提了没排进去的点 -> 判定失真",
          any(n not in [i["name"] for i in bad_day["items"]] for n in mentioned_bad),
          str(mentioned_bad))

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
