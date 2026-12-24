"""检索效果评估（不是单元测试，是"这套检索还能不能用"的基线）

为什么要单独一个文件：
  单元测试保证"代码逻辑对"，但检索的质量是**排序**决定的——
  改个停用词、调个 B 值、往卡片里加两行字，都可能把正确结果挤下去。
  所以这里固定一组问题 + 期望答案，任何改动前后都跑一遍。

约定：
  top1  —— 期望排第一（问题里点名了对象，或者意图非常明确）
  top3  —— 只要求进前三（措辞有歧义，具体卡和通用卡都可能对）
  标 [known] 的用例记录的是已知不完美，不要为了让测试全绿去改它，
  要么改内容让它变好，要么就在这里留档。

运行：python tests/check_rag_eval.py
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.rag.index import KnowledgeBase      # noqa: E402

# (问题, 期望卡片, 最低要求 top1/top3)
CASES = [
    # [known] 语料变大后，成都博物馆（标签里就有"下雨"）会排第一——把"雨天去哪"
    # 答成博物馆是合理的，通用卡排第二给规则。不为了全绿去压具体卡。
    ("下雨了怎么办", "雨天与高温应对", "top3"),
    ("下雨天带孩子去哪儿", "成都博物馆", "top3"),
    ("带老人适合去哪", "成都交通与出行建议", "top1"),
    ("一天安排几个景点合适", "交通与行程节奏", "top1"),
    ("景点之间多远算远", "交通与行程节奏", "top1"),
    ("地铁还是打车", "成都交通与出行建议", "top1"),
    ("武侯祠门票怎么约", "武侯祠", "top1"),
    ("锦里晚上吃什么", "锦里", "top1"),
    ("成都博物馆要预约吗", "成都博物馆", "top1"),
    ("门票多少钱", "预约与门票常识", "top1"),
    # [known] 具体景点卡的措辞（"建议提前预约"）比通用卡更贴合，排在它前面是可接受的
    ("需要提前预约吗", "预约与门票常识", "top3"),
]


def main() -> int:
    kb = KnowledgeBase()
    passed = failed = 0
    for query, want, level in CASES:
        hits = kb.search(query, city="成都", k=3)
        names = [h["name"] for h in hits]
        if level == "top1":
            ok = bool(names) and names[0] == want
        else:
            ok = want in names
        if ok:
            passed += 1
        else:
            failed += 1
        mark = "OK  " if ok else "FAIL"
        detail = " | ".join(f"{h['name']}({h['score']})" for h in hits) or "无结果"
        print(f"  {mark} [{level}] {query} -> {detail}")

    print(f"\n结果：{passed}/{len(CASES)} 通过" + ("" if not failed else f"，{failed} 项不达预期"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
