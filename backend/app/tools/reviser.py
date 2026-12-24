"""按天改单 —— 用户提意见，模型翻译成动作，代码执行动作

为什么这么分工：
  让模型"重写一整天的行程"很容易，但它会顺手编地址、编开放时间、编门票——
  我们辛苦建立的事实层就白做了。所以这里把权限切死：
    模型只能输出一组**动作**（加一个点、去一个点、换一个点、松/紧一点），
    动作由代码执行，新增景点照样走高德解析，排程照样走 scheduler。

也就是说：模型负责"听懂人话"，代码负责"改对数据结构"。

动作类型（MVP 四种，够覆盖最常见的意见）：
  {"type": "remove", "name": "杜甫草堂"}                 去掉一个景点
  {"type": "add",    "name": "成都博物馆"}               加一个景点（高德解析）
  {"type": "swap",   "from": "杜甫草堂", "to": "成都博物馆"}  换一个
  {"type": "pace",   "value": "relaxed" | "tight"}       松一点 / 紧一点
"""
from typing import Callable, Dict, List, Optional, Tuple

ACTION_TYPES = ("remove", "add", "swap", "pace")

PACE_FACTOR = {"relaxed": 1.25, "tight": 0.75}
PACE_LABEL = {"relaxed": "松一点", "tight": "紧一点"}


def _find(attractions: List[Dict], name: str) -> Optional[Dict]:
    """按名字找景点：先精确，再包含（模型常把"武侯祠博物馆"写成"武侯祠"）"""
    target = (name or "").strip()
    if not target:
        return None
    for a in attractions or []:
        if (a.get("name") or "").strip() == target:
            return a
    for a in attractions or []:
        current = (a.get("name") or "").strip()
        if current and (target in current or current in target):
            return a
    return None


def apply_day_actions(day: Dict,
                      actions: List[Dict],
                      resolve: Callable[[str], Optional[Dict]]) -> Tuple[List[str], List[str]]:
    """执行动作，返回 (改动说明, 没做成的原因)

    resolve(name) 负责把地名换成景点事实（走 agent 的 _resolve_must_visit）；
    测试里可以注入一个假函数，所以这个函数本身不联网。
    """
    changes: List[str] = []
    problems: List[str] = []
    attractions = day.setdefault("attractions", [])

    for action in actions or []:
        kind = (action or {}).get("type")

        if kind == "remove":
            target = _find(attractions, action.get("name") or "")
            if target is None:
                problems.append(f"没找到要删除的景点「{action.get('name')}」")
                continue
            attractions.remove(target)
            changes.append(f"移除 {target.get('name')}")

        elif kind == "add":
            name = (action.get("name") or "").strip()
            if not name:
                problems.append("没有指定要添加的景点名")
                continue
            if _find(attractions, name):
                problems.append(f"{name} 已经在当天行程里了")
                continue
            fact = resolve(name)
            if not fact:
                problems.append(f"高德没有找到「{name}」，没有添加（换个更准确的名字试试）")
                continue
            attractions.append(fact)
            changes.append(f"加入 {fact.get('name') or name}")

        elif kind == "swap":
            old = _find(attractions, action.get("from") or "")
            name = (action.get("to") or "").strip()
            if old is None:
                problems.append(f"没找到要替换的景点「{action.get('from')}」")
                continue
            fact = resolve(name)
            if not fact:
                problems.append(f"高德没有找到「{name}」，没有替换")
                continue
            attractions[attractions.index(old)] = fact
            changes.append(f"{old.get('name')} → {fact.get('name') or name}")

        elif kind == "pace":
            value = (action.get("value") or "").strip()
            factor = PACE_FACTOR.get(value)
            if factor is None:
                problems.append(f"没听懂节奏要求「{value}」")
                continue
            for a in attractions:
                base = int(a.get("visit_duration") or 90)
                # 用"四舍五入到个位"而不是 round()：round(112.5) 会得到 112（银行家舍入），
                # 对时长来说反直觉，也容易让用户觉得"我说松一点，怎么反而短了"
                a["visit_duration"] = max(30, int(base * factor + 0.5))
            changes.append(f"{PACE_LABEL[value]}：各景点游览时长 "
                           f"×{factor:g}（排不下的点会被排程跳过）")

        else:
            problems.append(f"不支持的操作「{kind}」")

    return changes, problems


def describe_day(day: Dict, weather_text: str = "") -> str:
    """把当天现状整理成模型能读的一段话（只给事实，不给结论）"""
    lines = [f"第 {int(day.get('day_index', 0)) + 1} 天（{day.get('date', '')}）"
             + (f"，天气 {weather_text}" if weather_text else "")]
    if day.get("description"):
        lines.append(f"当前描述：{day['description']}")
    lines.append("当前景点：")
    for a in day.get("attractions", []) or []:
        tag = "室内" if a.get("indoor") else "户外"
        lines.append(
            f"- {a.get('name')}｜{tag}｜建议 {a.get('visit_duration')} 分钟"
            f"｜开放 {a.get('open_time') or '未知'}"
            f"｜评分 {a.get('rating') if a.get('rating') is not None else '未收录'}")
    if not day.get("attractions"):
        lines.append("- （空）")
    meals = [m.get("name") for m in day.get("meals", []) or []]
    if meals:
        lines.append("当天餐厅：" + "、".join(n for n in meals if n))
    schedule = day.get("schedule_note")
    if schedule:
        lines.append(f"当天排程：{schedule}")
    return "\n".join(lines)


# 注意：这段文本里有 JSON 示例（花括号），**绝不能用 str.format() 去填占位符**，
# 否则 format 会把 {"type": ...} 当成字段名，直接抛 KeyError: "type"。
# 所以这里用字符串拼接（build_interpret_prompt），不用 format/f-string。
INTERPRET_RULES = """你是行程修改助手。用户对某一天的安排不满意，你要把他的话翻译成**动作**。

只能使用这四种动作，不要发明别的：
1. {"type": "remove", "name": "景点名"}          从当天去掉一个景点
2. {"type": "add", "name": "景点名"}             给当天加一个景点
3. {"type": "swap", "from": "旧景点", "to": "新景点"}  换掉一个
4. {"type": "pace", "value": "relaxed"}          松一点（relaxed）或紧一点（tight）

硬性要求：
- 最多 3 个动作；不要为了让用户满意就编地名，用户没提到的新景点名必须是真实存在的地名。
- remove/swap 里的旧景点名必须来自下面的"当前景点"。
- 只输出 JSON，不要解释：{"actions": [...], "reply": "一句话说明你改了什么", "description": "改动后这一天的一句话概述"}
- description 会直接显示在页面的当天卡片上：不超过 40 字，必须提到改完之后实际会去哪几个地方，
  不要写"原计划""调整后"这类元信息，就像重新写一句行程概述。
- 如果用户的意见不涉及改景点（比如只是问"这天几点开始"），actions 返回空数组，reply 里回答他。
"""


def build_interpret_prompt(context: str, instruction: str) -> str:
    """拼改单提示词（不用 format，避免 JSON 花括号被当成占位符）"""
    return (f"{INTERPRET_RULES}\n"
            f"当前行程信息：\n{context}\n\n"
            f"用户意见：{instruction}\n")


def parse_actions(text: str) -> Tuple[List[Dict], str, str]:
    """从模型输出里取 (actions, reply, description)；取不到就抛 ValueError 让上层报错"""
    import json
    import re

    cleaned = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.MULTILINE).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"模型没有输出 JSON：{text[:200]}")
    data = json.loads(cleaned[start:end + 1])
    actions = [a for a in (data.get("actions") or []) if isinstance(a, dict)
               and (a.get("type") in ACTION_TYPES)]
    return actions[:3], str(data.get("reply") or ""), str(data.get("description") or "").strip()


def fallback_description(day: Dict) -> str:
    """模型没给概述时的兜底：用实际景点拼一句，保证卡片标题跟着内容走

    宁可写得朴素，也不能让卡片还挂着"上午武侯祠、下午草堂"而实际已经换了点。
    """
    names = [a.get("name") for a in day.get("attractions", []) or [] if a.get("name")]
    km = (day.get("metrics") or {}).get("distance_km")
    if not names:
        return "当天没有安排景点"
    head = "、".join(names[:3])
    tail = f" 等 {len(names)} 个景点" if len(names) > 3 else ""
    distance = f"，全程约 {km} 公里" if km else ""
    return f"{head}{tail}{distance}"
