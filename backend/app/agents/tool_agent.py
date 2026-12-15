"""原生 function calling 的 Agent 壳 - 替代 hello-agents 的 SimpleAgent

SimpleAgent 的工具调用靠正则解析 `[TOOL_CALL:name:k1=v1,k2=v2]`，
参数一律按逗号切分。模型若用 `&` 分隔、或值里带逗号，参数就错位，
而且不报错、静默失败（实测把 city 塞进了 keywords）。

原生 function calling 由 API 保证结构：参数是 JSON，字段名和类型都有 schema。
"""
import json
from typing import Any, Dict, List

from openai import OpenAI

from hello_agents.tools import Tool


def _tool_to_schema(tool: Tool) -> Dict[str, Any]:
    props, required = {}, []
    for p in tool.get_parameters():
        type_map = {
            "string": "string", "str": "string",
            "number": "number", "float": "number",
            "integer": "integer", "int": "integer",
            "boolean": "boolean", "bool": "boolean",
            "array": "array", "object": "object",
        }
        props[p.name] = {"type": type_map.get(str(p.type).lower(), "string"),
                         "description": p.description}
        if p.required:
            required.append(p.name)
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": {"type": "object", "properties": props, "required": required},
        },
    }


class ToolCallingAgent:
    """最小 function calling 循环"""

    def __init__(self, name: str, api_key: str, base_url: str, model: str,
                 system_prompt: str, tools: List[Tool] = None,
                 temperature: float = 0.7, max_steps: int = 4):
        self.name = name
        self.model = model
        self.system_prompt = system_prompt
        self.tools: Dict[str, Tool] = {t.name: t for t in (tools or [])}
        self.max_steps = max_steps
        self.temperature = temperature
        self.client = OpenAI(api_key=api_key, base_url=base_url, timeout=120)

    def run(self, user_input: str) -> str:
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_input},
        ]
        schemas = [_tool_to_schema(t) for t in self.tools.values()]

        for _ in range(self.max_steps):
            kwargs: Dict[str, Any] = dict(model=self.model, messages=messages,
                                          temperature=self.temperature)
            if schemas:
                kwargs["tools"] = schemas
                kwargs["tool_choice"] = "auto"

            msg = self.client.chat.completions.create(**kwargs).choices[0].message
            messages.append(msg.model_dump(exclude_none=True))

            if not msg.tool_calls:
                return msg.content or ""

            for call in msg.tool_calls:
                tool = self.tools.get(call.function.name)
                if tool is None:
                    content = f"错误：没有名为 {call.function.name} 的工具"
                else:
                    try:
                        args = json.loads(call.function.arguments or "{}")
                        content = tool.run(args)
                    except Exception as e:
                        content = f"工具执行失败：{type(e).__name__}: {e}"
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": str(content)[:6000]})

        return "（达到最大工具调用轮数，未能得出最终答案）"
