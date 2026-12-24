"""门票清单的导出 / 导入 —— 把"要人工确认的几百行"变成一张 Excel 表

为什么用 CSV 而不是直接改卡片：
  106 张卡要填票价，一张张打开 markdown 填是不现实的。
  CSV 能被 Excel 直接打开、编辑、再读回来，且不引入新依赖。

两个细节（都踩过）：
  1. **导出必须带 BOM（utf-8-sig）**，否则 Windows 的 Excel 打开中文全是乱码；
  2. **导入不要覆盖已有票价**（除非 --force）——人工填过的值优先，
     这条和 enrich_facts 里"人工卡不许自动覆盖"是同一个原则。
"""
import csv
from pathlib import Path
from typing import Dict, List, Optional

from app.rag.enrich_facts import update_card
from app.tools.facts import parse_ticket


def _same_price(a: str, b: str) -> bool:
    """'0' 与 '免费' 语义相同，不能因为写法不同就重复写入（会被人工卡保护挡下）"""
    pa, pb = parse_ticket(a), parse_ticket(b)
    if pa is not None and pb is not None:
        return pa == pb
    return (a or "").strip() == (b or "").strip()

# 表头用中文：这张表是给人填的
FIELDS = ["名称", "城市", "类型", "评分", "票价", "闭馆日", "开放时间"]
# 允许英文表头（程序生成/第三方导出也能读）
ALIASES = {
    "name": "名称", "city": "城市", "type": "类型", "rating": "评分",
    "ticket": "票价", "closed": "闭馆日", "open_time": "开放时间",
}
DEFAULT_OUT_DIR = Path(__file__).resolve().parents[2] / "data" / "tickets"


def export_city(city: str, cards_dir: Path = None, out_path: Path = None) -> Path:
    """导出该城市所有 POI 卡的票价清单（已有的票价也带上，方便核对）"""
    from app.rag.cards import CARD_DIR, load_cards

    cards_dir = Path(cards_dir or (CARD_DIR / city))
    rows: List[Dict] = []
    for card in load_cards(cards_dir):
        meta = card.get("meta") or {}
        if meta.get("scope") == "national" or meta.get("type") == "城市":
            continue
        rows.append({
            "名称": meta.get("name", ""),
            "城市": meta.get("city", city),
            "类型": meta.get("type", ""),
            "评分": meta.get("rating", ""),
            "票价": meta.get("ticket", ""),
            "闭馆日": meta.get("closed", ""),
            "开放时间": meta.get("open_time", ""),
        })
    # 按评分从高到低：热门的排在前面，先填重要的
    rows.sort(key=lambda r: -(float(r["评分"]) if str(r["评分"]).replace(".", "", 1).isdigit() else 0))

    out_path = Path(out_path or (DEFAULT_OUT_DIR / f"{city}.csv"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig：给 Excel 的 BOM，否则中文乱码
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return out_path


def _normalize_row(row: Dict[str, str]) -> Dict[str, str]:
    """把英文表头/多余空格统一成中文键"""
    out: Dict[str, str] = {}
    for key, value in (row or {}).items():
        if key is None:
            continue
        clean = key.strip()
        clean = ALIASES.get(clean.lower(), clean)
        out[clean] = (value or "").strip()
    return out


def import_city(city: str, path: Path, cards_dir: Path = None,
                force: bool = False) -> Dict:
    """读回填好的清单，写进卡片。返回统计

    只处理"票价/闭馆日/开放时间"三列；空行、空值跳过。
    """
    from app.rag.cards import CARD_DIR, load_cards

    cards_dir = Path(cards_dir or (CARD_DIR / city))
    by_name = {}
    for card in load_cards(cards_dir):
        meta = card.get("meta") or {}
        name = (meta.get("name") or "").strip()
        if name:
            by_name[name] = (Path(card["path"]), meta)

    stats = {"rows": 0, "updated": 0, "skipped_empty": 0, "unchanged": 0,
             "not_found": [], "failed": []}
    with Path(path).open("r", encoding="utf-8-sig", newline="") as f:
        for raw in csv.DictReader(f):
            row = _normalize_row(raw)
            stats["rows"] += 1
            name = row.get("名称", "")
            ticket = row.get("票价", "")
            closed = row.get("闭馆日", "")
            open_time = row.get("开放时间", "")
            note = row.get("备注", "")
            if not name:
                continue
            if not (ticket or closed or open_time):
                stats["skipped_empty"] += 1
                continue
            entry = by_name.get(name)
            if not entry:
                stats["not_found"].append(name)
                continue
            card_path, meta = entry
            # 三个字段都没带来新信息 -> 算"无变化"，不是失败
            same = ((not ticket) or _same_price(ticket, meta.get("ticket") or "")) \
                and ((not open_time) or open_time == (meta.get("open_time") or "")) \
                and ((not closed) or closed == (meta.get("closed") or "")) \
                and ((not note) or note == (meta.get("price_note") or ""))
            if same and not force:
                stats["unchanged"] += 1
                continue
            if not update_card(card_path, open_time=open_time, closed=closed,
                               ticket=ticket, force=force, allow_curated=force,
                               price_note=note):
                stats["failed"].append(name)
                continue
            stats["updated"] += 1
    return stats


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="门票清单导出/导入")
    parser.add_argument("--city", required=True)
    parser.add_argument("--export", action="store_true", help="导出 CSV 模板")
    parser.add_argument("--import-file", help="读回填好的 CSV")
    parser.add_argument("--force", action="store_true", help="覆盖已填的票价")
    args = parser.parse_args(argv)

    if args.export:
        path = export_city(args.city)
        print(f"已导出 {path}")
        print("用 Excel 打开，只填「票价」列（免费写 0 或 '免费'），改完运行 --import-file")
        return 0

    if args.import_file:
        stats = import_city(args.city, Path(args.import_file), force=args.force)
        print(f"读取 {stats['rows']} 行，更新 {stats['updated']} 张卡，"
              f"空行跳过 {stats['skipped_empty']}，无变化 {stats.get('unchanged', 0)}")
        if stats["not_found"]:
            print(f"  找不到对应卡片：{'、'.join(stats['not_found'][:5])}")
        if stats["failed"]:
            print(f"  没改成功（已有人工值？）：{'、'.join(stats['failed'][:5])}")
        return 0

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
