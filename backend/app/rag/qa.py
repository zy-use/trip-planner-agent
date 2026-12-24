"""知识库问答：检索 → 组织语言 → 带引用返回

设计原则（和项目其他层一致）：
  1. **只依据检索到的卡片**回答，不让模型补充"它以为的"常识；
  2. 资料里没有的（尤其门票价格、开放时间），必须说"资料里没有"，
     并提示以高德/景区公示为准——这和 facts.py 的"高德优先"是同一套口径；
  3. **返回引用**：答案里用【卡片名】标注，响应里也带 citations，
     用户能核对你是不是瞎编的；
  4. 检索不到就直接说没收录，**不调用模型**（省一次调用，也不给模型编的机会）。
"""
from typing import Dict, List, Optional

from openai import OpenAI

from app.config import settings
from app.rag.index import get_kb
from app.rag.bm25 import tokenize

# 检索不到时的固定回答：宁可说不知道，也不让模型自由发挥
NO_HIT_ANSWER = (
    "知识库里没有收录这个问题相关的内容。"
    "你可以换个说法，或者直接看行程里的门票/开放时间（以景区公示为准）。"
)

SYSTEM_PROMPT = """你是旅行助手，回答严格遵守：
1. 只能使用「资料」里的内容，不要补充资料以外的细节、数字或建议；
2. 资料里没有的（尤其是门票价格、开放时间、是否预约），直接说"资料里没有"，
   并提示以景区公示或高德地图为准；
3. 引用资料时用【卡片名】标注来源，例如：武侯祠旺季要提前预约【预约与门票常识】；
4. 中文回答，控制在 6 行以内，能分点就用短句分点。"""

# 资料里通常很长，截断避免一次塞太多（BM25 已经挑过最相关的了）
MAX_CONTEXT_CHARS = 3000

# 相关度门槛：光看 BM25 分数不行——实测"火星上网红餐厅"靠一个"餐厅"就能拿 9 分，
# 和真正相关的问题（8-9 分）分不开。改看"命中了查询里多少个词"：
#   相关问题的命中覆盖率一般 >= 0.3，无关问题通常只命中 1 个词。
MIN_HITS = 2
MIN_COVERAGE = 0.3


def build_prompt(question: str, city: Optional[str], context: str) -> str:
    """拼提示词（不用 str.format，避免卡片里的花括号被当占位符）"""
    return (f"城市：{city or '未指定'}\n\n"
            f"资料：\n{context[:MAX_CONTEXT_CHARS]}\n\n"
            f"问题：{question}\n\n"
            f"请只依据上面的资料回答，并标注【卡片名】。")


def _citations(hits: List[Dict]) -> List[Dict]:
    return [
        {
            "name": h.get("name", ""),
            "city": h.get("city", ""),
            "source": (h.get("meta") or {}).get("source", ""),
            "updated": (h.get("meta") or {}).get("updated", ""),
            "score": h.get("score", 0),
        }
        for h in hits
    ]


def relevant(hit: Dict, question: str, vocab: set = None,
             city: str = None) -> bool:
    """这条命中是否"够相关"：命中词数量 + 覆盖率（只在语料里存在的词上算）

    "命中词"要排除城市名——问"成都火锅哪家好吃"时，光靠"成都"这两个字
    就凑够 2 个命中，会把一张只是提了句"火锅是本地体验"的城市卡判成相关。
    """
    query_terms = set(tokenize(question))
    matched = set(hit.get("hits") or [])
    if not query_terms or not matched:
        return False
    if vocab:
        query_terms &= vocab
        matched &= vocab
    if not query_terms:
        return False
    # 城市名不算"具体意图"
    city_terms = set(tokenize(city)) if city else set()
    strong = matched - city_terms
    if len(strong) < MIN_HITS:
        # 例外：只有 1 个有效词，但它出现在卡片的名称/标签里，说明这是"意图命中"。
        # 例："成都吃什么" 只有一个有效词"吃什"，而它正是城市卡的标签。
        meta = hit.get("meta") or {}
        title_tokens = set(tokenize(" ".join([
            meta.get("name", ""), meta.get("tags", ""), meta.get("type", "")])))
        if not (len(strong) == 1 and next(iter(strong)) in title_tokens):
            return False
    return len(matched) / len(query_terms) >= MIN_COVERAGE


def answer(question: str, city: Optional[str] = None, k: int = 3,
           client: Optional[OpenAI] = None) -> Dict:
    """返回 {"answer", "citations", "hits", "used_knowledge_base"}

    client 可注入（测试时传假的），避免每次单元测试都真调模型。
    """
    question = (question or "").strip()
    if not question:
        return {"answer": "问题不能为空", "citations": [], "hits": [],
                "used_knowledge_base": False}

    kb = get_kb()
    vocab = kb.vocab(city)
    hits = [h for h in kb.search(question, city=city, k=k)
            if relevant(h, question, vocab, city)]
    if not hits:
        return {"answer": NO_HIT_ANSWER, "citations": [], "hits": [],
                "used_knowledge_base": False}

    context = kb.context(question, city=city, k=k)
    client = client or OpenAI(api_key=settings.llm_api_key,
                              base_url=settings.llm_base_url, timeout=60)
    message = client.chat.completions.create(
        model=settings.llm_model,
        temperature=0.2,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": build_prompt(question, city, context)},
        ],
    ).choices[0].message

    return {
        "answer": (message.content or "").strip(),
        "citations": _citations(hits),
        "hits": [{"name": h.get("name", ""), "score": h.get("score", 0)} for h in hits],
        "used_knowledge_base": True,
    }
