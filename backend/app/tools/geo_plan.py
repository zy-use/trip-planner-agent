"""把景点按地理位置分片，一天只在一个片区里活动

为什么需要这一步：
  高德按"城市"搜出来的 POI，地理跨度可能是几十公里。比如成都：
  市区（武侯祠/锦里/宽窄巷子）、都江堰青城山、崇州元通古镇，两两相距 40–60 公里。
  模型会把它们一起塞进三天行程，于是：
    酒店取"全城重心"→ 落在两个片区之间，去哪都远；
    餐饮按"当天重心"搜不到就退回全城 → 出现 27 公里的餐厅；
    通勤 215 分钟——这不是高德算错，是这个组合本身就不成立。

分片规则（都是可解释的硬规则，不是模型判断）：
  1. 以"与簇心距离 ≤ radius_km"贪心归并成簇，簇心随成员移动；
  2. 一天的行程只装一个簇；
  3. 簇比天数多 → 只保留 size 最大的几个（含必去景点的簇优先保留），
     被丢掉的景点在 warnings 里点名，绝不静默消失；
  4. 簇比天数少 → 把最大的簇摊到多余的天上（同一片区玩两天，合理）。

这一层是纯函数：不联网、不看模型输出，只吃坐标。
"""
import math
from typing import Dict, List, Tuple

# 同一片区内的景点，彼此相距不超过这个值
CLUSTER_KM = 12.0


def _dist_km(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    """a、b 都是 (经度, 纬度)，顺序是 (lng, lat)"""
    r = 6371.0
    lng1, lat1 = a
    lng2, lat2 = b
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def cluster_points(points: List[Tuple[float, float]],
                   radius_km: float = CLUSTER_KM) -> List[Dict]:
    """贪心聚类：点离哪个簇心最近且不超过 radius，就并进去，否则自己开一簇

    返回 [{"members": [索引...], "lng": 簇心经度, "lat": 簇心纬度}, ...]
    """
    clusters: List[Dict] = []
    for i, (lng, lat) in enumerate(points):
        best = None
        for c in clusters:
            d = _dist_km((lng, lat), (c["lng"], c["lat"]))
            if d <= radius_km and (best is None or d < best[0]):
                best = (d, c)
        if best is None:
            clusters.append({"members": [i], "lng": lng, "lat": lat})
            continue
        c = best[1]
        n = len(c["members"])
        c["members"].append(i)
        # 簇心随成员移动：不加权会让早期成员把中心钉死
        c["lng"] = (c["lng"] * n + lng) / (n + 1)
        c["lat"] = (c["lat"] * n + lat) / (n + 1)
    return clusters


def _attr_name(a: Dict) -> str:
    return (a.get("name") or "").strip()


def _is_required(a: Dict, must: set) -> bool:
    """用户指定 / 系统标记的必去景点，不允许因为"太远"被丢掉"""
    return bool(a.get("user_specified")) or _attr_name(a) in must


def regroup_days(days: List[Dict], radius_km: float = CLUSTER_KM,
                 must_names: List[str] = None) -> List[str]:
    """把每天的景点打散、按片区重新分配到天；原地修改 days，返回提示信息

    约定：
      - 每天附一个内部字段 day["_cluster"]（片区号），供选酒店时按片区分段；
        调用方最后要把它 pop 掉，别让它进 JSON。
      - 返回的 warnings 里只写"用户需要知道的事"，比如哪些景点被跳过了。
    """
    must = {str(n).strip() for n in (must_names or [])}
    items = []          # [(原天序号, 景点 dict, (经度, 纬度))]
    no_coord = []       # 没坐标的景点：不能算距离，但也不能悄悄丢掉
    for di, day in enumerate(days):
        for a in day.get("attractions") or []:
            loc = a.get("location") or {}
            lng, lat = loc.get("longitude"), loc.get("latitude")
            if not lng or not lat:
                no_coord.append(a)
                continue
            items.append((di, a, (float(lng), float(lat))))

    if not items or not days:
        return []

    groups = [[items[i] for i in c["members"]]
              for c in cluster_points([it[2] for it in items], radius_km)]

    def has_required(g):
        return any(_is_required(a, must) for _, a, _ in g)

    # 含必去景点的簇优先，其次按景点数量
    groups.sort(key=lambda g: (has_required(g), len(g)), reverse=True)

    day_count = len(days)
    keep = groups[:day_count]
    overflow = groups[day_count:]

    # 被挤出去的簇里如果含必去景点，要顶替一个"没有必去景点"的保留簇
    dropped = []
    for g in overflow:
        if not has_required(g):
            dropped.append(g)
            continue
        victims = [k for k in keep if not has_required(k)]
        if not victims:
            dropped.append(g)
            continue
        victim = min(victims, key=len)
        keep.remove(victim)
        dropped.append(victim)
        keep.append(g)

    # 一个簇装一天；簇不够就把最大的簇**均分**到多余的天
    #
    # 原来每次只搬 1 个景点，10 个点分 2 天会变成 9/1——第一天挤爆被排程跳掉一半，
    # 第二天只剩一个点。现在按"对半分"，10 个点就是 5/5。
    buckets: List[List[Tuple[int, List[Dict]]]] = [
        [i, [a for _, a, _ in g]] for i, g in enumerate(keep)
    ]
    while len(buckets) < day_count:
        donor = max(range(len(buckets)), key=lambda k: len(buckets[k][1]))
        cid, attrs = buckets[donor]
        if len(attrs) <= 1:
            break
        share = max(1, len(attrs) // 2)      # 一半留给原来的天，一半给新的一天
        buckets[donor][1] = attrs[:share]
        buckets.append([cid, attrs[share:]])

    # 均衡：把大桶的景点挪给小桶，让每天数量相差不超过 1。
    # 注意**只在同一片区内搬**——跨片区搬会把市中心的点挪进青城山那天，
    # 然后排程算出一段 60 公里的通勤（实测踩到过）。
    by_cluster: Dict[int, List[List]] = {}
    for bucket in buckets:
        by_cluster.setdefault(bucket[0], []).append(bucket)
    for group in by_cluster.values():
        if len(group) < 2:
            continue
        for _ in range(day_count * 4):
            big = max(group, key=lambda b: len(b[1]))
            small = min(group, key=lambda b: len(b[1]))
            if len(big[1]) - len(small[1]) <= 1:
                break
            small[1].append(big[1].pop())

    for i, day in enumerate(days):
        cid, attrs = buckets[i] if i < len(buckets) else (i, [])
        day["attractions"] = attrs
        day["_cluster"] = cid

    # 没坐标的景点挂到第一天，让排程器照旧报"缺坐标，未排入路线"
    if no_coord and days:
        days[0]["attractions"] = list(days[0]["attractions"]) + no_coord

    warnings = []
    lost = [_attr_name(a) for g in dropped for _, a, _ in g if _attr_name(a)]
    if lost:
        warnings.append(
            f"这些景点离主片区超过 {radius_km:.0f} 公里，本行程没有安排："
            f"{'、'.join(lost)}（如果一定要去，建议单独安排一天或换住处）")
    empty = [i + 1 for i, d in enumerate(days) if not d["attractions"]]
    if empty:
        warnings.append(f"第 {'、'.join(map(str, empty))} 天没有可安排的景点，可减少天数或放宽偏好")

    # 片区数 ≥ 2：能排，但意味着要在城市间转移、并且要换住处，得让用户知道
    used_clusters = {d["_cluster"] for d in days if d["attractions"]}
    if len(used_clusters) >= 2:
        warnings.append(
            f"行程跨了 {len(used_clusters)} 个相距较远的片区，需要按片区分段住宿，"
            f"片区间转移会占掉半天到一天；如果想要更轻松，建议只保留 1–2 个片区")
    return warnings


def day_cluster(days: List[Dict]) -> List[int]:
    """取每天所属片区，没标的当成 -1（老数据用）"""
    return [int(d.get("_cluster", -1)) for d in days]
