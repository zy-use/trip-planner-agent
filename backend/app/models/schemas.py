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
import re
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
    confidence: Literal["confirmed", "static", "estimated", "unknown", "conflict"] = Field(
        default="unknown",
        description="confirmed=实时查到 / static=静态挂牌价 / estimated=档位估算 "
                    "/ unknown=未收录 / conflict=两个来源不一致（已按高德，需人工核对）")
    note: str = Field(default="", description="给人看的补充说明")


class Attraction(BaseModel):
    """景点"""
    name: str = Field(..., description="景点名称")
    address: str = Field(..., description="地址")
    location: Location = Field(..., description="经纬度坐标")
    visit_duration: int = Field(..., gt=0, description="建议游览时间(分钟)")
    description: str = Field(..., description="景点描述")
    user_specified: bool = Field(
        default=False, description="是否用户指定的必去景点（界面上要标出来）")
    indoor: bool = Field(
        default=False, description="是否室内景点（按高德 POI 分类推断，雨天排前面）")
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


class DayItem(BaseModel):
    """日程里的一条：几点到几点、在哪、干什么

    这是"行程"和"清单"的区别所在。attractions / meals 回答"有什么"，
    items 回答"什么时候去、路上要多久"——后者由 scheduler 算，
    不是模型写的，所以能对上营业时间，也能拿来做回归测试。
    """
    type: Literal["attraction", "lunch", "dinner", "snack", "travel", "hotel", "break"] = Field(
        ..., description="条目类型：景点/用餐/在途/住宿/休息")
    start: str = Field(..., description="开始时间 HH:MM")
    end: str = Field(..., description="结束时间 HH:MM")
    title: str = Field(default="", description="显示用的标题，如“前往武侯祠”")
    name: str = Field(default="", description="地点名称")
    address: str = Field(default="", description="地址")
    location: Optional[Location] = None
    duration_min: int = Field(default=0, description="时长(分钟)")
    distance_km: Optional[float] = Field(
        default=None, description="这一段的路程(公里)；在途条目才有")
    note: str = Field(default="", description="补充说明，如“09:00 开门，需等待 25 分钟”")


class RouteLeg(BaseModel):
    """一天里的一段路：从哪儿到哪儿、多远、多久

    这是"路线"的最小单位。界面上要画每天的折线、列出每段路程、
    判断"景点是不是排得太散"，都得靠它——所以排程时就顺手记下来，
    而不是等前端从时间轴里反推（反推会丢起点和终点）。
    """
    from_name: str = Field(default="", description="起点名称")
    from_location: Optional[Location] = None
    to_name: str = Field(default="", description="终点名称")
    to_location: Optional[Location] = None
    distance_km: float = Field(default=0, description="直线距离换算的实际路程(公里)")
    minutes: int = Field(default=0, description="这段路花的时间(分钟)")
    path: List[List[float]] = Field(
        default_factory=list,
        description="高德返回的真实道路折线 [[经度,纬度],...]；空表示只有直线估算")
    mode: str = Field(default="", description="出行方式：步行/驾车/公交")
    source: str = Field(
        default="straight",
        description="amap=高德路径规划实测；straight=直线估算")


class DayMetrics(BaseModel):
    """一天的量：走了多远、路上多久、最长一程多远

    max_leg_km 是判断"景点推荐是否合理"最直接的一个数：
    单程超过 10 公里的那种日子，基本就是跑了两个片区。
    """
    distance_km: float = Field(default=0, description="当天总里程(公里)")
    travel_minutes: int = Field(default=0, description="当天在途时间(分钟)")
    visit_minutes: int = Field(default=0, description="当天游览时间(分钟)")
    max_leg_km: float = Field(default=0, description="当天最长的一段路(公里)")
    attractions: int = Field(default=0, description="当天排入的景点数")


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
    items: List[DayItem] = Field(
        default_factory=list, description="按时间排序的日程条目，由 scheduler 生成")
    route: List[RouteLeg] = Field(
        default_factory=list, description="当天逐段路线（含从酒店出发、返回酒店）")
    metrics: Optional[DayMetrics] = Field(
        default=None, description="当天里程/在途/最长一程等汇总")
    schedule_note: str = Field(default="", description="排程依据：里程、在途时长、未安排的原因")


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
    warnings: List[str] = Field(
        default_factory=list,
        description="没能满足或需要提示用户的事项，如“某景点未找到，已跳过”")
    request: Optional["TripPlanRequest"] = Field(
        default=None,
        description="生成这份计划时的原始请求，改动单时复用（城市/交通/预算档位）")


class TripPlanRequest(BaseModel):
    """用户请求 - API 入口的参数"""
    city: str
    start_date: str
    end_date: str
    days: int = Field(..., ge=1, le=30)
    arrival_time: Optional[str] = Field(
        default=None,
        description="第一天到达时间 HH:MM（外地游客常见：中午或下午到）")
    departure_time: Optional[str] = Field(
        default=None,
        description="最后一天返程时间 HH:MM（按提前 2 小时到站/机场倒推）")
    preferences: str = "历史文化"
    budget: str = "中等"
    transportation: str = "公共交通"
    accommodation: str = "经济型酒店"
    must_visit: List[str] = Field(
        default_factory=list,
        description="用户指定的必去景点名称；为空则完全由系统推荐")
    auto_fill: bool = Field(
        default=True,
        description="指定景点不够排满时，是否允许补充推荐（False = 只用用户给的那几个）")

    @field_validator("must_visit", mode="before")
    def split_must_visit(cls, v):
        """允许前端直接传一段文本（逗号/顿号/换行分隔），也允许传数组"""
        if v is None:
            return []
        if isinstance(v, str):
            v = re.split(r"[,，、;；\n\r]+", v)
        names = []
        for item in v:
            name = str(item).strip()
            if name and name not in names:      # 去空、去重
                names.append(name)
        return names[:10]                       # 一次最多 10 个，避免拖垮查询


class ReviseRequest(BaseModel):
    """基于当前方案提意见 —— 一次只改一天，改完只重算那一天"""
    plan: TripPlan = Field(..., description="当前这份行程（原样回传）")
    day_index: int = Field(..., ge=0, description="要调整的是第几天（0 起）")
    instruction: str = Field(..., min_length=1, description="用户意见，如“太赶了，去掉一个”")


class ReviseResponse(BaseModel):
    plan: TripPlan = Field(..., description="调整后的完整行程")
    changes: List[str] = Field(default_factory=list, description="实际做了哪些改动")
    reply: str = Field(default="", description="一句话回应用户")


class QaRequest(BaseModel):
    """知识库问答的入参"""
    question: str = Field(..., min_length=1, description="用户问题")
    city: Optional[str] = Field(default=None, description="限定城市，如 成都")


class QaCitation(BaseModel):
    """答案引用的卡片：让用户能核对答案从哪来"""
    name: str = Field(default="", description="卡片名")
    city: str = Field(default="", description="所属城市或'全国'")
    source: str = Field(default="", description="卡片标注的来源")
    updated: str = Field(default="", description="卡片更新日期")
    score: float = Field(default=0, description="检索得分")


class QaResponse(BaseModel):
    answer: str = Field(default="", description="回答")
    citations: List[QaCitation] = Field(default_factory=list, description="引用的卡片")
    used_knowledge_base: bool = Field(
        default=False, description="false 表示知识库没检索到，回答是固定话术")


# TripPlan.request 用了前向引用（TripPlanRequest 在它后面定义），这里补一次解析
TripPlan.model_rebuild()
