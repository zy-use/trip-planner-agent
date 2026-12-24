"""从高德批量拉 POI —— 知识库骨架卡的第一个数据来源（方案 A）

为什么单独一个模块，而不是塞进 generate：
  这一步**要联网、要配额、有噪声**，和"渲染卡片"是两件事。
  分开之后：拉取可以失败/重试/换城市，生成永远离线可重复。

实测发现的两个坑（都已经处理）：
  1. 关键词搜索**有噪声**：搜"景点"会返回"商务写字楼"，所以必须按 POI 分类过滤；
  2. 接口**单页 25 条**且没有可靠的总数，所以要一直翻页到返回不足一页为止。

用法：
    # 只看会生成什么，不写文件
    python -m app.rag.fetch_pois --city 成都 --dry-run

    # 正式导出，再交给生成器
    python -m app.rag.fetch_pois --city 成都 --out data/pois/成都.json
    python -m app.rag.generate --city 成都 --pois data/pois/成都.json
"""
import argparse
import json
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import requests

from app.config import settings

PLACE_URL = "https://restapi.amap.com/v5/place/text"

# 默认关键词：覆盖"游客真正会去"的几类；不够可以加 --keywords
DEFAULT_KEYWORDS = ["景点", "博物馆", "公园", "古镇", "寺庙"]

# 保留：这些分类才是景点（高德 type 是分号分级）
KEEP_WORDS = (
    "风景名胜", "博物馆", "美术馆", "展览馆", "纪念馆", "科技馆",
    "公园广场", "寺庙", "道观", "教堂", "古镇", "国家级景点", "世界遗产",
)
# 剔除：这些词一出现基本就不是"可游览的点"，而是配套设施
DROP_WORDS = (
    "楼宇", "写字楼", "公司", "住宅", "小区", "停车场", "地铁站", "公交",
    "售票", "游客中心", "酒店", "宾馆", "民宿", "便利店",
    "银行", "医院", "学校", "政府",
)

# 名称里常见的位置/设施后缀：同名主体要去重，否则"某某公园东区/西区/停车场"
# 会变成好几张卡，把检索稀释掉
VARIANT_SUFFIX = ("东区", "西区", "南区", "北区", "南门", "北门", "东门", "西门",
                  "停车场", "游客中心", "售票处", "地铁站", "公交站")

# 这些分类说明是"主景点"，排序时优先（避免前 10 条全是社区公园）
MAJOR_WORDS = ("国家级景点", "世界遗产", "博物馆", "5A", "4A")

# 只有"国家级/世界遗产"才豁免评分门槛。
# 博物馆不能豁免——成都的"博物馆"里有大量小型私人馆（比如 3.7 分的提琴微博物馆），
# 豁免会把这些长尾又放回知识库。
SIGNIFICANT_WORDS = ("国家级景点", "世界遗产", "5A", "4A")

# 名字里带这些的，基本是景区内部的分堂/商店/出入口，不是独立景点
DROP_NAME_PATTERNS = ("-", "·", "—", "(", "（", "文创", "纪念品",
                      "售票", "停车场", "游客中心", "出入口",
                      "工作室", "专卖", "旗舰", "体验中心", "培训", "影楼")

PAGE_SIZE = 25          # 接口上限（实测）
REQUEST_GAP = 0.25      # 限速，避免触发 QPS


def keep_poi(poi: Dict, allow_names: Iterable[str] = ()) -> bool:
    """按分类判断是不是"值得建卡的景点"

    宁可漏掉几个，也不要把写字楼、停车场写进知识库——
    脏卡片会污染检索（答非所问），比少几张卡严重得多。
    """
    poi_type = (poi.get("type") or "")
    name = (poi.get("name") or "").strip()
    if not name:
        return False
    # 站点/出入口一律不要（"金沙博物馆站"这种地铁站会被当成景点）
    if name.endswith("站"):
        return False
    # 必收名单里的核心景点不看分类（"春熙路"是商业街，不在景点分类里）
    if any(n in name or name in n for n in allow_names if n):
        return True
    if any(p in name for p in DROP_NAME_PATTERNS):
        return False
    # 高德 type 可能是 "A;B;C|D;E"（| 分隔多个分类）。按段判断：
    # 锦里的分类是 "风景名胜;...|餐饮服务;快餐厅"，整串匹配"餐饮"会把它误杀。
    segments = [seg for group in poi_type.split("|") for seg in group.split(";") if seg]
    if any(word in seg for seg in segments for word in DROP_WORDS):
        return False
    return any(word in seg for seg in segments for word in KEEP_WORDS)


def base_name(name: str) -> str:
    """去掉"东区/西区/停车场"这类后缀，用于同一主体去重"""
    text = (name or "").strip()
    changed = True
    while changed:
        changed = False
        for suffix in VARIANT_SUFFIX:
            if text.endswith(suffix) and len(text) > len(suffix) + 1:
                text = text[: -len(suffix)].strip("（）() 　")
                changed = True
    return text


def dedupe(pois: Iterable[Dict]) -> List[Dict]:
    """同一主体只留一条：优先"没有后缀"的那个（通常是主入口）"""
    best: Dict[str, Dict] = {}
    order: List[str] = []
    for poi in pois:
        name = (poi.get("name") or "").strip()
        if not name:
            continue
        key = base_name(name)
        if key not in best:
            best[key] = poi
            order.append(key)
        elif len(name) < len(best[key].get("name") or ""):
            best[key] = poi          # 名字更短 = 更像主入口
    return [best[key] for key in order]


def rank(pois: List[Dict]) -> List[Dict]:
    """热门排前面：先看是不是国家级/博物馆，再按评分从高到低"""
    def key(poi: Dict):
        poi_type = poi.get("type") or ""
        major = 0 if any(word in poi_type for word in MAJOR_WORDS) else 1
        rating = poi.get("rating") or 0
        return (major, -rating)

    return sorted(pois, key=key)


def collapse_subnames(pois: List[Dict]) -> List[Dict]:
    """把"XX 内部的子条目"折叠掉：短名包含于长名时只留短的

    高德会把景区内部拆成一堆 POI：成都武侯祠博物馆 / ...文物区 / ...-群贤堂 /
    成都博物馆C区 / 文殊院-念佛堂。它们建成卡片只会稀释检索，
    对"去哪儿玩"没有增量信息。规则：名字更短的那个代表主体。
    """
    kept: List[Dict] = []
    for poi in sorted(pois, key=lambda p: len(p.get("name") or "")):
        name = (poi.get("name") or "").strip()
        if not name:
            continue
        # 已保留的某个短名是本条的组成部分 -> 本条是子条目，跳过
        if any((k.get("name") or "") in name for k in kept):
            continue
        kept.append(poi)
    return kept


def normalize(poi: Dict, keyword: str) -> Dict:
    """统一成生成器认识的字段；location 拆成 lng/lat 方便以后算距离"""
    location = (poi.get("location") or "")
    lng = lat = None
    if "," in location:
        try:
            lng, lat = (float(x) for x in location.split(",")[:2])
        except ValueError:
            lng = lat = None
    return {
        "name": (poi.get("name") or "").strip(),
        "type": poi.get("type") or "",
        "address": poi.get("address") or "",
        "lng": lng,
        "lat": lat,
        "keyword": keyword,
        "rating": _to_rating((poi.get("business") or {}).get("rating")),
        "keytag": (poi.get("business") or {}).get("keytag") or "",
    }


def _to_rating(value) -> Optional[float]:
    """高德的 rating 是字符串（"4.8"），统一成 float；没有就是 None"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number <= 5 else None


def fetch_keyword(key: str, city: str, keyword: str, max_pages: int = 5,
                  allow_names: Iterable[str] = ()) -> List[Dict]:
    """翻页拉取一个关键词，返回归一化后的 POI（已完成过滤）"""
    kept: List[Dict] = []
    for page in range(1, max_pages + 1):
        params = {
            "key": key, "keywords": keyword, "region": city,
            "city_limit": "true", "page_size": PAGE_SIZE, "page_num": page,
            "show_fields": "business",
        }
        try:
            resp = requests.get(PLACE_URL, params=params, timeout=10)
            data = resp.json()
        except Exception as e:
            print(f"  [{keyword}] 第 {page} 页请求失败：{type(e).__name__}: {e}")
            break
        if str(data.get("status")) != "1":
            print(f"  [{keyword}] 接口返回异常：{data.get('info')}")
            break
        pois = data.get("pois") or []
        kept.extend(normalize(p, keyword) for p in pois
                    if keep_poi(p, allow_names))
        if len(pois) < PAGE_SIZE:      # 不足一页 = 到底了
            break
        time.sleep(REQUEST_GAP)
    return kept


def fetch_city(key: str, city: str, keywords: List[str],
               max_pages: int = 5, limit: int = 150,
               per_keyword: int = 50,
               min_rating: float = 4.0,
               curated: List[str] = None) -> Tuple[List[Dict], Dict]:
    """按关键词逐个拉取，去重后限量。返回 (pois, 统计)

    per_keyword：单个关键词最多贡献多少条。
      不设上限的话，"博物馆"一个词就能吃掉大半配额（实测成都 120 条里 80 条是博物馆，
     还混进"微博物馆/工作室"），最后知识库变成"博物馆大全"，失去代表性。

    min_rating：评分门槛。知识库只写**热门**，长尾小众点没必要占位——
      评级也没有、关键词也不沾边的点，就是"没人去"，写进去只会稀释检索。
      例外：国家级/世界遗产/博物馆这类（MAJOR_WORDS）不看评分也保留。

    curated：必收名单（城市的核心景点）。它们即使评分缺失/偏低也要进来，
      因为"热门"最终是产品判断，不能全交给接口。
    """
    all_kept: List[Dict] = []
    stats: Dict[str, int] = {}
    for keyword in keywords:
        got = fetch_keyword(key, city, keyword, max_pages)[:per_keyword]
        stats[keyword] = len(got)
        all_kept.extend(got)
        time.sleep(REQUEST_GAP)

    # 必收名单兜底：核心景点可能因为关键词没覆盖到而漏掉，这里按名字补搜一遍
    if curated:
        have = {(p.get("name") or "") for p in all_kept}
        for name in curated:
            if any(name in h or h in name for h in have):
                continue
            # 必收景点按名字搜，且不看分类（商业街/广场也在名单里）
            got = fetch_keyword(key, city, name, max_pages=1,
                                allow_names=[name])
            if got:
                all_kept.append(got[0])
                stats[f"_curated:{name}"] = 1
            else:
                stats[f"_curated_miss:{name}"] = 1
    unique = collapse_subnames(dedupe(all_kept))

    # 评分门槛：没有评分且不是国家级/博物馆的，视为长尾，剔除
    curated_names = [c.strip() for c in (curated or []) if c.strip()]

    def popular(poi: Dict) -> bool:
        name = poi.get("name") or ""
        if any(c in name or name in c for c in curated_names):
            return True
        poi_type = poi.get("type") or ""
        if any(word in poi_type for word in SIGNIFICANT_WORDS):
            return True
        rating = poi.get("rating")
        return rating is not None and rating >= min_rating

    before = len(unique)
    unique = [p for p in unique if popular(p)]
    stats["_before_popular"] = before
    stats["_after_popular"] = len(unique)

    stats["_before_dedupe"] = len(all_kept)
    stats["_after_dedupe"] = before
    return rank(unique)[:limit], stats


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="从高德拉取 POI 列表（供骨架卡生成器使用）")
    parser.add_argument("--city", required=True, help="城市名，如 成都")
    parser.add_argument("--keywords", default=",".join(DEFAULT_KEYWORDS),
                        help=f"逗号分隔，默认 {','.join(DEFAULT_KEYWORDS)}")
    parser.add_argument("--max-pages", type=int, default=5, help="每个关键词最多翻几页")
    parser.add_argument("--limit", type=int, default=200, help="去重后最多保留多少条")
    parser.add_argument("--per-keyword", type=int, default=50,
                        help="单个关键词最多贡献多少条（防止某一类型垄断）")
    parser.add_argument("--min-rating", type=float, default=4.0,
                        help="热门门槛：评分低于此值且非国家级/博物馆的剔除")
    parser.add_argument("--curated", default="",
                        help="必收名单（逗号分隔），城市核心景点，不看评分也保留")
    parser.add_argument("--out", help="输出 JSON 路径，如 data/pois/成都.json")
    parser.add_argument("--dry-run", action="store_true", help="只打印统计，不写文件")
    args = parser.parse_args(argv)

    key = settings.amap_api_key
    if not key:
        print("没有配置 AMAP_API_KEY，无法调用高德接口")
        return 2

    keywords = [k.strip() for k in args.keywords.split(",") if k.strip()]
    curated = [c.strip() for c in args.curated.split(",") if c.strip()]
    pois, stats = fetch_city(key, args.city, keywords, args.max_pages, args.limit,
                             args.per_keyword, args.min_rating, curated)

    print(f"\n{args.city}：保留 {len(pois)} 条 POI")
    for keyword in keywords:
        print(f"  关键词「{keyword}」保留 {stats.get(keyword, 0)} 条")
    print(f"  去重前 {stats['_before_dedupe']} 条，去重后 {stats['_after_dedupe']} 条"
          f"，评分/类型筛选后 {stats['_after_popular']} 条（上限 {args.limit}）")
    misses = [k.split(":", 1)[1] for k in stats if k.startswith("_curated_miss:")]
    if misses:
        print(f"  必收名单没搜到：{'、'.join(misses)}")

    if pois:
        print("\n前 10 条长这样：")
        for poi in pois[:10]:
            print(f"  - {poi['name']}｜{poi['type']}｜{poi['address'] or '地址未收录'}")

    if args.dry_run:
        print("\n（--dry-run：没有写文件）")
        return 0

    out = Path(args.out or f"data/pois/{args.city}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"city": args.city, "pois": pois},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写入 {out}（{len(pois)} 条）")
    print(f"下一步：python -m app.rag.generate --city {args.city} --pois {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
