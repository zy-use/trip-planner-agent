"""数据模型 - 对应教材 13.2 节
设计原则：自底向上。先定最小单位，再逐层组合。
Location（经纬度）
   ├─ Attraction（景点）
   ├─ Meal（餐饮）
   ├─ Hotel（酒店）
   └─ Budget（预算）
        │
   WeatherInfo（天气，带温度解析器）
        │
   DayPlan（一天的行程）
        │
   TripPlan（整个计划）
        │
   TripPlanRequest（用户请求）

数据可信原则：查不到的字段一律为 None，不用 0 或猜测值填充。
0 表示"确实免费"，None 表示"未获取"。
"""
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


class Location(BaseModel):
    """经纬度坐标"""
    longitude: float = Field(..., ge=-180, le=180, description="经度")
    latitude: float = Field(..., ge=-90, le=90, description="纬度")


class PriceQuote(BaseModel):
    """一条价格：数值 + 口径 + 来源 + 可信度

    为什么不用 int：一个裸数字回答不了"这钱哪来的、可不可信"。
    门票查不到、房价是估的、餐饮是实测的——三者放进同一个 int 就没法区分。
    """
    value: Optional[float] = Field(default=None, description="单一价格(人均/挂牌价)")
    min_value: Optional[float] = Field(default=None, description="区间下限")
    max_value: Optional[float] = Field(default=None, description="区间上限")
    basis: str = Field(default="", description="口径：人均/挂牌价/商圈参考价")
    source: str = Field(default="", description="来源标识，如 amap.poi.cost")
    confidence: Literal["confirmed", "static", "estimated", "unknown"] = Field(
        default="unknown",
        description="confirmed=实时查到 / static=静态挂牌价 / estimated=档位估算 / unknown=未收录")
    note: str = Field(default="", description="给人看的补充说明")


class Attraction(BaseModel):
    """景点"""
    name: str = Field(..., description="景点名称")
    address: str = Field(..., description="地址")
    location: Location = Field(..., description="经纬度坐标")
    visit_duration: int = Field(..., gt=0, description="建议游览时间(分钟)")
    description: str = Field(..., description="景点描述")
    category: Optional[str] = Field(default="景点", description="类别")
    rating: Optional[float] = Field(default=None, ge=0, le=5, description="高德评分")
    image_url: Optional[str] = Field(default=None, description="图片URL")
    open_time: Optional[str] = Field(default=None, description="开放时间，已规整为 HH:MM-HH:MM 或“全天开放”")
    open_time_note: Optional[str] = Field(default=None, description="开放时间的补充说明（如旺季/商户时间）")
    ticket_price: Optional[int] = Field(
        default=None, ge=0, description="门票价格(元)；None 表示高德未收录，不是免费")
    ticket: Optional[PriceQuote] = Field(
        default=None, description="门票的价格对象(含口径与可信度)；高德不提供票价，通常为 unknown")


class Meal(BaseModel):
    """餐饮"""
    type: str = Field(..., description="breakfast/lunch/dinner/snack")
    name: str = Field(..., description="餐饮名称")
    address: Optional[str] = None
    location: Optional[Location] = None
    description: Optional[str] = None
    rating: Optional[float] = Field(default=None, ge=0, le=5, description="高德评分")
    distance: str = Field(default="", description="距当日景点的直线距离说明")
    estimated_cost: Optional[int] = Field(
        default=None, description="人均消费(元)，来自高德 POI；None 表示未收录")
    price: Optional[PriceQuote] = Field(
        default=None, description="人均的价格对象(来源=amap.poi.cost，通常 confirmed)")


class Hotel(BaseModel):
    """酒店"""
    name: str = Field(..., description="酒店名称")
    address: str = ""
    location: Optional[Location] = None
    price_range: str = Field(default="", description="价格区间；高德未收录则为空")
    rating: str = ""
    distance: str = Field(default="", description="距当天景点的直线距离说明")
    business_area: str = Field(default="", description="所在商圈")
    type: str = ""
    estimated_cost: Optional[int] = Field(
        default=None, description="房价(元/晚)；高德未收录则为 None")
    price: Optional[PriceQuote] = Field(
        default=None, description="房价的价格对象(档位估算区间，非实时报价)")


class BudgetLine(BaseModel):
    """预算的一行：一项支出 + 它的算法依据 + 可信度

    分成 confirmed / estimated 两档，是为了让"已确认支出"和"预估支出"
    在界面上物理分开——混在一起给一个总数，正是"不合理"的来源。
    """
    item: str = Field(..., description="项目名：餐饮/门票/住宿/市内交通")
    min_value: float = Field(default=0, description="该项下限(元)")
    max_value: float = Field(default=0, description="该项上限(元)")
    basis: str = Field(default="", description="怎么算出来的，如 9 餐 × 高德人均")
    confidence: Literal["confirmed", "estimated", "unknown"] = Field(
        default="estimated", description="confirmed=已查证 / estimated=档位估算 / unknown=无数据")


class Budget(BaseModel):
    """预算：已确认支出 与 预估支出 分开列，并给出覆盖率"""
    lines: List[BudgetLine] = Field(default_factory=list, description="逐项明细")
    confirmed_total: float = Field(default=0, description="已确认支出合计(元)")
    estimated_min: float = Field(default=0, description="含估算的总下限(元)")
    estimated_max: float = Field(default=0, description="含估算的总上限(元)")
    coverage: str = Field(default="", description="覆盖率说明：哪几项是查到的、哪几项是估的")
    note: str = Field(default="", description="口径说明")


class WeatherInfo(BaseModel):
    """天气 - 注意温度解析器，高德返回的是 "16°C" 这种字符串"""
    date: str
    day_weather: str
    night_weather: str
    day_temp: int
    night_temp: int
    wind_direction: str
    wind_power: str

    @field_validator("day_temp", "night_temp", mode="before")
    def parse_temperature(cls, v):
        """把 "16°C" / "16℃" / "16°" 统一转成 16"""
        if isinstance(v, str):
            v = v.replace("°C", "").replace("℃", "").replace("°", "").strip()
            try:
                return int(v)
            except ValueError:
                return 0
        return v


class DayPlan(BaseModel):
    """单日行程"""
    date: str = Field(..., description="日期")
    day_index: int = Field(..., description="第几天(从0开始)")
    description: str = Field(..., description="当日行程描述")
    transportation: str = Field(..., description="交通方式")
    accommodation: str = Field(..., description="住宿安排")
    hotel: Optional[Hotel] = None
    hotels: List[Hotel] = Field(default_factory=list, description="当天住宿候选，第一个为推荐")
    attractions: List[Attraction] = Field(default_factory=list)
    meals: List[Meal] = Field(default_factory=list)


class TripPlan(BaseModel):
    """完整旅行计划 - 顶层输出"""
    city: str
    start_date: str
    end_date: str
    days: List[DayPlan] = Field(default_factory=list)
    weather_info: List[WeatherInfo] = Field(default_factory=list)
    overall_suggestions: str = Field(default="", description="一句话总结")
    suggestions: List[str] = Field(default_factory=list, description="分条建议")
    budget: Optional[Budget] = None


class TripPlanRequest(BaseModel):
    """用户请求 - API 入口的参数"""
    city: str
    start_date: str
    end_date: str
    days: int = Field(..., ge=1, le=30)
    preferences: str = "历史文化"
    budget: str = "中等"
    transportation: str = "公共交通"
    accommodation: str = "经济型酒店"