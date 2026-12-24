"""知识库检索入口 —— 只做"找回哪几张卡"，不做生成

分层原则：
  - 检索层（这里）：给一个问题和城市，返回最相关的几张卡 + 命中词；
  - 生成层（以后接）：把卡片内容塞进提示词让模型组织语言。
  分开之后，"答得不对"能定位到是**检索没召回**还是**模型瞎说**。

按城市分索引：成都问"武侯祠"不应该召回杭州的"武侯祠"（如果有），
而且城市过滤能显著减少误召回。
"""
from typing import Dict, List, Optional

from app.rag.bm25 import BM25
from app.rag.cards import CARD_DIR, body_text, load_cards, title_text

# 正文命中的权重：标题/标签是"这张卡讲什么"，正文是"顺带提到"。
# 0.35 是在 120+ 张卡的语料上试出来的：再高会让"正文提到一句"的卡抢答，
# 再低会让内容详实的长卡（城市卡/通用卡）吃亏。
BODY_WEIGHT = 0.35

# 名称命中加权：用户问"武侯祠门票怎么约"时，必须是"武侯祠"这张卡排第一，
# 而不是正文里提过一句武侯祠的"锦里"。BM25 只看词频，名称匹配得单独加分。
NAME_BONUS_EXACT = 6.0      # 卡片名出现在问句里
NAME_BONUS_PARTIAL = 3.0    # 问句是卡片名的一部分（"武侯祠" vs "武侯祠博物馆"）

# 通用卡（全国适用）单独成组，任何城市检索都会带上它
NATIONAL_KEY = "__national__"

# 注意：这里曾经给通用卡加过固定分（+1.5），想解决"泛问题落到通用答案"，
# 结果是通用卡互相抢答（"下雨了怎么办"被"预约与门票常识"抢走）。
# 泛问题的召回应该靠**卡片里写全同义词**（见 雨天与高温应对 的 tags），
# 而不是给整类卡加分——加分是"一刀切"，会把相关性判断让位给类别先验。


def _name_bonus(query: str, name: str) -> float:
    q, n = (query or "").strip(), (name or "").strip()
    if not q or not n:
        return 0.0
    if n in q:
        return NAME_BONUS_EXACT
    if q in n:
        return NAME_BONUS_PARTIAL
    return 0.0


# 标签命中：tags 是人手写的"意图词"（下雨/亲子/行程节奏），命中它比正文里
# 顺带提到一次更可信。每命中一个词 +0.6，最多 +1.8（防止标签堆得多的卡刷分）。
TAG_BONUS_EACH = 0.6
TAG_BONUS_CAP = 1.8


def _tag_bonus(query: str, tags: str) -> float:
    from app.rag.bm25 import tokenize

    if not query or not tags:
        return 0.0
    tag_tokens = set(tokenize(tags.replace(",", " ").replace("，", " ")))
    hits = sum(1 for t in set(tokenize(query)) if t in tag_tokens)
    return min(TAG_BONUS_CAP, hits * TAG_BONUS_EACH)


class KnowledgeBase:
    def __init__(self, directory=None):
        self.cards = load_cards(directory or CARD_DIR)
        self._indexes: Dict[str, BM25] = {}
        self._groups: Dict[str, List[Dict]] = {}
        self._build()

    # ------------------------------------------------------------------
    def _build(self) -> None:
        groups: Dict[str, List[Dict]] = {}
        for card in self.cards:
            meta = card.get("meta") or {}
            key = NATIONAL_KEY if meta.get("scope") == "national" else (meta.get("city") or "未知")
            groups.setdefault(key, []).append(card)
        for city, cards in groups.items():
            self._groups[city] = cards
            # 标题/标签一个索引，正文一个索引，打分时按权重合并（BM25F 的简化版）
            self._indexes[city] = (
                BM25([title_text(c) for c in cards]),
                BM25([body_text(c) for c in cards]),
            )

    def cities(self) -> List[str]:
        return sorted(k for k in self._groups if k != NATIONAL_KEY)

    def has_card(self, name: str, city: Optional[str] = None) -> bool:
        """知识库里有没有这个地点的卡（判断"排进行程的点我们讲不讲得出来"）"""
        target = (name or "").strip()
        if not target:
            return False
        for card in self.cards:
            meta = card.get("meta") or {}
            if city and meta.get("city") != city:
                continue
            card_name = (meta.get("name") or "").strip()
            if card_name and (card_name == target
                              or target in card_name or card_name in target):
                return True
        return False

    def vocab(self, city: Optional[str] = None) -> set:
        """检索词表：用来判断"一个查询词到底是不是语料里存在的"

        为什么需要：长句里的"比较好""哪儿"这类词在语料里根本不存在，
        如果把它们算进"覆盖率"的分母，真正相关的问题反而会被判成不相关。
        """
        keys = [city] if city and city in self._groups else list(self._groups)
        if city and city in self._groups and NATIONAL_KEY in self._groups:
            keys = [city, NATIONAL_KEY]
        words = set()
        for key in keys:
            title_index, body_index = self._indexes[key]
            words |= set(title_index.idf) | set(body_index.idf)
        return words

    def stats(self) -> Dict:
        return {
            "cards": len(self.cards),
            "cities": {city: len(cards) for city, cards in self._groups.items()},
        }

    # ------------------------------------------------------------------
    def search(self, query: str, city: Optional[str] = None, k: int = 3) -> List[Dict]:
        """返回 [{name, meta, body, score, hits}, ...]

        city 给了就只在该城市的卡里搜；该城市没有卡则退回全库（并标注 city_fallback=True）。
        """
        if not self.cards or not (query or "").strip():
            return []

        if city and city in self._groups:
            # 指定城市：查该城市 + 全国通用（否则"预约常识"这类卡永远查不到）
            keys = [city] + ([NATIONAL_KEY] if NATIONAL_KEY in self._groups else [])
        else:
            keys = list(self._groups)
        groups = [(k, self._groups[k], self._indexes[k]) for k in keys]

        results: List[Dict] = []
        for group_city, cards, index in groups:
            title_index, body_index = index
            # 两个索引各自打分，然后按 1.0 / 0.35 合并
            merged: Dict[int, Dict] = {}
            for i, score, hits in title_index.search(query, k=len(cards)):
                merged[i] = {"score": score, "hits": set(hits)}
            for i, score, hits in body_index.search(query, k=len(cards)):
                item = merged.setdefault(i, {"score": 0.0, "hits": set()})
                item["score"] += score * BODY_WEIGHT
                item["hits"] |= set(hits)

            ranked = sorted(merged.items(), key=lambda kv: kv[1]["score"], reverse=True)[:k]
            for i, info in ranked:
                card = cards[i]
                score = info["score"]
                hits = sorted(info["hits"])
                meta = card.get("meta") or {}
                results.append({
                    "name": meta.get("name") or "",
                    "city": meta.get("city") or ("全国" if group_city == NATIONAL_KEY else group_city),
                    "meta": meta,
                    "body": card.get("body") or "",
                    "score": round(score
                                   + _name_bonus(query, meta.get("name", ""))
                                   + _tag_bonus(query, meta.get("tags", "")), 3),
                    "hits": hits,
                })
        results.sort(key=lambda r: r["score"], reverse=True)
        return results[:k]

    def context(self, query: str, city: Optional[str] = None, k: int = 3) -> str:
        """把命中的卡片拼成给模型看的上下文（以后问答接口直接用）"""
        hits = self.search(query, city=city, k=k)
        if not hits:
            return ""
        blocks = []
        for item in hits:
            meta = item["meta"]
            header = f"【{item['name']}｜{item['city']}】来源：{meta.get('source', '未标注')}"
            # 事实字段在 front matter 里，不在正文里。不带给模型，它就只能说"资料里没有"。
            facts = []
            if meta.get("open_time"):
                facts.append(f"开放时间 {meta['open_time']}")
            if meta.get("closed"):
                facts.append(f"闭馆 {meta['closed']}")
            if meta.get("ticket"):
                raw_ticket = str(meta["ticket"]).strip()
                # "0" 直接给模型看，它会说"门票0"；写成"免费"更像人话
                shown = "免费" if raw_ticket in ("0", "0.0", "免费") else f"{raw_ticket} 元"
                note = (meta.get("price_note") or "").strip()
                facts.append(f"门票 {shown}" + (f"（{note}）" if note else ""))
            if meta.get("rating"):
                facts.append(f"高德评分 {meta['rating']}")
            if facts:
                header += "\n事实：" + "；".join(facts)
            blocks.append(f"{header}\n{item['body']}")
        return "\n\n".join(blocks)

    # ------------------------------------------------------------------
    def fact_for(self, name: str, city: Optional[str] = None) -> Optional[Dict]:
        """按景点名取卡片里的事实字段（ticket/open_time/closed/updated）

        匹配顺序：完全一致 -> 名称互相包含（"武侯祠" 命中 "武侯祠博物馆"）。
        找不到返回 None —— 上层会退回"只有高德"的路径。
        """
        target = (name or "").strip()
        if not target or not self.cards:
            return None

        def same_city(card):
            meta = card.get("meta") or {}
            # 通用卡不是"某个景点"，不能用来补事实
            if meta.get("scope") == "national":
                return False
            return not city or meta.get("city") == city

        exact = [c for c in self.cards
                 if same_city(c) and (c.get("meta") or {}).get("name", "").strip() == target]
        fuzzy = [c for c in self.cards
                 if same_city(c) and target
                 and (target in (c.get("meta") or {}).get("name", "")
                      or (c.get("meta") or {}).get("name", "") in target)]
        card = (exact or fuzzy or [None])[0]
        if not card:
            return None
        meta = card.get("meta") or {}
        if not any(meta.get(k) for k in ("ticket", "open_time", "closed")):
            return None                     # 这张卡没写事实字段，等于没有
        return {"name": meta.get("name", ""), "city": meta.get("city", ""),
                "ticket": meta.get("ticket"), "open_time": meta.get("open_time"),
                "closed": meta.get("closed"), "updated": meta.get("updated", ""),
                "source": meta.get("source", "")}


_default: Optional[KnowledgeBase] = None


def get_kb() -> KnowledgeBase:
    """进程内单例：索引很小，构建一次就够；卡片改了重启服务即可"""
    global _default
    if _default is None:
        _default = KnowledgeBase()
    return _default
