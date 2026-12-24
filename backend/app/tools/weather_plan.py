"""天气参与决策 —— 不是提示词里写一句"天气不好优先室内"

原来的做法：天气只拼进提示词，模型心情好就考虑，心情不好就写"雨天备伞"。
结果是雨天照样给你排一堆户外景点，提示词约束等于没有。

这里换成机械规则：
  1. 把当天天气归成三类因子：雨雪 / 高温 / 低温；
  2. 景点按高德 POI type 标 indoor（博物馆/美术馆/商场…）或户外；
  3. 雨雪天：室内景点排前面，户外景点排后面，并给出"带伞/改期"提示；
  4. 高温天：提示正午避开户外。

只做"排序 + 提示"，不做"删景点"——删不删由用户决定，
但用户得先知道这天天气和他的安排冲突。
"""
from typing import Dict, List, Optional

RAIN_WORDS = ("雨", "雷", "雪", "冰雹", "阵雨", "暴雨", "大雪")
HEAT_C = 33
COLD_C = 0

# 高德 type 是分号分隔的多级分类，命中任一关键词即算
INDOOR_WORDS = (
    "博物馆", "展览馆", "美术馆", "科技馆", "图书馆", "纪念馆", "陈列馆",
    "剧院", "剧场", "影剧院", "音乐厅", "水族馆", "海洋馆", "文化馆",
    "购物中心", "商场", "百货", "寺庙",  # 寺庙多为室内殿宇，雨天可去
)
OUTDOOR_WORDS = (
    "公园", "风景名胜", "广场", "山", "湖", "江", "河", "古镇", "步行街",
    "植物园", "动物园", "游乐场", "长城", "遗址", "滑雪场", "海滩",
)


def is_indoor(poi_type: Optional[str]) -> bool:
    """按高德 POI 分类判断是否室内；判断不出来按户外处理（宁可提示带伞）"""
    text = str(poi_type or "")
    if any(k in text for k in INDOOR_WORDS):
        return True
    if any(k in text for k in OUTDOOR_WORDS):
        return False
    return False


def day_factor(weather: Optional[Dict]) -> Optional[Dict]:
    """一条 WeatherInfo -> 决策因子；没有天气数据返回 None"""
    if not weather:
        return None
    text = f"{(weather or {}).get('day_weather') or ''}{(weather or {}).get('night_weather') or ''}"
    day_temp = int((weather or {}).get("day_temp") or 0)
    night_temp = int((weather or {}).get("night_temp") or 0)
    return {
        "rainy": any(k in text for k in RAIN_WORDS),
        "hot": day_temp >= HEAT_C,
        "cold": night_temp <= COLD_C,
        "day_temp": day_temp,
        "night_temp": night_temp,
        "text": f"{(weather or {}).get('day_weather') or '—'}/"
                f"{(weather or {}).get('night_weather') or '—'} "
                f"{day_temp}°/{night_temp}°",
    }


def weather_by_date(weather_info: List[Dict]) -> Dict[str, Dict]:
    """把顶层 weather_info 转成 {日期: 天气}，方便按天查"""
    return {str(w.get("date") or ""): w for w in (weather_info or [])}


def order_by_weather(attractions: List[Dict], factor: Optional[Dict]) -> List[Dict]:
    """雨雪天把室内排前面；其余情况不动（顺序交给最近邻排程）"""
    if not factor or not factor.get("rainy"):
        return list(attractions or [])
    indoor = [a for a in attractions or [] if a.get("indoor")]
    outdoor = [a for a in attractions or [] if not a.get("indoor")]
    return indoor + outdoor


def day_warnings(day: Dict, factor: Optional[Dict]) -> List[str]:
    """天气和当天安排冲突时的提示（不替用户删景点）"""
    if not factor:
        return []
    day_no = int(day.get("day_index", 0)) + 1
    out: List[str] = []
    outdoor = [a.get("name") for a in day.get("attractions", []) if not a.get("indoor")]
    if factor["rainy"] and outdoor:
        out.append(
            f"第 {day_no} 天有雨雪，当天户外景点（{'、'.join(outdoor)}）建议备伞或改期")
    if factor["hot"]:
        out.append(
            f"第 {day_no} 天最高 {factor['day_temp']}°，正午尽量待在室内，户外景点放到早晚")
    if factor["cold"]:
        out.append(f"第 {day_no} 天夜间 {factor['night_temp']}°，注意保暖")
    return out
