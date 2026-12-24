"""改单动作自检 —— 纯函数，不联网

模型只负责把用户意见翻译成动作，这里验证"动作被执行得对不对"：
  remove / add / swap / pace 四种动作，以及各种失败情况（找不到、已存在、听不懂）。
resolve 用假函数注入，所以不需要高德。
"""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE)

from app.tools.reviser import (                                              # noqa: E402
    apply_day_actions,
    build_interpret_prompt,
    describe_day,
    fallback_description,
    parse_actions,
)

CASES = []

FAKE_DB = {
    "成都博物馆": {
        "name": "成都博物馆", "address": "天府广场西侧",
        "location": {"longitude": 104.0630, "latitude": 30.6570},
        "visit_duration": 90, "description": "用户指定", "indoor": True,
    },
}


def fake_resolve(name):
    return FAKE_DB.get((name or "").strip())


def check(label, passed, detail=""):
    CASES.append((label, passed))
    print(f"  {'OK  ' if passed else 'FAIL'} {label}{('  ' + detail) if detail else ''}")


def new_day():
    return {
        "day_index": 0,
        "date": "2026-12-15",
        "attractions": [
            {"name": "武侯祠", "indoor": False, "visit_duration": 120},
            {"name": "锦里", "indoor": False, "visit_duration": 90},
        ],
        "meals": [{"name": "陈麻婆豆腐"}],
        "schedule_note": "全程约 5 公里",
    }


def main():
    print("\n===== remove =====")
    day = new_day()
    changes, problems = apply_day_actions(day, [{"type": "remove", "name": "锦里"}], fake_resolve)
    check("删掉了", [a["name"] for a in day["attractions"]] == ["武侯祠"])
    check("有改动说明", changes and "锦里" in changes[0], str(changes))
    check("没有副作用问题", problems == [])

    day = new_day()
    changes, problems = apply_day_actions(day, [{"type": "remove", "name": "不存在的地方"}], fake_resolve)
    check("删不存在的：不动数据 + 报原因",
          len(day["attractions"]) == 2 and problems, str(problems))

    print("\n===== add =====")
    day = new_day()
    changes, problems = apply_day_actions(day, [{"type": "add", "name": "成都博物馆"}], fake_resolve)
    check("加上了", any(a["name"] == "成都博物馆" for a in day["attractions"]))
    check("加入的带完整事实（坐标/时长）",
          day["attractions"][-1]["location"]["longitude"] > 0
          and day["attractions"][-1]["visit_duration"] == 90)

    changes, problems = apply_day_actions(day, [{"type": "add", "name": "成都博物馆"}], fake_resolve)
    check("重复添加被挡住", problems and "已经" in problems[0], str(problems))

    changes, problems = apply_day_actions(day, [{"type": "add", "name": "查无此处"}], fake_resolve)
    check("查不到就不硬加，并说明原因",
          all(a["name"] != "查无此处" for a in day["attractions"]) and problems, str(problems))

    print("\n===== swap =====")
    day = new_day()
    changes, problems = apply_day_actions(
        day, [{"type": "swap", "from": "锦里", "to": "成都博物馆"}], fake_resolve)
    names = [a["name"] for a in day["attractions"]]
    check("原位替换（顺序不变）", names == ["武侯祠", "成都博物馆"], str(names))

    day = new_day()
    changes, problems = apply_day_actions(
        day, [{"type": "swap", "from": "锦里", "to": "查无此处"}], fake_resolve)
    check("替换目标查不到 -> 原样保留", [a["name"] for a in day["attractions"]] == ["武侯祠", "锦里"])

    print("\n===== pace =====")
    day = new_day()
    changes, problems = apply_day_actions(day, [{"type": "pace", "value": "relaxed"}], fake_resolve)
    durations = [a["visit_duration"] for a in day["attractions"]]
    check("松一点 = 时长 ×1.25", durations == [150, 113], str(durations))

    day = new_day()
    apply_day_actions(day, [{"type": "pace", "value": "tight"}], fake_resolve)
    check("紧一点 = 时长 ×0.75",
          [a["visit_duration"] for a in day["attractions"]] == [90, 68],
          str([a["visit_duration"] for a in day["attractions"]]))

    changes, problems = apply_day_actions(day, [{"type": "pace", "value": "随便"}], fake_resolve)
    check("听不懂的节奏值 -> 报原因", problems, str(problems))

    print("\n===== 越界/未知动作 =====")
    day = new_day()
    changes, problems = apply_day_actions(day, [{"type": "delete_everything"}], fake_resolve)
    check("未知动作不执行", changes == [] and problems, str(problems))

    print("\n===== 模型输出解析 =====")
    # 回归：提示词里有 JSON 花括号，只要有人给它套 .format() 就会炸 KeyError: "type"
    prompt = build_interpret_prompt("第 1 天，景点：武侯祠", "太赶了，松一点")
    check("提示词能拼出来且保留 JSON 示例",
          '{"type": "remove"' in prompt and "太赶了，松一点" in prompt
          and "第 1 天" in prompt)

    actions, reply, desc = parse_actions(
        '```json\n{"actions":[{"type":"remove","name":"锦里"},'
        '{"type":"nonsense"}],"reply":"好","description":"只逛武侯祠"}\n```')
    check("解析出合法动作", [a["type"] for a in actions] == ["remove"], str(actions))
    check("解析出回复", reply == "好")
    check("解析出当天概述", desc == "只逛武侯祠", desc)
    try:
        parse_actions("我觉得可以改一下")
        check("没有 JSON 时应报错", False)
    except ValueError:
        check("没有 JSON 时抛 ValueError", True)

    print("\n===== 概述兜底（模型没给 description 时） =====")
    day = new_day()
    day["metrics"] = {"distance_km": 8.4}
    text = fallback_description(day)
    check("兜底概述含实际景点和里程",
          "武侯祠" in text and "8.4" in text, text)
    check("没有景点时给明确说明",
          fallback_description({"attractions": []}) == "当天没有安排景点")

    print("\n===== 上下文描述 =====")
    text = describe_day(new_day(), "小雨 18°/12°")
    check("描述了天数/天气/景点/餐厅",
          "第 1 天" in text and "小雨" in text and "武侯祠" in text
          and "陈麻婆豆腐" in text, text.splitlines()[0])

    failed = [label for label, ok in CASES if not ok]
    print("\n结果：" + ("全部通过" if not failed else f"{len(failed)} 项失败：{failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
