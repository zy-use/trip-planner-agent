"""中文 BM25 —— 零依赖、零成本、可解释

为什么先不向量检索：
  语料只有几百张卡时，向量经常把"武侯祠门票要不要预约"召回到
  "武侯祠附近的酒店"，因为它们在"语义"上确实相邻。BM25 反而更准，
  而且能解释"为什么命中这一张"（命中了哪些词），出问题好排查。

中文分词：不引入 jieba（多一个依赖，还要下载词典），改用 **2-gram**：
  "预约" "约门" "门票" …… 对短查询足够好，且不需要任何外部资源。
  英文/数字按整词切。
"""
import math
import re
from typing import Dict, List, Tuple

CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
WORD = re.compile(r"[a-zA-Z0-9]+")

K1 = 1.5
B = 0.5

# 疑问词/口头语：几乎每张卡都能匹配上，留着只会让排名变成噪声
# （实测："下雨了怎么办"里的"怎么"让"预约与门票常识"里的"约不上怎么办"也拿了分）
STOPWORDS = {
    "怎么", "么办", "什么", "哪些", "哪个", "哪里", "去哪", "如何",
    "是否", "可以", "需要", "适合", "一下", "请问", "想问", "我们",
    "你们", "他们", "这个", "那个", "有没", "没有", "是不", "不是",
    "多少", "的话", "一般", "大概", "比较",
}


def tokenize(text: str) -> List[str]:
    """中文取 2-gram，英文数字取整词"""
    text = (text or "").lower()
    tokens: List[str] = []
    for m in CJK_RUN.finditer(text):
        seg = m.group()
        if len(seg) == 1:
            tokens.append(seg)
        else:
            tokens.extend(seg[i:i + 2] for i in range(len(seg) - 1))
    tokens.extend(WORD.findall(text))
    return [t for t in tokens if t not in STOPWORDS]


class BM25:
    """标准 BM25（k1=1.5, b=0.75），够用且不需要调参"""

    def __init__(self, docs: List[str]):
        self.docs = docs
        self.tokens = [tokenize(d) for d in docs]
        self.n = len(docs)
        self.doc_len = [len(t) for t in self.tokens]
        self.avg_len = (sum(self.doc_len) / self.n) if self.n else 0.0
        self.tf: List[Dict[str, int]] = []
        df: Dict[str, int] = {}
        for toks in self.tokens:
            counts: Dict[str, int] = {}
            for t in toks:
                counts[t] = counts.get(t, 0) + 1
            self.tf.append(counts)
            for t in counts:
                df[t] = df.get(t, 0) + 1
        # 平滑 idf：语料小的时候避免除零/负分
        self.idf = {t: math.log(1 + (self.n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def score(self, query: str, index: int) -> Tuple[float, List[str]]:
        """返回 (分数, 命中词)；命中词用来解释'为什么召回这张'"""
        q = tokenize(query)
        if not q or not self.idf:
            return 0.0, []
        total = 0.0
        hits: List[str] = []
        for term in q:
            idf = self.idf.get(term)
            if not idf:
                continue
            freq = self.tf[index].get(term, 0)
            if not freq:
                continue
            dl = self.doc_len[index] or 1
            denom = freq + K1 * (1 - B + B * dl / (self.avg_len or 1))
            total += idf * freq * (K1 + 1) / denom
            hits.append(term)
        return total, hits

    def search(self, query: str, k: int = 3) -> List[Tuple[int, float, List[str]]]:
        scored = []
        for i in range(self.n):
            score, hits = self.score(query, i)
            if score > 0:
                scored.append((i, score, sorted(set(hits))))
        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:k]
