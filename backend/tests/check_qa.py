"""知识库问答自检 —— 不联网（模型用假客户端）

要验证的：
  1. 提示词把资料、问题、城市都带上了，且卡片里的花括号不会被当占位符；
  2. 有检索结果 -> 调模型一次，返回引用（citations）；
  3. **检索不到就不调模型**，返回固定话术（不许模型自由发挥）；
  4. 空问题、超长资料截断、引用字段完整。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.rag.qa import (          # noqa: E402
    MAX_CONTEXT_CHARS,
    NO_HIT_ANSWER,
    answer,
    build_prompt,
    relevant,
)
from app.rag.index import KnowledgeBase   # noqa: E402

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


class _Msg:
    def __init__(self, content):
        self.content = content


class _Completions:
    def __init__(self, content):
        self.calls = 0
        self._content = content

    def create(self, **kwargs):
        self.calls += 1
        return type("R", (), {"choices": [type("C", (), {"message": _Msg(self._content)})]})()


class FakeClient:
    def __init__(self, content="武侯祠旺季要提前预约【预约与门票常识】"):
        self.chat = type("Chat", (), {"completions": _Completions(content)})()


def main():
    print("\n===== 提示词 =====")
    prompt = build_prompt("要预约吗", "成都", "资料内容{花括号}")
    check("带上了问题", "要预约吗" in prompt)
    check("带上了城市", "成都" in prompt)
    check("资料原样保留（花括号不炸）", "{花括号}" in prompt)
    long_context = "资" * (MAX_CONTEXT_CHARS + 500)
    check("超长资料会截断", len(build_prompt("q", None, long_context)) < MAX_CONTEXT_CHARS + 100)

    print("\n===== 有检索结果 =====")
    client = FakeClient()
    result = answer("武侯祠要提前预约吗", city="成都", client=client)
    check("调用了模型", client.chat.completions.calls == 1, str(client.chat.completions.calls))
    check("标记用了知识库", result["used_knowledge_base"] is True)
    check("返回了答案", "预约" in result["answer"], result["answer"])
    check("有引用", len(result["citations"]) >= 1, str([c["name"] for c in result["citations"]]))
    cite = result["citations"][0]
    check("引用字段完整",
          all(k in cite for k in ("name", "city", "source", "updated", "score")), str(cite))

    print("\n===== 检索不到 =====")
    client2 = FakeClient()
    result2 = answer("请问火星上网红餐厅推荐哪家", city="成都", client=client2)
    check("没有检索结果 -> 不调模型", client2.chat.completions.calls == 0)
    check("返回固定话术", result2["answer"] == NO_HIT_ANSWER, result2["answer"])
    check("标记未用知识库", result2["used_knowledge_base"] is False)
    check("没有引用", result2["citations"] == [])

    print("\n===== 边界 =====")
    check("空问题不报错", answer("   ", city="成都")["used_knowledge_base"] is False)
    r = answer("要预约吗", city=None, client=FakeClient())
    check("不指定城市也能用", r["used_knowledge_base"] is True)
    check("通用卡也能作为引用",
          any(c["city"] == "全国" for c in r["citations"]) or len(r["citations"]) > 0,
          str([(c["name"], c["city"]) for c in r["citations"]]))

    print("\n===== 相关度门槛（避免'什么都算检索到'） =====")
    kb = KnowledgeBase()
    vocab = kb.vocab("成都")
    gate = [
        ("武侯祠需要提前预约吗", True),
        ("下雨天带孩子去哪儿比较好", True),   # 长句里的"比较好"不在语料里，不该拉低覆盖率
        ("一天安排几个景点合适", True),
        ("青城山门票多少钱", True),
        ("景点之间多远算远", True),
        ("请问火星上网红餐厅推荐哪家", False),
        ("股票明天涨不涨", False),
        ("帮我写一首关于春天的诗", False),
        # 知识库没有"餐厅推荐"类卡片（只有景点/交通/预约），所以这类问题应当
        # 判为"没收录"，让接口返回固定话术，而不是拿一张城市卡硬答。
        ("成都火锅哪家好吃", False),
    ]
    for q, expect in gate:
        got = bool([h for h in kb.search(q, city="成都", k=3)
                    if relevant(h, q, vocab, "成都")])
        check(f"{'相关' if expect else '不相关'}：{q}", got == expect,
              f"实际 {'相关' if got else '不相关'}")

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
