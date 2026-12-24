"""天气决策自检 —— 纯函数，不联网

要验证的：
  1. 天气文案归类：雨雪 / 高温 / 低温；
  2. POI 分类 -> 室内/户外；
  3. 雨雪天排序：室内提到前面；
  4. 冲突提示：雨天有户外景点、高温天都要说话；
  5. 没有天气数据时不崩、不误报。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.tools.weather_plan import (                 # noqa: E402
    day_factor,
    day_warnings,
    is_indoor,
    order_by_weather,
    weather_by_date,
)

CASES = []


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def main():
    print("\n===== 天气归类 =====")
    rainy = day_factor({"day_weather": "小雨", "night_weather": "阴",
                        "day_temp": 18, "night_temp": 12})
    check("小雨 -> rainy", rainy["rainy"] is True)
    check("温度原样带出", rainy["day_temp"] == 18 and rainy["night_temp"] == 12)
    check("文案拼得出来", "/" in rainy["text"], rainy["text"])

    hot = day_factor({"day_weather": "晴", "night_weather": "晴",
                      "day_temp": 36, "night_temp": 26})
    check("36° -> hot", hot["hot"] is True and hot["rainy"] is False)

    cold = day_factor({"day_weather": "晴", "night_weather": "晴",
                       "day_temp": 5, "night_temp": -3})
    check("-3° -> cold", cold["cold"] is True)

    check("没有天气数据返回 None", day_factor(None) is None)

    print("\n===== 室内/户外分类 =====")
    check("博物馆是室内", is_indoor("科教文化服务;博物馆") is True)
    check("公园是户外", is_indoor("风景名胜;公园") is False)
    check("风景名胜是户外", is_indoor("风景名胜;风景名胜") is False)
    check("认不出来按户外（宁可提示带伞）", is_indoor("") is False)
    check("商场是室内", is_indoor("购物服务;购物中心") is True)

    print("\n===== 雨天排序 =====")
    spots = [
        {"name": "锦里", "indoor": False},
        {"name": "成都博物馆", "indoor": True},
        {"name": "宽窄巷子", "indoor": False},
        {"name": "四川美术馆", "indoor": True},
    ]
    ordered = order_by_weather(spots, rainy)
    names = [s["name"] for s in ordered]
    check("室内全部排到户外前面",
          names.index("成都博物馆") < names.index("锦里")
          and names.index("四川美术馆") < names.index("宽窄巷子"), str(names))
    check("晴天不改顺序", [s["name"] for s in order_by_weather(spots, hot)] ==
          [s["name"] for s in spots])

    print("\n===== 冲突提示 =====")
    day = {"day_index": 1, "date": "2026-12-16",
           "attractions": [{"name": "锦里", "indoor": False},
                           {"name": "成都博物馆", "indoor": True}]}
    warns = day_warnings(day, rainy)
    check("雨天提示点名户外景点", any("锦里" in w and "雨" in w for w in warns), str(warns))
    check("提示里带第几天", any("第 2 天" in w for w in warns), str(warns))
    check("晴天不报雨天提示", not any("雨" in w for w in day_warnings(day, hot)))
    check("高温天有正午提示", any("正午" in w for w in day_warnings(day, hot)))
    check("没有天气就不提示", day_warnings(day, None) == [])

    print("\n===== 日期索引 =====")
    m = weather_by_date([{"date": "2026-12-15", "day_weather": "晴"},
                         {"date": "2026-12-16", "day_weather": "雨"}])
    check("按日期能取到", m["2026-12-16"]["day_weather"] == "雨")
    check("空列表不崩", weather_by_date([]) == {})

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
