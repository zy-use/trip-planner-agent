"""最小 MCP 客户端 - 替代 hello-agents 的 MCPTool

原理只有三条：
1. subprocess 起一个 MCP 服务器进程，走 stdin/stdout
2. 每行一个 JSON-RPC 消息（不是 HTTP，没有 Content-Length）
3. initialize 握手 → notifications/initialized → tools/list 要清单 → tools/call 调用

auto_expand：把一个 MCPTool 展开成 N 个 Tool，名字/描述/参数从 inputSchema 自动生成
"""
import json
import os
import queue
import shutil
import subprocess
import threading
from typing import Any, Dict, List, Optional

from hello_agents.tools import Tool, ToolParameter


class MCPServerProcess:
    """一个 MCP 服务器进程 + 同步 JSON-RPC 客户端"""

    def __init__(self, command: str, args: List[str], env: Optional[Dict[str, str]] = None):
        self.command = command
        self.args = args
        self._id = 0
        self._lock = threading.Lock()
        self._lines: "queue.Queue[tuple]" = queue.Queue()

        full_env = os.environ.copy()
        if env:
            full_env.update(env)

        self.proc = subprocess.Popen(
            self._build_cmd(command, args),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=full_env, text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        threading.Thread(target=self._pump, args=(self.proc.stdout, "OUT"), daemon=True).start()
        threading.Thread(target=self._pump, args=(self.proc.stderr, "ERR"), daemon=True).start()

        self._handshake()

    @staticmethod
    def _build_cmd(command: str, args: List[str]) -> List[str]:
        """Windows 上 npx 实际是 npx.cmd，需经 cmd /c 启动"""
        path = shutil.which(command)
        if path is None:
            raise FileNotFoundError(f"找不到 {command}，请确认已安装 Node.js")
        if path.lower().endswith((".cmd", ".bat")):
            return ["cmd", "/c", path, *args]
        return [path, *args]

    def _pump(self, stream, tag: str):
        for line in stream:
            self._lines.put((tag, line.rstrip()))

    def _send(self, obj: Dict[str, Any]):
        self.proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def _request(self, method: str, params: Optional[Dict] = None, timeout: float = 90) -> Dict:
        with self._lock:
            self._id += 1
            req_id = self._id
            self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
            return self._wait_response(req_id, timeout)

    def _wait_response(self, req_id: int, timeout: float) -> Dict:
        import time
        deadline = time.time() + timeout
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                raise TimeoutError(f"MCP 请求 {req_id} 超时")
            try:
                tag, line = self._lines.get(timeout=remain)
            except queue.Empty:
                raise TimeoutError(f"MCP 请求 {req_id} 超时")
            if tag == "ERR" or not line.strip():
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") != req_id:
                continue
            if "error" in msg:
                raise RuntimeError(f"MCP 错误：{msg['error']}")
            return msg.get("result", {})

    def _handshake(self):
        self._request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "hello-agents-lite", "version": "1.0"},
        })
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})

    def list_tools(self) -> List[Dict]:
        return self._request("tools/list", {}).get("tools", [])

    def call_tool(self, name: str, arguments: Dict[str, Any]) -> str:
        result = self._request("tools/call", {"name": name, "arguments": arguments})
        contents = result.get("content") or []
        texts = [c.get("text", "") for c in contents if c.get("type") == "text"]
        return "\n".join(texts) if texts else json.dumps(result, ensure_ascii=False)[:2000]

    def close(self):
        try:
            self.proc.kill()
        except Exception:
            pass


class MCPRemoteTool(Tool):
    """服务器上的单个工具，映射成 hello-agents 的 Tool"""

    def __init__(self, server: MCPServerProcess, schema: Dict[str, Any]):
        super().__init__(name=schema["name"], description=schema.get("description", ""))
        self._server = server
        self._schema = schema

    def get_parameters(self) -> List[ToolParameter]:
        spec = self._schema.get("inputSchema") or {}
        props = spec.get("properties") or {}
        required = set(spec.get("required") or [])
        return [
            ToolParameter(name=key, type=val.get("type", "string"),
                          description=val.get("description", "") or key,
                          required=key in required)
            for key, val in props.items()
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        return self._server.call_tool(self.name, parameters)


class MCPTool:
    """对外入口：起一个服务器，展开成多个 Tool"""

    def __init__(self, name: str, command: str, args: List[str],
                 env: Optional[Dict[str, str]] = None, auto_expand: bool = True):
        self.name = name
        self.server = MCPServerProcess(command, args, env)
        self.tools = [MCPRemoteTool(self.server, s) for s in self.server.list_tools()] if auto_expand else []

    def get_expanded_tools(self) -> List[Tool]:
        return self.tools

    def close(self):
        self.server.close()
