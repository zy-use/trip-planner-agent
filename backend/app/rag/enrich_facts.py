"""用高德的营业时间给卡片补 open_time / closed

为什么只补开放时间、不补门票：
  开放时间：高德 `business.opentime_week` 是真实营业时间（景区自己维护的），
    解析后可以直接写进卡片，属于"抄"而不是"编"。
  门票价格：高德对景点基本不提供票价（POI 的 cost 对景点恒为空）。
    任何"补"都只能是猜测，而猜错的数字会和景区公示打架——这条底线在
    tools/facts.py 里写死了（冲突时以高德为准，但高德本来就没有）。
    所以 ticket 保持空，等有可靠来源（你给的清单 / 票务接口）再填。

高德的时间文本非常脏，实测长这样：
  07/04-08/31 周二–周四, 周日 09:00–18:30开放 最晚进入18:00；
  07/04-08/31 周五–周六 09:00–20:30开放；07/04-08/31 周一 全天不开放；
  09/01-12/31 周一 全天不开放；劳动节,端午节,中秋节,国庆节 09:00–20:30开放

解析策略（保守优先：宁可早关门，也别把景点排在关门之后）：
  - 窗口数量多于一个时：开门取最早、关门取最早 -> 交集式的保守窗口；
  - "24小时/全天开放" -> 全天开放；
  - 出现"周一 全天不开放" -> closed 写"周一闭馆"；如果同时出现"节假日"字样，
    补一句"法定节假日除外"。
"""
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

WINDOW_RE = re.compile(r"(\d{1,2}):(\d{2})\s*[-–—~至到]\s*(\d{1,2}):(\d{2})")
# 高德对"闭馆"的说法很杂：不开放 / 闭馆 / 闭园 / 停馆 / 休馆 / 休息 / 关闭
CLOSED_RE = re.compile(
    r"(?:每周)?\s*周([一二三四五六日天])\s*(?:全天)?\s*"
    r"(?:不开放|不售票|闭馆|闭园|停馆|休馆|休息|关闭)")
ALL_DAY_WORDS = ("24小时", "全天开放", "全天营业")
HOLIDAY_WORDS = ("劳动节", "国庆", "春节", "元旦", "节假日", "法定假日")


def parse_opentime(text: Optional[str]) -> Dict[str, str]:
    """把高德的 opentime_week 解析成 {"open_time", "closed", "note"}

    返回空字符串表示"这条解析不出来"，调用方就不要覆盖卡片里的原值。
    """
    raw = (text or "").strip()
    if not raw:
        return {"open_time": "", "closed": "", "note": ""}

    closed_days = sorted({m.group(1) for m in CLOSED_RE.finditer(raw)})
    closed = ""
    if closed_days:
        days = "、".join(f"周{d}" for d in closed_days)
        closed = f"{days}闭馆"
        if any(word in raw for word in HOLIDAY_WORDS):
            closed += "（法定节假日除外）"

    if any(word in raw for word in ALL_DAY_WORDS):
        return {"open_time": "全天开放", "closed": closed, "note": ""}

    windows: List[Tuple[int, int]] = []
    for m in WINDOW_RE.finditer(raw):
        h1, m1, h2, m2 = (int(g) for g in m.groups())
        start, end = h1 * 60 + m1, h2 * 60 + m2
        if end <= start:            # 跨零点（如 18:00-02:00）
            end = 24 * 60
        windows.append((start, end))

    if not windows:
        return {"open_time": "", "closed": closed, "note": ""}

    open_min = min(w[0] for w in windows)
    close_max = max(w[1] for w in windows)

    # 00:00-24:00 这种其实就是全天
    if open_min == 0 and close_max >= 24 * 60:
        return {"open_time": "全天开放", "closed": closed, "note": ""}

    # 保守取"最早的关门时间"：
    #   分季节/分星期（周二到周日 17:00、周五周六 20:30）时，取最晚会把游客
    #   排到"实际已关门"的时段——晚上 7 点跑去 17:00 就关门的博物馆，代价更大。
    #   反过来，分时段营业（10:00-12:00 / 14:00-17:00）会得出 10:00-12:00，
    #   排程可能因此跳过这个点——这是"少去一个"，比"白跑一趟"可接受。
    close_min = min(w[1] for w in windows)
    if close_min <= open_min:
        return {"open_time": "", "closed": closed, "note": ""}

    note = ""
    if len(set(windows)) > 1:
        note = "营业时间分时段/分季节，这里取最保守的一段"
    return {"open_time": f"{open_min // 60:02d}:{open_min % 60:02d}"
                         f"-{close_min // 60:02d}:{close_min % 60:02d}",
            "closed": closed, "note": note}


FRONT_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)


def _is_curated(meta: Dict[str, str]) -> bool:
    """人工填过事实的卡（status=filled）：自动补齐永远不许动它

    踩过的坑：--force 重跑时把武侯祠手写的 08:00-18:00 覆盖成了高德解析值。
    """
    return (meta.get("status") or "") == "filled"


def update_card(path: Path, open_time: str = "", closed: str = "",
                ticket: str = "", force: bool = False,
                allow_curated: bool = False, price_note: str = "") -> bool:
    """只改 front matter 里的 open_time / closed / status，正文一个字不动

    返回 True 表示确实改了文件。已有非空值的字段**不覆盖**——
    人工填的优先级高于自动抓取的。
    """
    text = path.read_text(encoding="utf-8-sig")
    m = FRONT_RE.match(text)
    if not m:
        return False
    front = m.group(1)
    body = text[m.end():]

    lines = front.splitlines()
    changed = False
    meta: Dict[str, str] = {}
    for line in lines:
        key, _, value = line.partition(":")
        meta[key.strip()] = value.strip()

    # 人工卡（status=filled）默认**不覆盖已有值**，但允许补空字段——
    # 门票是人工填的，不代表闭馆日也有；整体拦掉会导致"永远补不上闭馆日"。
    # 只有"用户主动导入清单并显式 --force"才允许覆盖已有值。
    if _is_curated(meta) and not allow_curated:
        force = False

    if ticket and (force or not meta.get("ticket")):
        meta["ticket"] = ticket
        changed = True
    if price_note and (force or meta.get("price_note") != price_note):
        meta["price_note"] = price_note
        changed = True
    if open_time and (force or not meta.get("open_time")):
        meta["open_time"] = open_time
        changed = True
    if closed and (force or not meta.get("closed")):
        meta["closed"] = closed
        changed = True
    if changed:
        # 有开放时间但没票价的卡，标成 partial，方便覆盖度报告区分
        if meta.get("ticket"):
            meta["status"] = "filled"          # 有票价 = 已人工确认，后续自动补齐不再动
        elif meta.get("open_time"):
            meta["status"] = "partial"

    if not changed:
        return False

    ordered = ["scope", "city", "name", "type", "tags", "updated", "source",
               "rating", "ticket", "price_note", "open_time", "closed", "status"]
    out_lines = []
    for key in ordered:
        if key in meta:
            out_lines.append(f"{key}: {meta[key]}".rstrip())
    for key, value in meta.items():          # 保留未知字段
        if key not in ordered:
            out_lines.append(f"{key}: {value}".rstrip())
    path.write_text("---\n" + "\n".join(out_lines) + "\n---\n" + body,
                    encoding="utf-8")
    return True


def fill_from_records(records: Dict[str, Dict], directory: Path,
                      dry_run: bool = False, force: bool = False,
                      closed_only: bool = False) -> Dict:
    """records: {卡片名: {"opentime_week": "..."}} -> 批量更新卡片

    返回统计：updated / skipped / 解析失败的样本
    """
    from app.rag.cards import load_cards

    updated = skipped = failed = 0
    samples: List[str] = []
    for card in load_cards(directory):
        meta = card.get("meta") or {}
        if meta.get("scope") not in (None, "", "poi", "city"):
            continue
        name = (meta.get("name") or "").strip()
        rec = records.get(name)
        if not rec:
            skipped += 1
            continue
        parsed = parse_opentime(rec.get("opentime_week"))
        if not parsed["open_time"] and not parsed["closed"]:
            failed += 1
            if len(samples) < 5:
                samples.append(name)
            continue
        if dry_run:
            updated += 1
            continue
        open_time = "" if closed_only else parsed["open_time"]
        if update_card(Path(card["path"]), open_time, parsed["closed"], force=force):
            updated += 1
        else:
            skipped += 1
    return {"updated": updated, "skipped": skipped, "failed": failed,
            "samples": samples}


# ----------------------------------------------------------------------
# CLI：按卡片名逐个查高德营业时间，然后写回卡片
# ----------------------------------------------------------------------
def fetch_opentime(key: str, city: str, name: str, timeout: float = 10) -> Optional[str]:
    """按名字查一次高德，返回 opentime_week（找不到返回 None）"""
    import requests

    try:
        resp = requests.get(
            "https://restapi.amap.com/v5/place/text",
            params={"key": key, "keywords": name, "region": city,
                    "city_limit": "true", "page_size": 5, "page_num": 1,
                    "show_fields": "business"},
            timeout=timeout,
        )
        pois = resp.json().get("pois") or []
    except Exception as e:
        print(f"  查询失败 {name}：{type(e).__name__}")
        return None

    # 挑名字最贴近的那个（完全一致 > 包含）
    best = None
    for poi in pois:
        poi_name = (poi.get("name") or "").strip()
        if poi_name == name:
            best = poi
            break
        if best is None and (name in poi_name or poi_name in name):
            best = poi
    if not best:
        return None
    return ((best.get("business") or {}).get("opentime_week") or "").strip() or None


def main(argv=None) -> int:
    import argparse
    import time

    from app.config import settings
    from app.rag.cards import CARD_DIR, load_cards

    parser = argparse.ArgumentParser(description="用高德营业时间补齐卡片 open_time / closed")
    parser.add_argument("--city", required=True)
    parser.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 张（调试用）")
    parser.add_argument("--force", action="store_true",
                        help="覆盖已自动填写的 open_time/closed（脚本要重跑时用）")
    parser.add_argument("--closed-only", action="store_true",
                        help="只补闭馆日，不动 open_time（已填过时间、只缺闭馆日时用）")
    args = parser.parse_args(argv)

    if not settings.amap_api_key:
        print("没有配置 AMAP_API_KEY")
        return 2

    directory = CARD_DIR / args.city
    cards = [c for c in load_cards(directory)
             if (c.get("meta") or {}).get("scope") not in ("national",)
             and (c.get("meta") or {}).get("type") != "城市"]
    if args.limit:
        cards = cards[: args.limit]

    records: Dict[str, Dict] = {}
    for i, card in enumerate(cards, 1):
        name = ((card.get("meta") or {}).get("name") or "").strip()
        if not name:
            continue
        opentime = fetch_opentime(settings.amap_api_key, args.city, name)
        if opentime:
            records[name] = {"opentime_week": opentime}
        if i % 20 == 0:
            print(f"  已查 {i}/{len(cards)}，拿到营业时间 {len(records)} 条")
        time.sleep(0.25)

    result = fill_from_records(records, directory, dry_run=args.dry_run,
                               force=args.force, closed_only=args.closed_only)
    print(f"\n{'[dry-run] ' if args.dry_run else ''}"
          f"查到营业时间 {len(records)} 条；更新 {result['updated']} 张卡，"
          f"跳过 {result['skipped']} 张")
    if result["samples"]:
        print(f"  解析不出来的样本：{'、'.join(result['samples'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
