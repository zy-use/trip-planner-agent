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
from app.models.schemas import TripPlan, TripPlanRequest
from app.tools.mcp_tool import MCPTool
from app.tools.price_provider import (
    MEAL_TIERS,
    build_budget,
    hotel_quote,
    meal_quote,
    parse_cost,
    ticket_quote,
)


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
    if main in ALL_DAY:
        main = "全天开放"
    return main, note


class TripPlannerAgent:
    def __init__(self):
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
        pois = self._search(name, city)
        if not pois:
            return {}
        return self._detail(pois[0].get("id"))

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
        """景点：坐标、地址、评分、开放时间、门票、图片，全部以高德为准"""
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
                # opentime2 信息更全（含商户/旺季说明），优先用它
                raw_open = d.get("opentime2") or d.get("open_time")
                a["open_time"], a["open_time_note"] = _normalize_open_time(raw_open)
                a["image_url"] = ((d.get("photos") or {}).get("url") or "").strip() or None

                cost = d.get("cost") or []
                a["ticket_price"] = parse_cost(cost)
                # 价格对象：数值和口径一起带，前端才知道这是"查到的"还是"未收录"
                a["ticket"] = ticket_quote(a["ticket_price"]).model_dump()

                poi_type = d.get("type") or ""
                if poi_type:
                    a["category"] = poi_type.split(";")[-1]

                ticket = "未收录" if a["ticket_price"] is None else f"{a['ticket_price']}元"
                print(f"  景点 {a['name']} | 坐标 {loc} | 评分 {a['rating']} | 门票 {ticket}"
                      f" | 开放 {a['open_time'] or '未知'}"
                      + (f"（{a['open_time_note']}）" if a.get("open_time_note") else ""))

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
        """每天以景点重心为中心搜周边酒店，按距离排序，最近的标为推荐

        房价高德不提供，统一按住宿档位给"参考区间"，并标注 estimated。
        """
        for day in data.get("days", []):
            points = [
                (a["location"]["latitude"], a["location"]["longitude"])
                for a in day.get("attractions", [])
                if (a.get("location") or {}).get("latitude")
            ]
            if not points:
                continue
            clat = sum(p[0] for p in points) / len(points)
            clng = sum(p[1] for p in points) / len(points)

            options = self._around_hotels(clng, clat, budget_tier)
            if not options:
                print(f"  第{int(day.get('day_index', 0)) + 1}天未搜到周边酒店")
                continue

            for h in options:
                h["_dist"] = _haversine(clat, clng,
                                        h["location"]["latitude"], h["location"]["longitude"])
            options.sort(key=lambda h: h["_dist"])
            picked = options[:5]

            day["hotels"] = []
            for h in picked:
                dist = h.pop("_dist")
                day["hotels"].append({**h, "distance": f"距当日景点约 {dist:.1f} 公里"})
            day["hotel"] = day["hotels"][0]
            day["accommodation"] = day["hotels"][0]["name"]

            summary = " / ".join(f"{h['name']}({h['distance'].replace('距当日景点约 ', '')})"
                                 for h in day["hotels"])
            print(f"  第{int(day.get('day_index', 0)) + 1}天住宿推荐：{summary}")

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

    def _assign_meals(self, data: dict, city: str, budget_tier: str) -> None:
        """每天以景点重心为圆心搜周边餐厅，按档位挑 3 家，人均用高德 cost"""
        lo, hi = MEAL_TIERS.get(budget_tier, (0, 99999))

        for day in data.get("days", []):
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
            if not candidates:
                print(f"  第{int(day.get('day_index', 0)) + 1}天未取到带人均的餐厅，跳过餐饮分配")
                continue

            in_tier = [c for c in candidates if lo <= c["estimated_cost"] <= hi]
            pool = in_tier or candidates
            if not in_tier:
                print(f"  第{int(day.get('day_index', 0)) + 1}天档位内无餐厅，按最近距离取")

            meals = []
            for i, (meal_type, label) in enumerate((("lunch", "午餐"), ("dinner", "晚餐"), ("snack", "加餐"))):
                r = pool[i % len(pool)]
                km = r.get("_km")
                meals.append({
                    "type": meal_type,
                    "name": r["name"],
                    "address": r["address"],
                    "location": r["location"],
                    "description": f"{label} · 高德人均 {r['estimated_cost']} 元",
                    "rating": r["rating"],
                    "distance": f"距当日景点约 {km:.1f} 公里" if km is not None else "",
                    "estimated_cost": r["estimated_cost"],
                    "price": r["price"],
                })
            day["meals"] = meals
            brief = " / ".join(f"{m['name']}({m['estimated_cost']}元)" for m in meals)
            print(f"  第{int(day.get('day_index', 0)) + 1}天餐饮 {brief}")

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
    def _build_planner_query(self, request, attraction_response, weather_response, hotel_response) -> str:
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

**景点信息：**
{attraction_response}

**天气信息：**
{weather_response}

**酒店信息：**
{hotel_response}

请输出符合要求的 JSON 行程。景点名请原样照抄，不要填写价格字段。
"""

    @staticmethod
    def _extract_json(text: str) -> dict:
        cleaned = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end == -1:
            raise ValueError(f"模型输出里找不到 JSON：\n{text[:300]}")
        return json.loads(cleaned[start:end + 1])

    def plan_trip(self, request: TripPlanRequest) -> TripPlan:
        print("[1/4] 搜索景点 ...")
        attraction_response = self.attraction_agent.run(
            f"请搜索{request.city}的{request.preferences}景点")
        print("[2/4] 查询天气 ...")
        weather_response = self.weather_agent.run(f"请查询{request.city}的天气")
        print("[3/4] 推荐酒店 ...")
        hotel_response = self.hotel_agent.run(f"请推荐{request.city}的{request.accommodation}")

        print("[4/4] 整合行程 ...")
        raw = self.planner_agent.run(
            self._build_planner_query(request, attraction_response, weather_response, hotel_response))
        data = self._extract_json(raw)

        data.setdefault("city", request.city)
        data.setdefault("start_date", request.start_date)
        data.setdefault("end_date", request.end_date)
        data.setdefault("days", [])
        data.setdefault("weather_info", [])
        data.setdefault("overall_suggestions", "")
        data.setdefault("suggestions", [])

        print("回填景点事实字段 ...")
        self._enrich_attractions(data, request.city)
        print("分配就近酒店 ...")
        self._assign_hotels(data, request.city, request.budget)
        print("分配餐厅 ...")
        self._assign_meals(data, request.city, request.budget)
        print("计算预算 ...")
        self._compute_budget(data, request.budget)

        return TripPlan(**data)

    def close(self):
        self.mcp.close()