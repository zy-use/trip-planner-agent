"""批量生成"骨架卡" —— 让知识库能覆盖到谈不上一张张手写的规模

定位（很重要）：
  知识库是**备底层**，不是事实源。所以骨架卡遵循两条：
    1. 事实字段（ticket/open_time/closed）**留空**，绝不猜——
       留空的卡在 facts.merge_* 里等于"没有卡片"，高德说啥就是啥；
    2. 正文只写**由 POI 类型推导的通用建议**（博物馆周一闭馆、户外看天气），
       这些话不需要核实单个景点，也不会误导。

  于是同一份数据有两种用法：
    检索用（问答/说明）：骨架卡也能召回，答得出"这是什么类型的点、该注意什么"；
    事实用（门票/时间）：只有填了事实字段的卡才参与合并与交叉校验。

覆盖全量的现实路径：
  高德按城市 + 分类批量拉 POI -> 生成骨架卡 -> coverage 报告列出"缺事实"的卡 ->
  人工/模型只补那几十张重要的 -> 其余长期保持骨架状态，不影响正确性。
"""
import argparse
import json
import re
from datetime import date
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from app.rag.cards import CARD_DIR

SKELETON_SOURCE = "amap.poi（骨架卡，事实字段待校）"

# 按 POI 类型给通用建议：这些话对"这一类地方"成立，不需要逐点核实
ADVICE_RULES = [
    (("博物馆", "展览", "美术馆", "科技馆", "纪念馆"), [
        "周一常见闭馆，出行前确认当周开放日与预约要求",
        "室内场所，雨天或高温天可以优先安排",
    ]),
    (("公园", "风景名胜", "植物园", "湿地"), [
        "户外为主，雨天体验明显变差，建议看当天天气再定",
        "上午人相对少，正午遮阴少",
    ]),
    (("寺庙", "道观", "教堂"), [
        "着装得体，部分殿宇禁止拍照，按现场标识来",
        "初一十五与节假日人多，尽量避开",
    ]),
    (("步行街", "古镇", "街区"), [
        "傍晚到夜间更热闹，白天相对普通",
        "人多时注意随身物品",
    ]),
    (("山", "滑雪场", "漂流"), [
        "对体力与装备有要求，预留半天以上",
        "天气不好时可能临时关闭，出发前确认",
    ]),
]
DEFAULT_ADVICE = [
    "高德未收录该点的详细介绍，建议出行前确认开放时间与预约要求",
]


def advice_for(poi_type: Optional[str]) -> List[str]:
    text = poi_type or ""
    for keywords, lines in ADVICE_RULES:
        if any(k in text for k in keywords):
            return list(lines)
    return list(DEFAULT_ADVICE)


def _slug(text: str) -> str:
    """文件名：去掉路径非法字符，保留中文（可读性比拼音更重要）"""
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "", str(text or "").strip())
    return cleaned[:60] or "未命名"


def card_markdown(poi: Dict, city: str, today: Optional[date] = None) -> str:
    """把一条 POI 渲染成骨架卡（事实字段留空）"""
    today = today or date.today()
    name = (poi.get("name") or "").strip() or "未命名"
    poi_type = (poi.get("type") or "").strip()
    address = (poi.get("address") or "").strip()
    lines = [f"- {line}" for line in advice_for(poi_type)]
    rating = poi.get("rating")
    return "\n".join([
        "---",
        "scope: poi",
        f"city: {city}",
        f"name: {name}",
        f"type: {poi_type.split(';')[-1] if poi_type else '景点'}",
        f"tags: {poi_type.replace(';', ',') if poi_type else ''}",
        f"updated: {today.isoformat()}",
        f"source: {SKELETON_SOURCE}",
        f"rating: {rating}" if rating else "rating:",
        "ticket:",
        "open_time:",
        "closed:",
        "status: skeleton",
        "---",
        "",
        f"# {name}",
        "",
        f"- 地址：{address or '高德未收录'}",
        *lines,
        "",
    ])


def write_cards(pois: Iterable[Dict], city: str, out_dir: Path = None) -> Dict:
    """写卡片，返回 {"written": n, "skipped": n, "dir": 路径}

    同名 POI 只写一次（高德同一地点常有多个条目），已存在的卡片不覆盖
    （避免把人工补过的事实字段冲掉——这是最容易犯的错）。
    """
    out_dir = Path(out_dir or (CARD_DIR / city))
    out_dir.mkdir(parents=True, exist_ok=True)

    # 跨来源去重：手写的"武侯祠"和高德返回的"成都武侯祠博物馆"是同一个地方，
    # 只按文件名判重会写两张卡。这里用"名字互相包含"来判。
    from app.rag.cards import load_cards

    existing = [(c.get("meta") or {}).get("name", "") for c in load_cards(out_dir)]

    def duplicated(name: str) -> bool:
        return any(name in e or e in name for e in existing if e)

    written = skipped = 0
    for poi in pois or []:
        name = (poi.get("name") or "").strip()
        if not name:
            skipped += 1
            continue
        if duplicated(name):
            skipped += 1
            continue
        path = out_dir / f"{_slug(name)}.md"
        if path.exists():
            skipped += 1
            continue
        path.write_text(card_markdown(poi, city), encoding="utf-8")
        existing.append(name)
        written += 1
    return {"written": written, "skipped": skipped, "dir": str(out_dir)}


def coverage(city: Optional[str] = None, directory: Path = None) -> Dict:
    """统计知识库覆盖度：多少张卡、多少张有事实字段、多少张还是骨架

    这是"全量建设"能不能落地的关键视图：它把"还差什么"变成可执行清单，
    而不是一句"知识库还没建完"。
    """
    from app.rag.cards import load_cards

    cards = load_cards(directory)
    rows = []
    for card in cards:
        meta = card.get("meta") or {}
        if city and meta.get("city") != city:
            continue
        has_fact = any((meta.get(k) or "").strip() for k in ("ticket", "open_time", "closed"))
        # 城市卡 / 通用卡本来就没有门票开放时间，不算"缺事实"
        if (meta.get("type") or "") in ("城市", "通用") or meta.get("scope") == "national":
            kind = "city"
        else:
            kind = "filled" if has_fact else "skeleton"
        rows.append({
            "city": meta.get("city"),
            "name": meta.get("name"),
            "has_fact": has_fact,
            "has_ticket": bool((meta.get("ticket") or "").strip()),
            "kind": kind,
        })
    total = len(rows)
    filled = sum(1 for r in rows if r["kind"] == "filled")
    ticket_filled = sum(1 for r in rows if r["has_ticket"])
    city_cards = sum(1 for r in rows if r["kind"] == "city")
    return {
        "city": city or "全部",
        "total": total,
        "filled": filled,
        "ticket_filled": ticket_filled,
        "skeleton": total - filled - city_cards,
        "city_cards": city_cards,
        "missing": [r["name"] for r in rows if r["kind"] == "skeleton"],
    }


def write_index(city: str, directory: Path = None) -> Path:
    """生成 INDEX.md：把卡片按类型分组列出来，解决"翻 100 多个文件找不到"的问题

    为什么不改用子目录分区：
      检索靠卡片字段（city/scope/tags），不靠目录；而"按片区/按类型"分区会带来
      归属判断（一个景区跨两个区、宽窄巷子既是购物街又是景点），维护成本高于收益。
      先用一个自动生成的索引文件解决浏览问题，等单城市超过 300 张再谈分区。
    """
    from app.rag.cards import load_cards

    directory = Path(directory or (CARD_DIR / city))
    cards = [c for c in load_cards(directory) if (c.get("meta") or {}).get("city") == city]
    groups: Dict[str, List[Dict]] = {}
    for card in cards:
        kind = (card.get("meta") or {}).get("type") or "其他"
        groups.setdefault(kind, []).append(card)

    lines = [f"# {city} 知识库索引", "",
             f"共 {len(cards)} 张卡片（本文件由 `python -m app.rag.generate --index` 生成，勿手改）", ""]
    for kind in sorted(groups, key=lambda k: (-len(groups[k]), k)):
        members = sorted(groups[kind], key=lambda c: (c.get("meta") or {}).get("name", ""))
        lines.append(f"## {kind}（{len(members)}）")
        for card in members:
            meta = card.get("meta") or {}
            name = meta.get("name", "")
            filled = "✅" if any((meta.get(k) or "").strip() for k in ("ticket", "open_time")) else "·"
            file = Path(card["path"]).name
            lines.append(f"- {filled} [{name}](./{file})")
        lines.append("")
    out = directory / "INDEX.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="知识库骨架卡生成 / 覆盖度报告")
    parser.add_argument("--city", help="城市名，如 成都")
    parser.add_argument("--pois", help="POI 列表 JSON 文件（[{name,type,address}]）")
    parser.add_argument("--coverage", action="store_true", help="只看覆盖度，不写卡片")
    parser.add_argument("--index", action="store_true", help="生成 INDEX.md（按类型分组）")
    args = parser.parse_args(argv)

    if args.index:
        path = write_index(args.city)
        print(f"已生成 {path}")
        return 0

    if args.coverage:
        report = coverage(args.city)
        print(f"{report['city']}：{report['total']} 张卡，"
              f"已填事实 {report['filled']} 张，骨架 {report['skeleton']} 张，"
              f"城市卡 {report['city_cards']} 张")
        print(f"  其中有门票价的 {report['ticket_filled']} 张"
              f"（高德对景点基本不提供票价，这部分需要人工或票务接口）")
        if report["missing"]:
            print("待补事实的卡片（前 20 个）：")
            for name in report["missing"][:20]:
                print(f"  - {name}")
        return 0

    if not args.pois:
        parser.print_help()
        return 2

    # utf-8-sig：Windows 上导出的 JSON 常带 BOM，用 utf-8 读会直接报错
    raw = json.loads(Path(args.pois).read_text(encoding="utf-8-sig"))
    # 允许两种写法：纯数组，或 {"pois": [...]}（高德接口的返回形状）
    if isinstance(raw, dict):
        raw = raw.get("pois") or raw.get("data") or raw.get("items") or []
    if not isinstance(raw, list):
        print("POI 文件格式不对：期望数组，或 {\"pois\": [...]}")
        return 2
    pois = [p for p in raw if isinstance(p, dict)]
    result = write_cards(pois, args.city or "未命名城市")
    print(f"写入 {result['written']} 张，跳过 {result['skipped']} 张 -> {result['dir']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
