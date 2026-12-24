"""知识库检索自检 —— 纯本地，不联网、不调模型

要验证的是"检索这一层"是否可靠（后面的生成层还没做）：
  1. 中文 2-gram 分词；
  2. 卡片 front matter 解析、目录兜底城市；
  3. 命中正确：问"武侯祠要不要预约"应召回武侯祠那张卡；
  4. 城市过滤生效，且该城市无卡时不崩；
  5. 能给出"为什么命中"（命中词），方便排查误召回。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.rag.bm25 import tokenize                      # noqa: E402
from app.rag.cards import card_text, load_cards, parse_card  # noqa: E402
from app.rag.index import KnowledgeBase                # noqa: E402

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def main():
    print("\n===== 分词 =====")
    toks = tokenize("武侯祠预约门票")
    check("中文按 2-gram 切", "武侯" in toks and "预约" in toks and "门票" in toks, str(toks[:6]))
    mixed = tokenize("Day1 地铁 2 号线")
    check("英文数字整词（顺序不敏感）",
          "day1" in mixed and "地铁" in mixed and "号线" in mixed and "2" in mixed,
          str(mixed))
    check("空文本不崩", tokenize("") == [])

    print("\n===== 卡片解析 =====")
    sample = """---
city: 成都
name: 测试景点
tags: a,b
unknown: 忽略我
---
# 测试景点
正文在这里。
"""
    card = parse_card(sample)
    check("解析出 city/name", card["meta"]["city"] == "成都" and card["meta"]["name"] == "测试景点")
    check("未知字段被忽略", "unknown" not in card["meta"])
    check("正文去掉了 front matter", card["body"].startswith("# 测试景点"), card["body"][:12])
    check("检索文本含名称与正文",
          "测试景点" in card_text(card) and "正文在这里" in card_text(card))

    cards = load_cards()
    check("加载到示例卡片（>=4 张）", len(cards) >= 4, f"实际 {len(cards)} 张")

    print("\n===== 检索 =====")
    kb = KnowledgeBase()
    check("有成都的卡", "成都" in kb.cities(), str(kb.cities()))

    hits = kb.search("武侯祠要不要预约", city="成都", k=3)
    check("问武侯祠预约 -> 命中武侯祠",
          bool(hits) and hits[0]["name"] == "武侯祠",
          hits[0]["name"] if hits else "无结果")
    check("给出了命中词（可解释）", bool(hits and hits[0]["hits"]), str(hits[0]["hits"] if hits else ""))

    # 回归：锦里正文里提过"武侯祠"，早期版本会把它排到第一（BM25 只看词频）
    hits = kb.search("武侯祠门票怎么约", city="成都", k=3)
    check("名称命中必须排第一（锦里正文提到武侯祠也不许越位）",
          bool(hits) and hits[0]["name"] == "武侯祠",
          str([(h["name"], h["score"]) for h in hits]))

    hits = kb.search("下雨天带孩子去哪儿", city="成都", k=3)
    check("问雨天亲子 -> 命中成都博物馆",
          bool(hits) and any(h["name"] == "成都博物馆" for h in hits[:3]),
          str([h["name"] for h in hits]))

    hits = kb.search("都江堰怎么去", city="成都", k=3)
    # 语料里有了"都江堰景区"卡之后，第一名是景区卡（合理：问的就是它），
    # 交通卡应排在前三，负责回答"怎么去"
    check("问远郊交通 -> 交通卡在前三",
          bool(hits) and any("交通" in h["name"] for h in hits[:3]),
          str([h["name"] for h in hits]))

    hits = kb.search("武侯祠", city="杭州", k=3)
    check("城市没有卡时退回全库（不报错）", bool(hits), str([h["name"] for h in hits]))

    check("空查询返回空", kb.search("", city="成都") == [])

    print("\n===== 给模型用的上下文 =====")
    ctx = kb.context("锦里晚上有什么好吃的", city="成都", k=2)
    check("上下文包含卡名与来源",
          "锦里" in ctx and "来源" in ctx, ctx.splitlines()[0] if ctx else "空")
    # 事实字段在 front matter 里，必须一起喂给模型，否则它会说"资料里没有"
    ctx2 = kb.context("成都博物馆几点开门", city="成都", k=2)
    check("上下文包含开放时间等事实字段", "开放时间" in ctx2, ctx2[:80])

    print("\n===== 规模统计 =====")
    st = kb.stats()
    print(f"  卡片 {st['cards']} 张，城市 {st['cities']}")
    check("统计可用", st["cards"] >= 4)

    print("\n===== 全国通用层 =====")
    check("城市列表不含 _shared", "_shared" not in kb.cities(), str(kb.cities()))
    hits = kb.search("需要提前预约吗", city="成都", k=3)
    check("按城市搜也会带上通用卡",
          any(h["city"] == "全国" for h in hits), str([(h["name"], h["city"]) for h in hits]))
    check("结果里城市字段是'全国'或该城市",
          all(h["city"] in ("成都", "全国") for h in hits), str([h["city"] for h in hits]))
    check("通用卡不会被当成景点事实源", kb.fact_for("预约与门票常识", "成都") is None)

    # 结构约束：_shared 只放"办事规则"，不是景点，所以不该带门票/开放时间字段。
    # 带了也不会生效（fact_for 排除 national），但会让人误以为它能补事实。
    national = [c for c in kb.cards if (c.get("meta") or {}).get("scope") == "national"]
    check("通用卡不带事实字段（它是规则，不是景点）",
          national and all(not (c["meta"].get("ticket") or "").strip()
                           and not (c["meta"].get("open_time") or "").strip()
                           for c in national),
          str([c["meta"].get("name") for c in national]))
    check("通用卡不超过 5 张（越多越容易抢答）", len(national) <= 5, f"当前 {len(national)} 张")

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
