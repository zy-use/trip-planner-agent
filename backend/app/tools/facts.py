"""事实合并层：高德 与 知识库 的取值规则

核心问题是"两个来源都有门票/开放时间时听谁的"。这里定死一套规则，
不让不同地方各自判断（否则同一份行程里会出现两个口径）：

  双方都有：
    一致    -> 用高德，confidence=confirmed，source=amap+kb（等于交叉验证通过）
    不一致  -> 用高德，confidence=conflict，note 里写清两边的值和时间
  只有高德：用高德（原行为不变）
  只有知识库：用知识库，confidence=static，note 标明"高德未收录 + 更新日期"
  都没有：unknown（提示以景区公示为准）

为什么冲突时用高德：它和坐标、路线同源，改一个不改另一个会造成内部矛盾；
但**冲突必须显式暴露**，让人工去修卡片或反馈高德，而不是悄悄吞掉。

开放时间还多一层价值：知识库能提供"周一闭馆"这类高德没有的信息，
排程器里的 closed_on() 正好能吃这个字段——这是补缺口最实在的收益。
"""
import re
from typing import Dict, Optional, Tuple

TIME_RANGE = re.compile(r"(\d{1,2}):(\d{2})\s*[-–~至]\s*(\d{1,2}):(\d{2})")
ALL_DAY = {"00:00-24:00", "0:00-24:00", "全天开放"}

# 知识库超过这么多天没更新，就降级提示（攻略类信息半年就可能变）
STALE_DAYS = 180


def parse_ticket(text) -> Optional[int]:
    """把卡片里的票价值解析成整数：'免费'->0，'50'->50，'50元'->50，其他->None"""
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    if "免费" in s:
        return 0
    m = re.search(r"\d+", s)
    return int(m.group()) if m else None


def normalize_window(text) -> Optional[Tuple[int, int]]:
    """开放时间统一成 (开门分钟, 关门分钟)，用来判断"两边其实一样" """
    if not text:
        return None
    s = str(text).strip()
    if "全天" in s:
        return 0, 24 * 60
    m = TIME_RANGE.search(s)
    if not m:
        return None
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    start, end = h1 * 60 + m1, h2 * 60 + m2
    if end <= start:
        end = 24 * 60
    return start, end


def _updated_note(kb: Dict) -> str:
    updated = (kb or {}).get("updated") or "未标注日期"
    return f"知识库更新于 {updated}"


def merge_ticket(amap_price: Optional[int], kb: Optional[Dict]) -> Dict:
    """门票合并，返回 PriceQuote 的字段（basis/source/confidence/note/value）

    kb 形如 {"ticket": 50, "updated": "2026-12-01", "source": "景区官网"}
    """
    kb_price = parse_ticket((kb or {}).get("ticket"))
    base = {"basis": "挂牌价", "value": None, "min_value": None, "max_value": None}

    if amap_price is None and kb_price is None:
        return {**base, "source": "none", "confidence": "unknown",
                "note": "高德与知识库都没有收录票价，以景区公示为准"}

    if amap_price is None:
        return {**base, "value": float(kb_price), "source": "kb.card",
                "confidence": "static",
                "note": f"高德未收录，取自知识库（{_updated_note(kb)}），以景区公示为准"}

    if kb_price is None:
        return {**base, "value": float(amap_price), "source": "amap.poi.cost",
                "confidence": "confirmed" if amap_price else "confirmed",
                "note": "确认免费" if amap_price == 0 else ""}

    if int(amap_price) == int(kb_price):
        return {**base, "value": float(amap_price), "source": "amap+kb",
                "confidence": "confirmed", "note": ""}

    return {**base, "value": float(amap_price), "source": "amap.poi.cost",
            "confidence": "conflict",
            "note": f"两边不一致：高德 {amap_price} 元 / 知识库 {kb_price} 元"
                    f"（{_updated_note(kb)}）；已按高德，建议以景区公示为准"}


def merge_open_time(amap_main: Optional[str], amap_note: Optional[str],
                    kb: Optional[Dict]) -> Tuple[str, str]:
    """开放时间合并，返回 (open_time, open_time_note)

    高德有就用高德；高德没有但有知识库就用知识库；
    两边都有但不一致 -> 用高德，并在 note 里写明差异。
    另外把知识库的"周一闭馆"之类的关闭日拼进 note，排程器的 closed_on() 会用它。
    """
    kb_open = (kb or {}).get("open_time") or ""
    kb_closed = (kb or {}).get("closed") or ""
    main = (amap_main or "").strip()
    note = (amap_note or "").strip()

    if not main and kb_open:
        main = kb_open.strip()
        note = "；".join(x for x in [note, f"高德未收录开放时间，取自知识库（{_updated_note(kb)}）"] if x)

    elif main and kb_open:
        a, b = normalize_window(main), normalize_window(kb_open)
        if a and b and a == b:
            # 一致是常态，不往 note 里塞"与知识库一致"——每个景点都挂一句等于噪音。
            # source=amap+kb 已经在数据里体现过交叉校验了。
            pass
        elif a and b and (_contains(a, b) or _contains(b, a)):
            # 知识库的时间可能是从高德的分季节数据里"取交集"得来的（更保守），
            # 这种"包含关系"不算冲突——否则每条卡都会报一次假冲突。
            note = "；".join(x for x in [note, "知识库按更严时段收录"] if x)
        elif a and b:
            note = "；".join(x for x in [
                note,
                f"开放时间不一致：高德 {main} / 知识库 {kb_open}（{_updated_note(kb)}），已按高德"] if x)

    if kb_closed:
        note = "；".join(x for x in [note, f"知识库：{kb_closed}"] if x)

    return main, note


def conflicts_of(ticket: Dict, open_note: str) -> Optional[str]:
    """把冲突整理成一句给人看的提示；没有冲突返回 None"""
    if ticket.get("confidence") == "conflict":
        return "门票" + str(ticket.get("note"))
    if "开放时间不一致" in (open_note or ""):
        return "开放时间" + open_note.split("开放时间不一致：", 1)[1].split("，已按高德")[0]
    return None


def _contains(outer: Tuple[int, int], inner: Tuple[int, int]) -> bool:
    """时间窗包含关系：一边比另一边更宽，说明只是口径不同，不是矛盾"""
    return outer[0] <= inner[0] and outer[1] >= inner[1]
