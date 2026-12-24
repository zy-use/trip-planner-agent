"""日程排程器 —— 把"景点 + 餐饮"排成一条能对上时间的时间轴

为什么不让模型排：
  模型擅长选点和写文案，不擅长算术。让它输出"上午武侯祠、下午草堂"，
  得到的是一段自洽的散文，不是能对上营业时间的日程——它不知道
  两点之间要坐 40 分钟地铁，也不知道 17:50 到门口时人家 18:00 关门。

  所以这里用纯函数排：顺序、通勤、开门时间、吃饭时间都算得出来，
  而且同样的输入必定得到同样的输出（可回归、可测试）。

输入：一天的 attractions / meals / hotels —— 座标和营业时间都已由高德回填
输出：{"items": [...], "note": "..."}，items 按时间升序

排程规则（都是硬规则，不是建议）：
  1. 从酒店出发，按最近邻顺序串景点，避免来回折返；
  2. 通勤时间 = 直线距离 × 绕行系数 ÷ 该交通方式时速 + 固定附加（候车/停车）；
  3. 到达早于开门时间就等开门，并在条目上写明要等多久；
  4. 装不下（闭馆前留不足游览时间）或 17:00 后不开新景点 → 跳过并说明原因；
  5. 12:00 前后插入午餐、17:30 后插入晚餐，都用当天已分配的餐厅；
  6. 营业时间说明里写着"周X闭馆"且当天正好那天 → 不安排。
"""
import re
from datetime import date as _date
from typing import Dict, List, Optional, Tuple

# ----------------------------------------------------------------------
# 时间与速度常量
# ----------------------------------------------------------------------
DAY_START = 9 * 60            # 09:00 开始一天的行程
DAY_END = 20 * 60             # 20:00 之后不再排新条目
LATEST_ATTRACTION_START = 17 * 60   # 17:00 之后不再开新景点
LUNCH_EARLIEST = 11 * 60 + 30
LUNCH_MINUTES = 60
DINNER_EARLIEST = 17 * 60 + 30
DINNER_MINUTES = 90

# 交通方式 -> (时速 km/h, 固定附加分钟)
TRANSPORT_PROFILE = {
    "步行": (4.5, 0),
    "公共交通": (15.0, 10),
    "自驾": (25.0, 8),
    "打车": (25.0, 8),
}
DEFAULT_PROFILE = TRANSPORT_PROFILE["公共交通"]
DETOUR = 1.35                 # 直线距离换算实际路程的绕行系数
DEFAULT_VISIT_MINUTES = 90    # 模型没给游览时长时的兜底
MIN_TRAVEL_MINUTES = 5        # 再近也要留几分钟走过去

WINDOW_RE = re.compile(r"(\d{1,2}):(\d{2})\s*[-–~至]\s*(\d{1,2}):(\d{2})")
WEEKDAY_CN = "一二三四五六日"
CLOSED_RE = re.compile(
    r"周([一二三四五六日天])"
    r"(?:\s*(?:至|到|-)\s*周?([一二三四五六日天]))?"      # 区间是可选的
    r"\s*(?:闭馆|休息|休馆|不开放|停止开放)")


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def _loc(obj: Optional[Dict]) -> Optional[Tuple[float, float]]:
    """取出 (经度, 纬度)；0,0 视为没有坐标"""
    loc = (obj or {}).get("location") or {}
    try:
        lng = float(loc.get("longitude"))
        lat = float(loc.get("latitude"))
    except (TypeError, ValueError):
        return None
    if not lng or not lat:
        return None
    return lng, lat


def _km(a: Optional[Tuple[float, float]], b: Optional[Tuple[float, float]]) -> Optional[float]:
    """两点直线距离（公里）"""
    import math
    if not a or not b:
        return None
    lng1, lat1 = a
    lng2, lat2 = b
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def _travel_minutes(profile: Tuple[float, float], km: Optional[float]) -> int:
    """通勤分钟数：距离 / 时速 × 绕行 + 固定附加"""
    if km is None:
        return MIN_TRAVEL_MINUTES
    speed, extra = profile
    return int(round(km * DETOUR / speed * 60)) + extra


def hhmm(minutes: int) -> str:
    minutes = max(0, min(int(minutes), 24 * 60 - 1))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def parse_window(text: Optional[str]) -> Optional[Tuple[int, int]]:
    """把营业时间文本解析成 (开门分钟, 关门分钟)

    支持 "09:00-18:00"、"09:00~22:00"、"09:00至18:00"、"全天开放"；
    认不出来就返回 None（表示"不知道营业时间"，照排但会标注）。
    """
    if not text:
        return None
    text = str(text)
    if "全天" in text:
        return 0, 24 * 60
    m = WINDOW_RE.search(text)
    if not m:
        return None
    h1, m1, h2, m2 = (int(x) for x in m.groups())
    start, end = h1 * 60 + m1, h2 * 60 + m2
    if end <= start:          # "09:00-02:00" 这类跨零点
        end = 24 * 60
    return start, end


def _weekday_index(ch: str) -> int:
    return WEEKDAY_CN.index("日" if ch in ("天", "日") else ch)


def closed_on(note: Optional[str], day_date: str) -> bool:
    """营业时间说明里写着"周X闭馆"，且当天正好是那天 → True

    只认明确的闭馆措辞，宁可漏判也不误杀：
    误判的代价是少排一个能去的景点，比"排了一个闭馆景点"更糟。
    """
    if not note or not day_date:
        return False
    m = CLOSED_RE.search(str(note))
    if not m:
        return False
    try:
        d = _date.fromisoformat(str(day_date)[:10])
    except ValueError:
        return False
    today = d.weekday()
    first = _weekday_index(m.group(1))
    second = _weekday_index(m.group(2)) if m.group(2) else first
    if first <= second:
        return first <= today <= second
    return today >= first or today <= second      # 跨周，如"周五至周一"


def _item(kind: str, start: int, end: int, title: str, *,
          name: str = "", address: str = "", loc=None, note: str = "",
          km: Optional[float] = None) -> Dict:
    return {
        "type": kind,
        "start": hhmm(start),
        "end": hhmm(end),
        "title": title,
        "name": name,
        "address": address,
        "note": note,
        "duration_min": max(0, int(end) - int(start)),
        "distance_km": round(km, 2) if km else None,
        "location": ({"longitude": loc[0], "latitude": loc[1]} if loc else None),
    }


def _as_loc(loc) -> Optional[Dict]:
    """(经度, 纬度) -> {"longitude": .., "latitude": ..}；没有坐标返回 None"""
    if not loc:
        return None
    return {"longitude": loc[0], "latitude": loc[1]}


def _nearest_order(points: List[Dict], start_loc: Optional[Tuple[float, float]]) -> List[Dict]:
    """从起点出发的最近邻排序：先去最顺路的，减少折返"""
    remaining = list(points)
    ordered: List[Dict] = []
    cur = start_loc
    if not cur and remaining:
        cur = _loc(remaining[0])
        ordered.append(remaining.pop(0))
    while remaining:
        best_i, best_d = 0, None
        for i, p in enumerate(remaining):
            d = _km(cur, _loc(p))
            if d is None:
                continue
            if best_d is None or d < best_d:
                best_i, best_d = i, d
        ordered.append(remaining.pop(best_i))
        cur = _loc(ordered[-1])
    return ordered


# ----------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------
class _Runner:
    """把"当前时间 / 上一个位置 / 累计里程"收在一起，免得函数间传一堆参数"""

    def __init__(self, profile: Tuple[float, float], leg_fn=None,
                 transportation: str = "公共交通", start_at: int = None,
                 end_by: int = None):
        self.profile = profile
        self.leg_fn = leg_fn              # 真实路径规划函数；None 则退回直线估算
        self.transportation = transportation
        self.now = DAY_START if start_at is None else start_at
        self.end_by = DAY_END if end_by is None else end_by
        self.prev: Optional[Tuple[float, float]] = None
        self.prev_name = ""
        self.items: List[Dict] = []
        self.legs: List[Dict] = []      # 每一段路：从哪到哪、多远、多久
        self.km_total = 0.0
        self.travel_total = 0
        self.visit_total = 0
        self.max_leg_km = 0.0

    def leg_to(self, loc) -> Optional[Dict]:
        """从当前位置到 loc 的一段路：优先真实路径规划，失败退回直线估算

        返回 {"distance_km", "minutes", "path", "mode", "source"}；
        source="amap" 表示高德真实路径，source="straight" 表示直线估算。
        """
        if self.prev is None or loc is None:
            return None
        if self.leg_fn:
            info = self.leg_fn(self.prev, loc)
            if info:
                return {
                    "distance_km": info["distance_km"],
                    "minutes": info["minutes"],
                    "path": info.get("path") or [],
                    "mode": info.get("mode") or self.transportation,
                    "source": "amap",
                }
        km = _km(self.prev, loc)
        if km is None:
            return None
        return {
            "distance_km": round(km, 2),
            "minutes": _travel_minutes(self.profile, km),
            "path": [],
            "mode": self.transportation,
            "source": "straight",
        }

    def arrive(self, leg: Optional[Dict]) -> int:
        """按这段路的时间算到达时刻（不推进 self.now，先判断能不能塞下）"""
        if leg is None:
            return self.now
        return self.now + max(1, int(leg["minutes"]))

    def move(self, start: int, end: int, loc, *, to_title: str, name: str = "",
             leg: Optional[Dict] = None) -> None:
        """走一段路：记时间轴条目，同时记一条"路段"（给地图画线和路程表用）"""
        from_loc, from_name = self.prev, self.prev_name
        km = leg["distance_km"] if leg else None
        if end > start:
            self.items.append(_item("travel", start, end, to_title, name=name, loc=None, km=km))
            self.travel_total += end - start
            if km:
                self.km_total += km
                self.max_leg_km = max(self.max_leg_km, km)
        if loc:
            if leg is not None:
                self.legs.append({
                    "from_name": from_name or "出发地",
                    "from_location": _as_loc(from_loc),
                    "to_name": name or to_title,
                    "to_location": _as_loc(loc),
                    "distance_km": leg["distance_km"],
                    "minutes": max(0, end - start),
                    "path": leg.get("path") or [],
                    "mode": leg.get("mode") or self.transportation,
                    "source": leg.get("source") or "straight",
                })
            self.prev = loc
            self.prev_name = name or to_title
        self.now = max(self.now, end)

    def fill_gap(self, start: int, *, title: str = "自由活动", note: str = "") -> None:
        """到达太早、离下一件事还有空档时，把空档写成一条"自由活动"

        不写会怎样：第 2 天 14:54 就到了晚餐店门口，晚餐 17:30 才开始，
        时间轴上凭空少了两个半小时——看着像排程漏了，实际是在等位。
        """
        if start - self.now > 15:
            self.items.append(_item("break", self.now, start, title, note=note))
            self.now = start


def _meal_entry(kind: str, meal: Dict, km: Optional[float]) -> Dict:
    """把选中的餐厅转成 DayPlan.meals 的形状（预算和前端餐饮块都用它）"""
    label = "午餐" if kind == "lunch" else "晚餐"
    cost = meal.get("estimated_cost")
    return {
        "type": kind,
        "name": meal.get("name") or "",
        "address": meal.get("address") or "",
        "location": meal.get("location"),
        "description": f"{label} · 高德人均 {cost} 元" if cost is not None else label,
        "rating": meal.get("rating"),
        "distance": f"距上一站约 {km:.1f} 公里" if km is not None else "",
        "estimated_cost": cost,
        "price": meal.get("price"),
    }


def build_day_schedule(day: Dict, transportation: str = "公共交通",
                       meal_pool: Optional[List[Dict]] = None,
                       used_names: Optional[set] = None,
                       leg_fn=None, rainy: bool = False,
                       start_at: int = None, end_by: int = None) -> Dict:
    """排一天的日程，返回 {"items": [...], "note": "...", "meals": [...]}

    meal_pool：当天的餐厅候选（带坐标、人均）。给了就从里面挑，
               挑法是"该吃饭时离当前位置最近、且当天/跨天都没用过"的那家。
               不给则退回 day["meals"] 里已写好的午餐/晚餐（兼容旧数据与自检脚本）。
    used_names：前面几天已经用过的餐厅名，避免"三天吃同一家"。
    leg_fn：真实路径规划函数 (loc_a, loc_b) -> {distance_km, minutes, path, mode}；
            不传则用直线距离 × 绕行系数估算（自检脚本就是这么跑的，不联网）。
    rainy：当天是否雨雪。为真时把室内景点提到前面——这也是天气唯一能
           机械影响排程的地方（要不要删景点由用户决定，见 weather_plan）。
    start_at / end_by：当天可用的时间窗（分钟）。到达日下午到、返程日要提前去机场，
        都会让这一天比正常的一天短；不传则用默认的 09:00-20:00。
    """
    profile = TRANSPORT_PROFILE.get(transportation, DEFAULT_PROFILE)
    attractions = list(day.get("attractions") or [])
    meals = list(day.get("meals") or [])
    hotels = list(day.get("hotels") or [])
    if not hotels and day.get("hotel"):
        hotels = [day["hotel"]]
    day_date = str(day.get("date") or "")

    pool = list(meal_pool or [])
    used = set(used_names or ())
    chosen: List[Dict] = []          # 本次选中的餐食，最后由调用方写回 day["meals"]
    chosen_names = set()
    hotel_loc = _loc(hotels[0]) if hotels else None
    hotel_name = (hotels[0].get("name") if hotels else "") or ""

    # ① 先筛掉排不进去的：没坐标、当天闭馆
    skipped: List[str] = []
    usable: List[Dict] = []
    for a in attractions:
        name = a.get("name") or "未命名景点"
        if not _loc(a):
            skipped.append(f"{name}（缺坐标，未排入路线）")
            continue
        if closed_on(a.get("open_time_note"), day_date):
            skipped.append(f"{name}（{a.get('open_time_note')}）")
            continue
        usable.append(a)

    ordered = _nearest_order(usable, hotel_loc)

    # 雨雪天：室内的先走，室外的往后放（各自维持最近邻顺序）
    if rainy:
        indoor = [a for a in ordered if a.get("indoor")]
        outdoor = [a for a in ordered if not a.get("indoor")]
        if indoor and outdoor:
            ordered = indoor + outdoor

    run = _Runner(profile, leg_fn, transportation,
                  DAY_START if start_at is None else start_at,
                  DAY_END if end_by is None else end_by)
    run.prev = hotel_loc
    run.prev_name = hotel_name or "酒店"
    placed = 0
    lunch_done = False
    dinner_done = False
    end_by = run.end_by
    # 当天太短时，"最晚开新景点"的时间也要跟着提前
    latest_start = min(LATEST_ATTRACTION_START, end_by - 90)

    def pick(kind: str):
        """挑一家餐厅：优先候选池里离当前位置最近的，当天/跨天都没用过的

        返回 (meal, km)；整池都不可用时退回 day["meals"] 里同类型的旧值。
        """
        best, best_km = None, None
        for c in pool:
            name = c.get("name") or ""
            if not name or name in used or name in chosen_names:
                continue
            km = _km(run.prev, _loc(c))
            if km is None:
                continue
            if best is None or km < best_km:
                best, best_km = c, km
        if best is not None:
            chosen_names.add(best.get("name") or "")
            return best, best_km
        return next((m for m in meals if m.get("type") == kind), None), None

    def place_meal(kind: str, earliest: int, minutes: int) -> bool:
        """排一顿饭；返回 False 表示"这顿没换成"，调用方不必重试"""
        meal, km = pick(kind)
        if not meal:
            return True                     # 没有候选：当成已处理，别死循环
        loc = _loc(meal)
        leg = run.leg_to(loc)
        arrive = run.arrive(leg)
        start = max(arrive, earliest)
        end = start + minutes
        if end > end_by:            # 返程日要赶车时，晚饭可能就吃不上了
            return True                     # 太晚就不吃了
        label = "午餐" if kind == "lunch" else "晚餐"
        if run.prev and loc and arrive > run.now:
            run.move(run.now, arrive, loc, to_title=f"前往{label}",
                     name=meal.get("name") or "", leg=leg)
        run.fill_gap(start, title="自由活动", note=f"附近休整，{hhmm(start)} 用餐")
        cost = meal.get("estimated_cost")
        note = f"高德人均 {cost} 元" if cost is not None else ""
        run.items.append(_item(kind, start, end, label,
                               name=meal.get("name") or "",
                               address=meal.get("address") or "",
                               loc=loc, note=note))
        run.now = end
        chosen.append(_meal_entry(kind, meal, km))
        return True

    # ② 串景点，路过中午就先吃饭
    for a in ordered:
        name = a.get("name") or "未命名景点"
        loc = _loc(a)
        dur = int(a.get("visit_duration") or DEFAULT_VISIT_MINUTES)

        win = parse_window(a.get("open_time"))
        open_min, close_min = win if win else (0, end_by)
        leg = run.leg_to(loc)
        arrive = run.arrive(leg)
        start = max(arrive, open_min)

        # 午饭时机：已经过了 11:30 就补吃；或者这个景点会一路吃到 12:30 之后，也先吃。
        # 不这么判，一个 120 分钟的景点 11:00 进场，午饭就会被挤到 13:30。
        # 到达日下午才开始的行程不排午饭（14:00 之后就别吃了）
        if not lunch_done and run.now < 14 * 60 and (
            run.now >= LUNCH_EARLIEST
            or (start < LUNCH_EARLIEST and start + dur > LUNCH_EARLIEST + 60)
        ):
            if place_meal("lunch", LUNCH_EARLIEST, LUNCH_MINUTES):
                lunch_done = True
                leg = run.leg_to(loc)
                arrive = run.arrive(leg)
                start = max(arrive, open_min)

        end = start + dur

        if start > latest_start:
            skipped.append(f"{name}（当天时间不够，未安排）")
            continue
        if end > close_min:
            skipped.append(f"{name}（{hhmm(close_min)} 闭馆，容不下 {dur} 分钟游览）")
            continue

        if run.prev and arrive > run.now:
            run.move(run.now, arrive, loc, to_title=f"前往{name}", name=name, leg=leg)
        if start > arrive + 5:
            run.fill_gap(start, title="自由活动",
                         note=f"{hhmm(open_min)} 开门，到达后等待约 {start - arrive} 分钟")
        run.items.append(_item("attraction", start, end, name,
                               name=name, address=a.get("address") or "",
                               loc=loc))
        run.now = end
        run.visit_total += dur
        placed += 1

    # ③ 收尾：午餐没吃补上、晚餐、回酒店
    if not lunch_done and run.now < 14 * 60:
        lunch_done = place_meal("lunch", LUNCH_EARLIEST, LUNCH_MINUTES)
    if not dinner_done and end_by >= DINNER_EARLIEST + DINNER_MINUTES:
        dinner_done = place_meal("dinner", DINNER_EARLIEST, DINNER_MINUTES)
    if hotel_loc and run.items and run.now < end_by + 30:
        leg = run.leg_to(hotel_loc)
        arrive = run.arrive(leg)
        if arrive > run.now and arrive <= end_by + 60:
            run.move(run.now, arrive, hotel_loc,
                     to_title=f"返回{hotel_name or '酒店'}", name=hotel_name or "酒店", leg=leg)

    # ④ 说明文字：给"为什么这样排"一个可核对的依据
    parts = []
    if run.km_total:
        parts.append(f"全程约 {run.km_total:.1f} 公里")
    if run.travel_total:
        parts.append(f"在途 {run.travel_total} 分钟")
    parts.append(f"游览 {run.visit_total} 分钟 · {placed} 个景点")
    if start_at is not None and start_at != DAY_START:
        parts.append(f"当天从 {hhmm(start_at)} 起算")
    if end_by != DAY_END:
        parts.append(f"需在 {hhmm(end_by)} 前结束")
    if skipped:
        parts.append("未安排：" + "；".join(skipped))
    note = " · ".join(parts) if run.items else "当天没有可排程的景点或餐厅"

    return {
        "items": run.items,
        "note": note,
        "meals": chosen,
        "route": run.legs,
        "metrics": {
            "distance_km": round(run.km_total, 2),
            "travel_minutes": run.travel_total,
            "visit_minutes": run.visit_total,
            "max_leg_km": round(run.max_leg_km, 2),
            "attractions": placed,
        },
    }
