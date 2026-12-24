"""人工核实过的闭馆日（只写有来源的，不猜）

为什么要单独一个文件：
  高德只对部分场馆返回"周一 全天关闭"，大多数馆不返回。
  对没返回的，**不能按"博物馆通常周一闭馆"去推**——有些馆全年无休，
  猜错会让用户白跑一趟。所以这里只收"查到了明确公告"的：
    来源：场馆官方公众号/官网公告、本地宝等公开信息（2026-12 核对）

补一条就写一条；没核实的一律留空，检索时会显示"闭馆日未收录"。
"""
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from app.rag.cards import CARD_DIR           # noqa: E402
from app.rag.enrich_facts import update_card  # noqa: E402

# 名称 -> (闭馆说明, 来源备注)
VERIFIED = {
    "成都蜀锦织绣博物馆": ("周一闭馆", "馆方公告：周一闭馆"),
    "立巢航空博物馆": ("周一闭馆", "馆方信息：周一闭馆"),
    "成都永陵博物馆": ("", ""),          # 综合馆免费、文物区每日开放，无需写闭馆日
}


def main(city: str = "成都") -> int:
    directory = CARD_DIR / city
    changed = 0
    for name, (closed, _note) in VERIFIED.items():
        if not closed:
            continue
        path = directory / f"{name}.md"
        if not path.exists():
            print(f"  跳过（没有卡片）：{name}")
            continue
        if update_card(path, closed=closed):
            changed += 1
            print(f"  补闭馆日：{name} -> {closed}")
        else:
            print(f"  已存在或无法写入：{name}")
    print(f"共更新 {changed} 张")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
