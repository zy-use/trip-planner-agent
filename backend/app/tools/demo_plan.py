"""离线示例行程 —— 不联网、不调模型，用来验证前端渲染和排程结果

为什么需要它：
  /plan 要花 30 秒以上、还会消耗高德和模型的额度，改一次前端样式就跑一次
  代价太高。这里用固定的成都两日数据走**同一条回填/排程/预算**的代码路径，
  所以它验证出来的渲染效果和真实输出是一致的（数据是假的，管线是真的）。

注意：只用于开发自检，不参与线上推荐；景点、餐厅、酒店都是写死的样例。
"""
from app.models.schemas import TripPlan
from app.tools.price_provider import build_budget, hotel_quote, meal_quote, ticket_quote
from app.tools.scheduler import build_day_schedule


def _attraction(name, address, lng, lat, minutes, open_time, note="", user_specified=False):
    return {
        "name": name,
        "address": address,
        "location": {"longitude": lng, "latitude": lat},
        "visit_duration": minutes,
        "description": f"{name}（示例数据）",
        "user_specified": user_specified,
        "category": "景点",
        "rating": None,
        "image_url": None,
        "open_time": open_time,
        "open_time_note": note,
        "ticket_price": None,
        "ticket": ticket_quote(None).model_dump(),
    }


def _restaurant(name, address, lng, lat, cost):
    """候选池里的一条：只有"有哪些可选"，没有"哪顿吃它" """
    return {
        "name": name,
        "address": address,
        "location": {"longitude": lng, "latitude": lat},
        "rating": None,
        "estimated_cost": cost,
        "price": meal_quote(cost).model_dump(),
    }


def _hotel(name, lng, lat, tier="中等"):
    return {
        "name": name,
        "address": "示例地址",
        "location": {"longitude": lng, "latitude": lat},
        "price_range": "",
        "rating": "4.5",
        "distance": "距行程中心约 2.0 公里",
        "business_area": "天府广场",
        "type": "商务酒店",
        "estimated_cost": None,
        "price": hotel_quote(tier).model_dump(),
    }


def build_demo_plan(use_route: bool = False) -> TripPlan:
    """两天的成都示例：覆盖全天开放景点、闭馆时间、缺坐标、候选取餐等情形

    use_route=False（默认）走直线估算，自检脚本用它，保证不联网也能跑；
    接口 /api/trip/demo 传 True，会调高德路径规划，地图上看到的是真实道路。
    """
    days = [
        {
            "date": "2026-12-15",
            "day_index": 0,
            "description": "示例：武侯祠片区，三点步行可达",
            "transportation": "公共交通",
            "accommodation": "",
            "attractions": [
                _attraction("武侯祠", "武侯祠大街231号", 104.0475, 30.6455, 120,
                            "09:00-18:00", user_specified=True),
                _attraction("锦里", "武侯祠大街231号附1号", 104.0490, 30.6440, 90, "全天开放"),
                _attraction("杜甫草堂", "青华路37号", 104.0290, 30.6600, 120, "09:00-18:00"),
                _attraction("某无坐标景点", "地址不详", 0.0, 0.0, 60, ""),
            ],
            "meals": [],
            "hotels": [],
        },
        {
            "date": "2026-12-16",
            "day_index": 1,
            "description": "示例：宽窄巷子片区，含一个 17:00 闭馆的景点",
            "transportation": "公共交通",
            "accommodation": "",
            "attractions": [
                _attraction("宽窄巷子", "长顺上街", 104.0555, 30.6690, 90, "全天开放"),
                _attraction("文殊院", "文殊院街66号", 104.0730, 30.6760, 60, "08:00-17:00"),
                _attraction("人民公园", "少城路12号", 104.0620, 30.6590, 60, "06:00-22:00", "周一闭馆"),
            ],
            "meals": [],
            "hotels": [],
        },
    ]

    # 候选餐厅：故意让两家很近（陈麻婆/龙抄手都在市中心），验证"选离当前位置最近的"
    restaurants = [
        _restaurant("陈麻婆豆腐", "西玉龙街197号", 104.0700, 30.6680, 65),
        _restaurant("龙抄手", "春熙路南段6号", 104.0720, 30.6600, 40),
        _restaurant("蜀九香火锅", "一环路南三段", 104.0560, 30.6410, 120),
        _restaurant("小谭豆花", "琴台路", 104.0390, 30.6520, 25),
        _restaurant("马旺子川小馆", "大慈寺路", 104.0800, 30.6560, 90),
    ]

    # 三家候选，按"距行程中心"由近到远排；主推 = 第一家（与真实后端的排序规则一致）
    hotels = [
        {**_hotel("宽窄巷子某民宿", 104.0560, 30.6700, "中等"), "distance": "距行程中心约 1.1 公里"},
        {**_hotel("春熙路某酒店", 104.0780, 30.6580, "中等"), "distance": "距行程中心约 1.6 公里"},
        {**_hotel("天府广场某酒店", 104.0650, 30.6570, "中等"), "distance": "距行程中心约 2.0 公里"},
    ]
    for day in days:
        day["hotels"] = hotels
        day["hotel"] = hotels[0]
        day["accommodation"] = hotels[0]["name"]

    # 和真实链路一样：候选池 -> 排程器选餐 -> 时间轴 -> 预算
    router = None
    if use_route:
        from app.config import settings
        from app.tools.amap_route import AmapRouter
        if settings.amap_api_key:
            router = AmapRouter(settings.amap_api_key, "公共交通", "成都")

    used: set = set()
    for day in days:
        result = build_day_schedule(day, day["transportation"],
                                    meal_pool=restaurants, used_names=used,
                                    leg_fn=router.leg if router else None)
        day["items"] = result["items"]
        day["schedule_note"] = result["note"]
        day["meals"] = result["meals"]
        day["route"] = result["route"]
        day["metrics"] = result["metrics"]
        used.update(m["name"] for m in result["meals"])

    data = {
        "city": "成都",
        "start_date": "2026-12-15",
        "end_date": "2026-12-16",
        "days": days,
        "weather_info": [
            {"date": "2026-12-15", "day_weather": "多云", "night_weather": "阴",
             "day_temp": 12, "night_temp": 6, "wind_direction": "北风", "wind_power": "2级"},
            {"date": "2026-12-16", "day_weather": "晴", "night_weather": "多云",
             "day_temp": 14, "night_temp": 5, "wind_direction": "东风", "wind_power": "1级"},
        ],
        "overall_suggestions": "示例数据：这份行程由本地固定样例生成，用来验证时间轴、餐食与预算渲染。",
        "suggestions": [
            "示例建议一：这是占位文本",
            "示例建议二：真实行程由模型生成",
        ],
        "warnings": [
            "示例提示：这些景点没有找到，已跳过：某某不存在的景点（名称可能有误，或不在成都）",
        ],
        "budget": build_budget(days, "中等"),
    }
    return TripPlan(**data)
