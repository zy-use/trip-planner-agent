"""知识库体检：这份知识库够不够支撑一份"成都攻略"

不凭感觉评估，直接数：
  1. 每张卡的事实字段（票/时间/闭馆）齐不齐；
  2. 正文是"骨架"（只有通用建议）还是"写过的攻略"；
  3. 评分靠前的景点里，有多少是完整的。
"""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from app.rag.cards import load_cards   # noqa: E402


def main(city: str = "成都") -> int:
    cards = [c for c in load_cards()
             if (c["meta"].get("city") or "") == city
             and c["meta"].get("type") != "城市"]
    if not cards:
        print(f"{city}：没有卡片")
        return 1

    def has(c, key):
        return bool((c["meta"].get(key) or "").strip())

    def skeleton(c):
        return "骨架" in (c["meta"].get("source") or "")

    total = len(cards)
    tick = sum(1 for c in cards if has(c, "ticket"))
    hours = sum(1 for c in cards if has(c, "open_time"))
    closed = sum(1 for c in cards if has(c, "closed"))
    content = sum(1 for c in cards if not skeleton(c))

    print(f"== {city} 知识库体检 ==")
    print(f"景点卡 {total} 张")
    print(f"  门票价   {tick:>3} / {total}  ({tick / total:.0%})")
    print(f"  开放时间 {hours:>3} / {total}  ({hours / total:.0%})")
    print(f"  闭馆日   {closed:>3} / {total}  ({closed / total:.0%})")
    print(f"  写过攻略正文 {content:>3} / {total}  ({content / total:.0%})  ← 最大缺口")

    print("\n评分前 15 的景点状态（票/时/文 = 有票价/有开放时间/有攻略正文）：")
    ranked = sorted(cards, key=lambda c: -(float(c["meta"]["rating"])
                                           if c["meta"].get("rating") else 0))
    for c in ranked[:15]:
        m = c["meta"]
        flags = [(("票" if has(c, "ticket") else "-")),
                 (("时" if has(c, "open_time") else "-")),
                 (("文" if not skeleton(c) else "-"))]
        print(f"  {m.get('name', ''):<22} {m.get('rating') or '—':<4} "
              f"{'/'.join(flags):<8} 正文 {len(c['body']):>4} 字")

    print("\n结论参考：")
    print("  - 票/时/文 三个都有 → 可以直接写进行程并回答'多少钱、几点开、看点'")
    print("  - 只有票/时      → 能排行程、能算预算，但答不出'怎么玩'")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "成都"))
