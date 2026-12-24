"""四个 Agent 的编排（真 MCP 版）

分工原则：
  模型只负责"选哪些景点、怎么排顺序、写文案"；
  一切事实性字段（坐标、地址、评分、开放时间、门票、人均、酒店位置）由工具查询回填。
  查不到就留 None，绝不编造。
"""
import json
import math
import re
import time
from typing import Dict, Optional

from app.agents.prompts import (
    ATTRACTION_AGENT_PROMPT,
    HOTEL_AGENT_PROMPT,
    PLANNER_AGENT_PROMPT,
    WEATHER_AGENT_PROMPT,
)
from app.agents.tool_agent import ToolCallingAgent
from app.config import settings
from app.models.schemas import PriceQuote, ReviseResponse, TripPlan, TripPlanRequest
from app.tools.mcp_tool import MCPTool
from app.tools.amap_route import AmapRouter
from app.tools.geo_plan import CLUSTER_KM, regroup_days
from app.tools.weather_plan import day_factor, day_warnings, is_indoor, weather_by_date
from app.tools.facts import conflicts_of, merge_open_time, merge_ticket
from app.tools.reviser import (
    apply_day_actions,
    build_interpret_prompt,
    describe_day,
    fallback_description,
    parse_actions,
)
from app.tools.price_provider import (
    MEAL_TIERS,
    build_budget,
    hotel_quote,
    meal_quote,
    parse_cost,
    ticket_quote,
)
from app.tools.scheduler import DAY_END, DAY_START, build_day_schedule, hhmm


def _split_location(text: Optional[str]):
    """把高德返回的 "104.04,30.64" 拆成 (经度, 纬度)"""
    if not text or "," not in str(text):
        return None
    parts = str(text).split(",")[:2]
    try:
        return float(parts[0]), float(parts[1])
    except (TypeError, ValueError):
        return None


def _to_float(value) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """两点球面距离，单位公里"""
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# 单程超过这个公里数，基本等于"一天跑了两个片区"，值得提示用户
MAX_LEG_KM = 10.0

# 餐厅离当天活动中心超过这个距离，宁可不排（不能让人为一顿饭跑 27 公里）
MEAL_MAX_KM = 3.0

# 到达后要留的时间：取行李、进城、到酒店放东西
ARRIVAL_BUFFER_MIN = 90
# 返程日提前量：到站/机场安检、值机
DEPARTURE_LEAD_MIN = 120

# 推荐模式只从知识库里挑（有资料的热门景点）；
# 少于这个数量说明该城市知识库还没建，退回外部检索，避免"没得选"。
KB_MIN_CANDIDATES = 10
KB_CANDIDATE_LIMIT = 80

HHMM_RE = re.compile(r"^\s*(\d{1,2})\s*[:：]\s*(\d{2})\s*$")

# 时间段的三种写法：09:00-18:00 / 09:00~22:00 / 09:00至18:00
TIME_RANGE = re.compile(r"\d{1,2}:\d{2}\s*[-–~至]\s*\d{1,2}:\d{2}")
ALL_DAY = {"00:00-24:00", "0:00-24:00", "00:00-23:59"}


def _normalize_open_time(raw) -> tuple:
    """把高德 open_time / opentime2 拆成 (主营业时间, 补充说明)

    实测这两个字段非常脏，直接显示就是乱码：
        '00:00-24:00 09:00-22:00'                          两个时间段挤一起
        '00:00-24:00；博客楼冬季开闭馆时间09:00-18:00,夏季09:00-19:00'
        '周一至周日 09:00-18:00'                            带星期前缀
        []                                                 空列表
    规则：取第一个时间段当主值（00:00-24:00 归一为“全天开放”），
    其余内容归入说明；纯星期这类没有数字的前缀直接丢弃。
    """
    if not raw:
        return "", ""
    if isinstance(raw, (list, tuple)):
        raw = " ".join(str(x) for x in raw if x)
    text = str(raw).replace("；", ";").replace("，", ",").strip()
    if not text:
        return "", ""

    segments = [s.strip() for s in re.split(r"[;\n]", text) if s.strip()]
    head, tail = segments[0], segments[1:]
    ranges = TIME_RANGE.findall(head)

    if not ranges:
        # 没有时间段：短的就当主值，长的进说明
        return (text, "") if len(text) <= 20 else ("", text)

    main = ranges[0].replace(" ", "")
    rest = head.replace(ranges[0], "", 1).strip(" ,;、")
    notes = ([rest] if rest else []) + tail
    note = "; ".join(n for n in notes if n)
    if note and not re.search(r"\d", note):
        note = ""            # "周一至周日" 这类丢弃
    # 注意：这里**不能截断**——排程器的 closed_on() 要靠 note 里的"周一闭馆"跳过闭馆日，
    # 截断可能正好把它切掉。长文本在前端用 CSS 省略号显示，日志里单独截断。
    if main in ALL_DAY:
        main = "全天开放"
    return main, note


# ----------------------------------------------------------------------
# 用户指定景点的两条纯规则（不碰网络，可单独测试）
# ----------------------------------------------------------------------
def _name_score(poi_name: Optional[str], query: Optional[str]) -> int:
    """名称匹配度：完全一致 3、以查询开头 2、互相包含 1、不相关 0"""
    a, b = (poi_name or "").strip(), (query or "").strip()
    if not a or not b:
        return 0
    if a == b:
        return 3
    if a.startswith(b):
        return 2
    if b in a or a in b:
        return 1
    return 0


def _pick_poi(pois: list, name: str) -> Optional[dict]:
    """从搜索结果里挑出真正对得上的那个 POI，挑不到返回 None

    为什么不直接取第一条：高德搜"人民公园"会返回"人民公园地铁站"、
    "人民公园东门"等一堆；搜"宽窄巷子"可能先给停车场。取第一条经常张冠李戴，
    所以按匹配度打分，完全匹配优先。
    """
    best, best_score = None, 0
    for p in pois or []:
        score = _name_score(p.get("name"), name)
        if score > best_score:
            best, best_score = p, score
    return best if best_score >= 1 else None


def _day_center(day: dict):
    """一天里所有带坐标景点的重心；(纬度, 经度) 或 None"""
    pts = [
        (a["location"]["latitude"], a["location"]["longitude"])
        for a in day.get("attractions", [])
        if (a.get("location") or {}).get("latitude")
    ]
    if not pts:
        return None
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))


def _inject_missing(days: list, facts: list, must_names: list) -> list:
    """把模型漏掉的必去景点补回去，返回补了哪些

    为什么必须补：用户明确说"我要去这三个"，少一个就是没满足需求。
    补到哪天：选"离该景点最近"的一天（并列时选当天景点最少的一天），
    这样既顺路、又不把某一天塞爆。
    """
    present = {(a.get("name") or "").strip() for d in days for a in d.get("attractions", [])}
    added = []
    for fact in facts:
        name = (fact.get("name") or "").strip()
        if not name or name in present or not days:
            continue
        target = None
        best_key = None
        for day in days:
            center = _day_center(day)
            loc = fact.get("location") or {}
            if center and loc:
                dist = _haversine(center[0], center[1],
                                  loc.get("latitude", 0), loc.get("longitude", 0))
            else:
                dist = 9999.0
            key = (dist, len(day.get("attractions", [])))
            if best_key is None or key < best_key:
                target, best_key = day, key
        if target is None:
            continue
        target.setdefault("attractions", []).append(
            {**fact, "description": "用户指定的必去景点"})
        present.add(name)
        added.append(name)
    return added


def _unscheduled_must_visit(days: list) -> list:
    """必去景点里"进了行程但没排上时间"的那些

    两种漏法要分清：
      ① 模型没安排 → _inject_missing 补回 day["attractions"]（内容层面）；
      ② 补回来了，但排程器算下来说"闭馆前来不及" → 时间轴里没有它。
    第 ② 种最危险：界面上看不到这个景点，用户以为忘了，其实是被跳过的。
    所以这里把它们捞出来，升级成 warnings 里的明确提示。
    """
    out = []
    for day in days:
        item_names = {(i.get("name") or "").strip() for i in day.get("items", [])}
        for a in day.get("attractions", []):
            name = (a.get("name") or "").strip()
            if a.get("user_specified") and name and name not in item_names and name not in out:
                out.append(name)
    return out


def parse_hhmm(text) -> Optional[int]:
    """"14:30" -> 870（分钟）；认不出来返回 None"""
    m = HHMM_RE.match(str(text or ""))
    if not m:
        return None
    hour, minute = int(m.group(1)), int(m.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour * 60 + minute


def build_day_windows(n_days: int, arrival_time: Optional[str] = None,
                      departure_time: Optional[str] = None) -> tuple:
    """按"到达时间/返程时间"算出每天可用的时间窗，返回 (windows, warnings)

    外地游客的行程两头是残缺的：
      第一天：下飞机/高铁 -> 取行李 -> 进城 -> 酒店放东西，通常要 1.5 小时，
              真正开始玩往往已到下午；
      最后一天：要提前 2 小时到站/机场，晚上的航班还好，中午的航班就只剩上午。
    不做这件事，系统会给"11:00 落地"的人排一个 09:00 开始的一整天行程。
    """
    windows = [(DAY_START, DAY_END) for _ in range(max(0, n_days))]
    warnings: list = []
    if not windows:
        return windows, warnings

    arrival = parse_hhmm(arrival_time)
    if arrival is not None:
        start = max(DAY_START, arrival + ARRIVAL_BUFFER_MIN)
        if start >= DAY_END:
            windows[0] = (DAY_END, DAY_END)
        else:
            windows[0] = (start, DAY_END)

    departure = parse_hhmm(departure_time)
    if departure is not None:
        end = min(DAY_END, departure - DEPARTURE_LEAD_MIN)
        # 1 天行程时，第一天和最后一天是同一天：起点要用"到达后"的时间，不能重置成 09:00
        start = windows[-1][0]
        if end <= start:
            windows[-1] = (start, start)
        else:
            windows[-1] = (start, end)

    # 提示按**最终窗口**算：1 天行程里到达和返程会互相压缩，
    # 用中间值算会给出"可玩 4.5 小时"但实际只有 2.5 小时的假话。
    if arrival is not None:
        start, end = windows[0]
        if end <= start:
            warnings.append(
                f"第一天 {arrival_time} 才到，加上取行李进城基本排不进景点，"
                f"建议只安排酒店附近吃饭")
        else:
            warnings.append(
                f"第一天按 {arrival_time} 到达算，可玩约 {(end - start) / 60:.1f} 小时"
                f"（已预留 {ARRIVAL_BUFFER_MIN} 分钟取行李+进城）")
    if departure is not None:
        start, end = windows[-1]
        if end <= start:
            warnings.append(
                f"最后一天 {departure_time} 返程，需提前 {DEPARTURE_LEAD_MIN} 分钟到站，"
                f"建议当天不安排景点")
        else:
            warnings.append(
                f"最后一天需在 {hhmm(end)} 前结束"
                f"（{departure_time} 返程，预留 {DEPARTURE_LEAD_MIN} 分钟到站）")

    return windows, warnings


def describe_day_from_content(day: dict) -> str:
    """用**实际排进当天**的景点重写这句概述

    为什么要重写：模型先写描述，后端随后按片区把景点重新分过天，
    于是会出现"描述里说东郊记忆和某某，实际只排了东郊记忆"——
    用户看到的标题和内容对不上，比没有描述更糟。

    重写只依赖真实数据（景点名 + 里程 + 在途），所以永远对得上。
    """
    # 优先用时间轴里真正排进去的景点（被跳过的不算），没有时间轴才退回 attractions
    names = [i.get("name") for i in day.get("items") or []
             if i.get("type") == "attraction" and i.get("name")]
    if not names:
        names = [a.get("name") for a in day.get("attractions") or [] if a.get("name")]
    if not names:
        return "当天没有可安排的景点"

    head = "、".join(names[:3])
    if len(names) > 3:
        head += f" 等 {len(names)} 个"
    parts = [f"{head}：同片区就近安排"]

    metrics = day.get("metrics") or {}
    if metrics.get("attractions"):
        parts.append(f"{metrics['attractions']} 个景点")
    if metrics.get("distance_km"):
        parts.append(f"全程约 {metrics['distance_km']} 公里")
    if metrics.get("travel_minutes"):
        parts.append(f"在途 {metrics['travel_minutes']} 分钟")
    return "，".join(parts) + "。"


def kb_candidates(cards: list, limit: int = KB_CANDIDATE_LIMIT) -> list:
    """从知识库卡片里挑出"可以推荐"的景点，按评分从高到低

    推荐模式候选只能来自这里：**有资料的点**才讲得出玩法、门票、几点去。
    外部检索留给"用户点名要去"的景点——那条路径是用户明确要求的，
    资料不全也要满足。
    """
    rows = []
    for card in cards or []:
        meta = card.get("meta") or {}
        name = (meta.get("name") or "").strip()
        if not name:
            continue
        if (meta.get("type") or "") in ("城市", "通用"):
            continue
        try:
            rating = float(meta.get("rating") or 0)
        except (TypeError, ValueError):
            rating = 0.0
        rows.append({"name": name, "type": meta.get("type") or "",
                     "rating": rating})
    rows.sort(key=lambda r: -r["rating"])
    return rows[:limit]


class TripPlannerAgent:
    @property
    def kb(self):
        """知识库（首次访问才加载；用 object.__new__ 造的测试实例也不会炸）"""
        if not hasattr(self, "_kb_cache"):
            from app.rag.index import get_kb

            self._kb_cache = get_kb()
        return self._kb_cache

    def __init__(self):
        # 景点详情缓存：必去景点解析时已经查过一次，回填阶段不必再问一遍高德
        self._detail_cache: Dict[str, dict] = {}

        # 一个 MCP 服务器进程，展开出 12 个工具（对应教材 13.4.3 的共享思路）
        self.mcp = MCPTool(
            name="amap_mcp",
            command=settings.amap_mcp_command,
            args=["-y", "@amap/amap-maps-mcp-server"],
            env={"AMAP_MAPS_API_KEY": settings.amap_api_key},
            auto_expand=True,
        )
        self.tool_map: Dict[str, object] = {t.name: t for t in self.mcp.get_expanded_tools()}
        print(f"MCP 已连接，可用工具 {len(self.tool_map)} 个")

        common = dict(api_key=settings.llm_api_key,
                      base_url=settings.llm_base_url,
                      model=settings.llm_model)

        self.attraction_agent = ToolCallingAgent(
            name="AttractionSearchAgent", system_prompt=ATTRACTION_AGENT_PROMPT,
            tools=[self.tool_map["maps_text_search"]], **common)
        self.weather_agent = ToolCallingAgent(
            name="WeatherQueryAgent", system_prompt=WEATHER_AGENT_PROMPT,
            tools=[self.tool_map["maps_weather"]], **common)
        self.hotel_agent = ToolCallingAgent(
            name="HotelAgent", system_prompt=HOTEL_AGENT_PROMPT,
            tools=[self.tool_map["maps_text_search"]], **common)
        self.planner_agent = ToolCallingAgent(
            name="PlannerAgent", system_prompt=PLANNER_AGENT_PROMPT, tools=[], **common)

    # ------------------------------------------------------------------
    # 工具层：所有"事实"都从这里取
    # ------------------------------------------------------------------
    def _call(self, tool: str, params: dict) -> dict:
        """调用一个 MCP 工具并把结果解析成 dict，失败返回 {}"""
        try:
            raw = self.tool_map[tool].run(params)
            time.sleep(0.3)  # 轻微间隔，避免触发高德 QPS 限制
            return json.loads(raw) if isinstance(raw, str) else (raw or {})
        except Exception as e:
            print(f"  工具调用失败 {tool} {params}: {e}")
            return {}

    def _search(self, keywords: str, city: str) -> list:
        data = self._call("maps_text_search", {"keywords": keywords, "city": city})
        return data.get("pois", []) or []

    def _detail(self, poi_id: str) -> dict:
        if not poi_id:
            return {}
        return self._call("maps_search_detail", {"id": poi_id})

    def _detail_by_name(self, name: str, city: str) -> dict:
        """按名称找到 POI 再取详情（坐标/评分/开放时间/照片/人均都在详情里）"""
        if not name:
            return {}
        key = f"{city}|{name}"
        if key in self._detail_cache:          # 同一次请求里重复查同一个景点直接命中
            return self._detail_cache[key]
        pois = self._search(name, city)
        if not pois:
            return {}
        picked = _pick_poi(pois, name) or pois[0]
        detail = self._detail(picked.get("id"))
        if detail:
            self._detail_cache[key] = detail
        return detail

    def _kb_brief(self, city: str) -> str:
        """把知识库里该城市的热门景点整理成"候选清单"，给模型挑

        为什么不让模型自己搜：模型搜出来的是"全城任意 POI"，
        包括我们没有资料的商场、展演空间（实测排进过"The Gate量子介"），
        那种点讲不出玩法、没有门票、没有攻略，等于把半成品塞给用户。
        推荐模式只从有资料的景点里挑；用户点名要的点才走外部检索。
        """
        cards = [c for c in self.kb.cards
                 if (c.get("meta") or {}).get("city") == city]
        rows = kb_candidates(cards)
        if len(rows) < KB_MIN_CANDIDATES:
            return ""
        return "\n".join(
            f"- {row['name']}（{row['type'] or '景点'}，评分 {row['rating'] or '—'}）"
            for row in rows)

    def _resolve_must_visit(self, names: list, city: str) -> tuple:
        """把用户给的景点名换成事实（坐标/地址/开放时间），返回 (命中的, 没找到的)

        这里只做"翻译"——把文字变成高德认得的 POI。查不到就如实记下来，
        绝不编一个坐标，也不拿名字相近的景点顶替（宁缺毋滥）。
        """
        facts, unmatched = [], []
        for raw in names:
            name = (raw or "").strip()
            if not name:
                continue
            detail = self._detail_by_name(name, city)
            loc = _split_location(detail.get("location"))
            if not detail or not loc:
                unmatched.append(name)
                print(f"  指定景点未找到：{name}")
                continue
            facts.append({
                "name": detail.get("name") or name,
                "address": detail.get("address") or "",
                "location": {"longitude": loc[0], "latitude": loc[1]},
                "visit_duration": 90,          # 先给个默认，模型可在规划时调整
                "description": "用户指定的必去景点",
                "user_specified": True,
            })
            print(f"  指定景点命中：{name} → {facts[-1]['name']} @ {loc}")
        return facts, unmatched

    def _geocode(self, name: str, address: str, city: str):
        """兜底：用 maps_geo 把地址或名称转成经纬度"""
        for query in (address, name):
            if not query:
                continue
            data = self._call("maps_geo", {"address": query, "city": city})
            for h in data.get("return") or data.get("geocodes") or []:
                loc = _split_location(h.get("location"))
                if loc:
                    return loc
        return None

    # ------------------------------------------------------------------
    # 回填层：把工具查到的真实数据写进模型输出的 JSON
    # ------------------------------------------------------------------
    def _enrich_attractions(self, data: dict, city: str) -> None:
        """景点：坐标/地址/评分/图片以高德为准；门票与开放时间走"高德 + 知识库"合并

        规则见 tools/facts.py：高德优先、知识库补缺、两边不一致时标 conflict 并记入告警。
        返回冲突清单（调用方拼进 plan.warnings），保证"两个来源打架"不会被悄悄吞掉。
        """
        conflicts = []
        for day in data.get("days", []):
            for a in day.get("attractions", []):
                name = (a.get("name") or "").strip()
                d = self._detail_by_name(name, city)
                loc = _split_location(d.get("location")) or self._geocode(name, a.get("address", ""), city)
                if loc:
                    a["location"] = {"longitude": loc[0], "latitude": loc[1]}
                else:
                    a["location"] = {"longitude": 0.0, "latitude": 0.0}

                a["name"] = d.get("name") or name
                a["address"] = d.get("address") or a.get("address") or ""
                a["rating"] = _to_float(d.get("rating"))

                # 知识库里的同一张卡：高德缺什么就补什么
                card = self.kb.fact_for(a["name"], city) if self.kb else None

                # opentime2 信息更全（含商户/旺季说明），优先用它
                raw_open = d.get("opentime2") or d.get("open_time")
                amap_main, amap_note = _normalize_open_time(raw_open)
                a["open_time"], a["open_time_note"] = merge_open_time(
                    amap_main, amap_note, card)
                a["image_url"] = ((d.get("photos") or {}).get("url") or "").strip() or None

                cost = d.get("cost") or []
                # 价格对象：数值和口径一起带，前端才知道这是"查到的"还是"未收录"
                amap_ticket = parse_cost(cost)
                quote = merge_ticket(amap_ticket, card)
                a["ticket"] = PriceQuote(**quote).model_dump()
                # 预算层只认数字：合并后能算出价格就填上（可能来自知识库）
                a["ticket_price"] = (int(quote["value"])
                                     if quote.get("value") is not None else None)

                conflict = conflicts_of(quote, a["open_time_note"])
                if conflict:
                    conflicts.append(f"{a['name']}：{conflict}")

                poi_type = d.get("type") or ""
                if poi_type:
                    a["category"] = poi_type.split(";")[-1]
                a["indoor"] = is_indoor(poi_type)

                ticket = "未收录" if a["ticket_price"] is None else f"{a['ticket_price']}元"
                # 日志里截断：高德的营业时间说明常常几百字，会把日志刷屏
                note_preview = (a.get("open_time_note") or "")
                if len(note_preview) > 40:
                    note_preview = note_preview[:40] + "…"
                print(f"  景点 {a['name']} | 坐标 {loc} | 评分 {a['rating']} | 门票 {ticket}"
                      f" | 开放 {a['open_time'] or '未知'}"
                      + (f"（{note_preview}）" if note_preview else ""))
        return conflicts

    def _around_hotels(self, lng: float, lat: float, budget_tier: str) -> list:
        """以当天景点重心为圆心做周边搜索，返回附近的酒店（含坐标/评分/商圈）"""
        pois = []
        for radius in (2000, 4000, 8000):
            data = self._call("maps_around_search", {
                "location": f"{lng:.6f},{lat:.6f}",
                "keywords": "酒店",
                "radius": str(radius),
            })
            pois = data.get("pois", []) or []
            if pois:
                break
        if not pois:
            return []

        out = []
        for p in pois[:8]:
            d = self._detail(p.get("id", ""))
            poi_type = d.get("type") or ""
            # 周边搜索会混进茶馆、公寓，只保留真正的住宿服务
            if poi_type and "住宿服务" not in poi_type:
                continue
            loc = _split_location(d.get("location"))
            if not loc:
                continue
            out.append({
                "name": d.get("name") or p.get("name") or "",
                "address": d.get("address") or p.get("address") or "",
                "location": {"longitude": loc[0], "latitude": loc[1]},
                "price_range": "",
                "rating": str(d.get("rating") or ""),
                "distance": "",
                "business_area": d.get("business_area") or "",
                "type": poi_type.split(";")[-1] if poi_type else "",
                "estimated_cost": None,
                "price": hotel_quote(budget_tier).model_dump(),
            })
        return out

    def _assign_hotels(self, data: dict, city: str, budget_tier: str) -> None:
        """按片区分段住宿：同一片区的连续几天住一家，换片区才换酒店

        为什么不是"全程一家"：成都这类城市可能出现"市区玩两天 + 青城山一天"，
        全城重心落在两片之间，去哪都 40 公里。所以按 regroup_days 分好的片区
        （day["_cluster"]）切段：一段一家，段内不换。

        为什么也不是"每天一家"：同一片区里连住几天还换酒店，是退房拖行李的折腾。

        房价高德不提供，仍按住宿档位给"参考区间"，标注 estimated。
        """
        days = data.get("days", [])
        if not days:
            return

        # ① 按"连续同片区"切段
        segments = []
        for day in days:
            cid = day.get("_cluster", 0)
            if segments and segments[-1][0] == cid:
                segments[-1][1].append(day)
            else:
                segments.append((cid, [day]))

        for cid, seg_days in segments:
            points = [
                (a["location"]["latitude"], a["location"]["longitude"])
                for day in seg_days
                for a in day.get("attractions", [])
                if (a.get("location") or {}).get("latitude")
            ]
            if not points:
                continue
            clat = sum(p[0] for p in points) / len(points)
            clng = sum(p[1] for p in points) / len(points)

            options = self._around_hotels(clng, clat, budget_tier)
            if not options:
                print(f"  片区 {cid} 未搜到周边酒店")
                continue

            for h in options:
                h["_dist"] = _haversine(clat, clng,
                                        h["location"]["latitude"], h["location"]["longitude"])
            options.sort(key=lambda h: h["_dist"])
            hotels = []
            for h in options[:3]:
                dist = h.pop("_dist")
                hotels.append({**h, "distance": f"距本片区行程中心约 {dist:.1f} 公里"})

            for day in seg_days:
                day["hotels"] = hotels
                day["hotel"] = hotels[0]
                day["accommodation"] = hotels[0]["name"]

            span = f"第{seg_days[0].get('day_index', 0) + 1}"
            if len(seg_days) > 1:
                span += f"–{seg_days[-1].get('day_index', 0) + 1}"
            print(f"  住宿（{span} 天，片区 {cid}）：{hotels[0]['name']} 等 {len(hotels)} 家")

    def _restaurant_candidates(self, city: str, center: Optional[tuple] = None) -> list:
        """餐厅候选：优先以 center=(lng, lat) 为圆心周边搜，搜不到再退回全城

        为什么不能全城搜：实测"美食"全城搜索返回的是天府大道/环球中心一带，
        而当天景点在武侯祠（市中心），直线差 10 公里以上——会出现"白天看草堂、
        晚上跑到高新区吃饭"。和住宿踩过的是同一个坑。
        """
        pois = []
        if center:
            for radius in (1500, 3000, 6000):
                data = self._call("maps_around_search", {
                    "location": f"{center[0]:.6f},{center[1]:.6f}",
                    "keywords": "美食",
                    "radius": str(radius),
                })
                pois = data.get("pois", []) or []
                if pois:
                    break
        if not pois:
            pois = self._search("美食", city) or self._search("餐厅", city)

        out = []
        for p in pois[:12]:
            d = self._detail(p.get("id", ""))
            poi_type = d.get("type") or ""
            if poi_type and "餐饮" not in poi_type and "美食" not in poi_type:
                continue
            loc = _split_location(d.get("location"))
            unit_cost = parse_cost(d.get("cost"))
            km = None
            if center and loc:
                km = _haversine(center[1], center[0], loc[1], loc[0])
            out.append({
                "name": d.get("name") or p.get("name") or "",
                "address": d.get("address") or p.get("address") or "",
                "location": None if not loc else {"longitude": loc[0], "latitude": loc[1]},
                "rating": _to_float(d.get("rating")),
                "estimated_cost": unit_cost,
                "price": meal_quote(unit_cost).model_dump(),
                "_km": km,
            })
        if center:
            out.sort(key=lambda r: (r["_km"] is None, r["_km"] or 0))
        return out

    def _meal_pool_for(self, day: dict, city: str, budget_tier: str) -> list:
        """给一天的餐厅候选池 —— 这里只回答"有哪些可选"，不回答"选哪家"

        为什么把"选哪家"推给排程器：
          只有排程器知道 12:00 时人站在哪个景点门口。原实现以"当天景点重心"
          为圆心取最近 3 家轮流塞，于是①午餐和晚餐可能撞同一家；②午饭那家
          可能在下午才去的景点旁边，中午要专程跑一趟。
          现在这里只产出带坐标的候选，由 scheduler 在"该吃饭的那一刻"按当前位置
          挑最近的一家，并保证当天不重复、跨天也尽量不重复。
        """
        points = [
            (a["location"]["latitude"], a["location"]["longitude"])
            for a in day.get("attractions", [])
            if (a.get("location") or {}).get("latitude")
        ]
        center = None
        if points:
            center = (sum(p[1] for p in points) / len(points),   # lng
                      sum(p[0] for p in points) / len(points))   # lat

        candidates = [c for c in self._restaurant_candidates(city, center)
                      if c["estimated_cost"] is not None]

        # 只保留"当天活动中心 3 公里内"的餐厅：
        # 周边搜不到时 _restaurant_candidates 会退回全城搜，那会给出几十公里外的店；
        # 让人为一顿饭跑 27 公里，不如不排。
        if center is not None:
            near = [c for c in candidates
                    if c.get("_km") is not None and c["_km"] <= MEAL_MAX_KM]
            if not near:
                print(f"  第{int(day.get('day_index', 0)) + 1}天"
                      f"{MEAL_MAX_KM:.0f} 公里内没有带人均的餐厅，餐食留空")
                return []
            candidates = near

        if not candidates:
            print(f"  第{int(day.get('day_index', 0)) + 1}天未取到带人均的餐厅，餐饮留空")
            return []

        lo, hi = MEAL_TIERS.get(budget_tier, (0, 99999))
        in_tier = [c for c in candidates if lo <= c["estimated_cost"] <= hi]
        if not in_tier:
            print(f"  第{int(day.get('day_index', 0)) + 1}天档位内无餐厅，退回全部候选")
        return (in_tier or candidates)[:8]

    def _build_schedules(self, data: dict, transportation: str,
                         city: str, budget_tier: str,
                         windows: Optional[list] = None) -> list:
        """把景点和餐厅排成时间轴 —— 这一步不经过模型，纯算术

        模型给的 visit_duration 和"上午/下午"是文案，这里用坐标、营业时间和
        交通方式把它们落实成"几点到几点"，排不下的景点会在 schedule_note 里说明原因。

        餐食也在这里落定：先给当天一个候选池，再由 scheduler 在"该吃饭的时刻"
        按当前位置挑最近的一家，选中的写回 day["meals"]。

        返回需要提示用户的事项（比如某天路线跨度太大），由调用方合并进 warnings。
        """
        used_names = set()      # 跨天不重复：今天吃过的，明天不再推荐
        warnings: list = []
        wmap = weather_by_date(data.get("weather_info") or [])

        # 真实道路路径：一次 /plan 共用一个路由器（内部有缓存 + 限速）
        router = AmapRouter(settings.amap_api_key, transportation, city) \
            if settings.amap_api_key else None
        if router is None:
            print("  未配置高德 Web 服务 Key，路线按直线估算")

        for index, day in enumerate(data.get("days", [])):
            factor = day_factor(wmap.get(str(day.get("date") or "")))
            pool = self._meal_pool_for(day, city, budget_tier)
            # 到达日/返程日的可用时间窗（没有就交给排程器用默认 09:00-20:00）
            window = windows[index] if windows and index < len(windows) else (None, None)
            result = build_day_schedule(day, transportation,
                                        meal_pool=pool, used_names=used_names,
                                        leg_fn=router.leg if router else None,
                                        rainy=bool(factor and factor["rainy"]),
                                        start_at=window[0], end_by=window[1])
            day["items"] = result["items"]
            day["route"] = result["route"]
            day["metrics"] = result["metrics"]
            day["schedule_note"] = result["note"]
            day["meals"] = result["meals"]
            used_names.update(m.get("name") for m in result["meals"] if m.get("name"))

            m = result["metrics"]
            meals_brief = " / ".join(
                f"{'午' if meal.get('type') == 'lunch' else '晚'}餐 {meal.get('name')}"
                f"({meal.get('estimated_cost')}元)" for meal in result["meals"])
            day_no = int(day.get("day_index", 0)) + 1
            print(f"  第{day_no}天日程：{result['note']}")
            if meals_brief:
                print(f"    餐食：{meals_brief}")
            print(f"    路线：{len(result['route'])} 段，最长一段 {m['max_leg_km']} 公里")

            if not result["meals"] and day.get("attractions"):
                warnings.append(
                    f"第 {day_no} 天景点 3 公里内没有找到带人均的餐厅，餐食暂时留空")

            # 天气与安排的冲突：只提示，不替用户删景点
            warnings.extend(day_warnings(day, factor))

            # 合理性提示：单程太远的一天，基本等于跑了两个片区
            if m["max_leg_km"] > MAX_LEG_KM:
                warnings.append(
                    f"第 {day_no} 天有一程约 {m['max_leg_km']} 公里、当天在途 "
                    f"{m['travel_minutes']} 分钟，景点跨度偏大；可以调换当天景点或减少一个")

        if router and router.failures:
            warnings.append(
                f"有 {router.failures} 段路线未能取到高德实际路径，已按直线估算；"
                f"地图上这几段是直线，不代表真实道路")
        if router:
            print(f"  路径规划：{router.calls} 次调用，失败 {router.failures} 次")
        return warnings

    def _compute_budget(self, data: dict, budget_tier: str) -> None:
        """预算交给 price_provider 统一汇总：已确认支出 与 预估支出 分开"""
        data["budget"] = build_budget(data.get("days", []), budget_tier)
        b = data["budget"]
        print(f"  预算：已确认 {b['confirmed_total']:.0f} 元，"
              f"参考区间 {b['estimated_min']:.0f}–{b['estimated_max']:.0f} 元")
        print(f"  覆盖率：{b['coverage']}")

    # ------------------------------------------------------------------
    # 编排层
    # ------------------------------------------------------------------
    def _build_planner_query(self, request, attraction_response, weather_response,
                             hotel_response, must_block: str = "") -> str:
        return f"""
请根据以下信息生成{request.city}的{request.days}日旅行计划：

**用户需求：**
- 目的地：{request.city}
- 日期：{request.start_date} 至 {request.end_date}
- 天数：{request.days}天
- 偏好：{request.preferences}
- 预算档位：{request.budget}
- 交通方式：{request.transportation}
- 住宿类型：{request.accommodation}

{must_block}
**景点信息：**
{attraction_response}

**天气信息：**
{weather_response}

**酒店信息：**
{hotel_response}

请输出符合要求的 JSON 行程。景点名请原样照抄，不要填写价格字段。
**只使用上面列出的景点，不要自己添加清单以外的地点。**
"""

    @staticmethod
    def _must_visit_block(must_facts: list, auto_fill: bool) -> str:
        """拼"必去景点"那一段提示词 —— 这是两种模式的唯一差别

        模式一（推荐模式）：must_visit 为空，这段是空字符串，提示词与原来完全一致。
        模式二（指定模式）：列出必去清单，并说明能不能另外补点。
        """
        if not must_facts:
            return ""
        lines = "\n".join(f"{i + 1}. {f['name']}" for i, f in enumerate(must_facts))
        rule = ("可以在清单之外，从候选里再挑几个景点填补空档。"
                if auto_fill else
                "严格只用这份清单，不要再添加清单以外的景点。")
        return (f"**用户指定的必去景点（必须全部出现在行程里，名称原样照抄，一个都不能少）：**\n"
                f"{lines}\n{rule}\n\n")

    @staticmethod
    def _extract_json(text: str) -> dict:
        cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end == -1:
            raise ValueError(f"模型输出里找不到 JSON：\n{text[:300]}")
        return json.loads(cleaned[start:end + 1])

    def plan_trip(self, request: TripPlanRequest) -> TripPlan:
        must_names = [n.strip() for n in (request.must_visit or []) if str(n).strip()]
        warnings: list = []

        # ① 景点来源：用户指定 / 系统推荐（两条路最后汇成同一份"景点资料"）
        if must_names:
            print(f"[1/4] 解析用户指定的 {len(must_names)} 个景点 ...")
            must_facts, unmatched = self._resolve_must_visit(must_names, request.city)
            if unmatched:
                warnings.append(
                    f"这些景点没有找到，已跳过：{'、'.join(unmatched)}"
                    f"（名称可能有误，或不在{request.city}）")
            if request.auto_fill:
                # 补充候选也优先用知识库：这样补进来的点同样讲得出玩法
                print("      补充同城候选景点（知识库）...")
                extra_response = self._kb_brief(request.city)
                if not extra_response:
                    print("      该城市知识库为空，退回外部检索")
                    warnings.append(
                        f"{request.city} 的知识库还没建立，补充景点来自实时检索，"
                        f"可能缺少玩法与门票信息")
                    extra_response = self.attraction_agent.run(
                        f"请搜索{request.city}的{request.preferences}景点")
            else:
                extra_response = "（用户要求只用指定景点，无需补充）"
            attraction_response = (
                "【用户指定，必须包含】\n"
                + "\n".join(f"- {f['name']}（{f['address'] or '地址未收录'}）"
                            for f in must_facts)
                + "\n\n【可补充的候选】\n" + str(extra_response)
            )
            must_block = self._must_visit_block(must_facts, request.auto_fill)
        else:
            # 推荐模式：只用知识库里"有资料的热门景点"做候选。
            # 外部检索留给"用户点名要去"的场景（那条路径必须满足用户）。
            print("[1/4] 从知识库取候选景点 ...")
            brief = self._kb_brief(request.city)
            if brief:
                attraction_response = brief
                print(f"      候选 {brief.count(chr(10)) + 1} 个（全部来自知识库）")
            else:
                print("      该城市知识库为空，退回外部检索")
                warnings.append(
                    f"{request.city} 的知识库还没建立，景点来自实时检索，"
                    f"可能缺少玩法与门票信息")
                attraction_response = self.attraction_agent.run(
                    f"请搜索{request.city}的{request.preferences}景点")
            must_facts, must_block = [], ""

        print("[2/4] 查询天气 ...")
        weather_response = self.weather_agent.run(f"请查询{request.city}的天气")
        print("[3/4] 推荐酒店 ...")
        hotel_response = self.hotel_agent.run(f"请推荐{request.city}的{request.accommodation}")

        print("[4/4] 整合行程 ...")
        raw = self.planner_agent.run(
            self._build_planner_query(request, attraction_response, weather_response,
                                      hotel_response, must_block))
        data = self._extract_json(raw)

        data.setdefault("city", request.city)
        data.setdefault("start_date", request.start_date)
        data.setdefault("end_date", request.end_date)
        data.setdefault("days", [])
        data.setdefault("weather_info", [])
        data.setdefault("overall_suggestions", "")
        data.setdefault("suggestions", [])
        data["warnings"] = warnings

        # ② 模型有概率漏掉必去景点：漏了就在"最不顺路代价最小"的那天补回去
        if must_facts:
            added = _inject_missing(data.get("days", []), must_facts, must_names)
            if added:
                print(f"  模型漏掉的必去景点已补回：{added}")
                warnings.append(f"以下景点由系统补入行程（模型未主动安排）：{'、'.join(added)}")

        print("回填景点事实字段 ...")
        warnings.extend(self._enrich_attractions(data, request.city))

        # ③ 标记"用户指定"，前端据此打标
        #    注意要把"用户写的名字"和"高德规范后的名字"都算上：
        #    用户写"武侯祠"，高德返回"武侯祠博物馆"，不合并就标不上。
        wanted = {n.strip() for n in must_names}
        wanted.update((f.get("name") or "").strip() for f in must_facts)
        for day in data.get("days", []):
            for a in day.get("attractions", []):
                if (a.get("name") or "").strip() in wanted:
                    a["user_specified"] = True

        # ④ 按片区重排：一天的景点必须在一个片区里
        #    不做这一步，模型会把相距 40 公里的点放进同一天，
        #    之后算出来的通勤时间（215 分钟）就没有参考价值了。
        print("按片区重排当天景点 ...")
        warnings.extend(regroup_days(data.get("days", []), CLUSTER_KM, must_names))
        for day in data.get("days", []):
            names = [a.get("name") for a in day.get("attractions", [])]
            print(f"  第{int(day.get('day_index', 0)) + 1}天片区 {day.get('_cluster')}："
                  f"{'、'.join(n for n in names if n) or '（空）'}")

        print("分配就近酒店 ...")
        self._assign_hotels(data, request.city, request.budget)
        print("编排当日时间轴（含选餐）...")
        # 到达日/返程日的时间窗：外地游客的行程两头是残缺的
        windows, window_warnings = build_day_windows(
            len(data.get("days", [])), request.arrival_time, request.departure_time)
        warnings.extend(window_warnings)
        warnings.extend(self._build_schedules(
            data, request.transportation, request.city, request.budget, windows))

        # 用"实际排进当天的景点"重写概述：模型原文是在片区重排之前写的，
        # 会提到已经被挪走的点（实测："东郊记忆与The Gate量子介"，实际只排了东郊记忆）
        print("校对当天概述（对不上就重写）...")
        unknown = []
        for day in data.get("days", []):
            original = (day.get("description") or "").strip()
            scheduled = [i.get("name") for i in day.get("items") or []
                         if i.get("type") == "attraction"]
            # 模型原文里点到、但实际没排进去的景点 -> 这句描述已经失真
            mentioned = [a.get("name") for a in day.get("attractions") or []
                         if a.get("name") and a["name"] in original]
            stale = any(name not in scheduled for name in mentioned)
            if stale or not original:
                day["description"] = describe_day_from_content(day)
                if stale:
                    print(f"  第{int(day.get('day_index', 0)) + 1}天概述与行程不符，已按实际内容重写")
            for a in day.get("attractions", []):
                name = (a.get("name") or "").strip()
                if name and not self.kb.has_card(name, request.city):
                    unknown.append(name)
        if unknown:
            warnings.append(
                "这些景点知识库还没收录，只能给出坐标和时间，讲不出玩法与门票："
                + "、".join(dict.fromkeys(unknown)))

        # ④ 必去景点如果在排程阶段被跳过（闭馆/时间不够），必须显式告警
        for name in _unscheduled_must_visit(data.get("days", [])):
            warnings.append(
                f"{name} 是你指定的必去景点，但受当天时间或闭馆时间限制没能排进日程，"
                f"建议减少当天景点数量或增加天数")

        # 内部字段不进 JSON
        for day in data.get("days", []):
            day.pop("_cluster", None)
            for attr in day.get("attractions", []):
                attr.pop("_km", None)

        print("计算预算 ...")
        self._compute_budget(data, request.budget)

        data["warnings"] = list(warnings)      # 上面几处可能追加过
        data["request"] = request.model_dump()  # 改单时复用（城市/交通/预算档位）
        return TripPlan(**data)

    # ------------------------------------------------------------------
    # 改单：用户对某一天提意见 -> 模型翻译成动作 -> 代码执行 -> 只重算这天
    # ------------------------------------------------------------------
    def _resolver(self, city: str):
        """给动作执行器用的"地名 -> 景点事实"函数（走高德，查不到返回 None）"""
        def resolve(name: str):
            facts, _ = self._resolve_must_visit([name], city)
            return facts[0] if facts else None
        return resolve

    def _interpret_day_change(self, day: dict, weather_text: str, instruction: str):
        """让模型把用户意见翻译成动作 JSON（失败就抛，由接口转 400/500）"""
        from openai import OpenAI

        client = OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url,
                        timeout=90)
        prompt = build_interpret_prompt(
            describe_day(day, weather_text), instruction)
        message = client.chat.completions.create(
            model=settings.llm_model,
            temperature=0.2,
            messages=[
                {"role": "system", "content": "你是严谨的行程修改助手，只输出 JSON。"},
                {"role": "user", "content": prompt},
            ],
        ).choices[0].message
        return parse_actions(message.content or "")

    def revise_day(self, plan: TripPlan, day_index: int, instruction: str) -> ReviseResponse:
        """改一天：动作由模型给，执行和重算由代码做

        只重算受影响的那一天（时间轴、路线、天气提示），
        其余天原样保留——这样用户改一处不会把整份行程洗一遍。
        """
        if not (0 <= day_index < len(plan.days)):
            raise ValueError(f"day_index 越界：{day_index}，共 {len(plan.days)} 天")

        req = plan.request
        city = (req.city if req else plan.city) or plan.city
        transportation = req.transportation if req else "公共交通"
        tier = req.budget if req else "中等"

        data = plan.model_dump()
        day = data["days"][day_index]
        factor = day_factor(weather_by_date(data.get("weather_info") or [])
                            .get(str(day.get("date") or "")))

        actions, reply, description = self._interpret_day_change(
            day, factor["text"] if factor else "", instruction)
        changes, problems = apply_day_actions(day, actions, self._resolver(city))
        print(f"  改单：{instruction} -> 动作 {actions} -> 改动 {changes} 问题 {problems}")

        warnings = list(data.get("warnings") or []) + problems

        if changes:
            # 新增的景点要补事实（坐标/开放时间/门票），再重排这一天
            warnings.extend(self._enrich_attractions({"days": [day]}, city))
            sub = {"days": [day], "weather_info": data.get("weather_info") or []}
            warnings.extend(self._build_schedules(sub, transportation, city, tier))
            data["budget"] = build_budget(data["days"], tier)

            # 当天那句概述要跟着内容走，否则卡片标题还写着已经删掉的景点
            new_desc = description or fallback_description(day)
            if new_desc and new_desc != (day.get("description") or ""):
                day["description"] = new_desc
                changes.append("更新当天概述")

            # 新景点如果离当天其他点很远，提示一句（不阻止，用户自己选的）
            if day.get("metrics") and day["metrics"]["max_leg_km"] > MAX_LEG_KM:
                warnings.append(
                    f"第 {day_index + 1} 天有景点跨度较大（最长一段 "
                    f"{day['metrics']['max_leg_km']} 公里），通勤会明显变长")

        data["warnings"] = warnings
        return ReviseResponse(plan=TripPlan(**data), changes=changes,
                              reply=reply or "已按你的意见调整")

    def close(self):
        self.mcp.close()
