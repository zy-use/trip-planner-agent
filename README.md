# 智能旅行助手 · LLM Agent 全栈项目

输入一句自然语言出行需求，输出多日行程：**景点（含实拍图/评分/门票/开放时间）+ 周边住宿 + 周边餐饮 + 预算区间**，可一键导出 PDF。

后端 FastAPI，前端 Vue3，工具调用走**高德地图 MCP**（12 个地图工具）。

> 项目起点是 Datawhale《Hello-Agents》第十三章的教程骨架，本仓库在此之上做了完整的工程化改造，改造清单见文末。

---

## 功能

| 能力 | 实现 |
|---|---|
| 需求解析 | LLM 输出结构化 `TripRequest`（城市/日期/人数/偏好/预算档） |
| 行程编排 | LLM 按「地理就近 + 天气 + 偏好」编排每日景点，禁止虚构坐标 |
| 景点回填 | 逐个 `maps_search_detail` 二次校验坐标/评分/营业时间/照片，**代码覆盖模型输出** |
| 住宿推荐 | 以当天景点质心为圆心，2→4→8 km 半径递进 + haversine 排序 + POI 类型过滤 |
| 餐饮推荐 | 同一套地理逻辑（1.5→3→6 km 递进），标注每家的实际距离与人均 |
| 费用预估 | `PriceQuote` 三态可信度 + 覆盖率，区分「已确认支出」与「档位估算」 |
| 前端展示 | 每日卡片（景点列表 ∥ 高德地图双列）、住宿/餐饮参考、费用卡、导出 PDF |

## 架构

```
frontend (Vue3 + TS + Vite, 5173)
   │  axios POST /api/trip/plan
   ▼
FastAPI (api/main.py → routes/trip.py, 8000)
   │
   ├─ agents/trip_planner.py   行程规划主流程（单例，进程内常驻）
   │    ├─ agents/prompts.py        所有提示词（唯一来源）
   │    ├─ agents/tool_agent.py     ToolCallingAgent：把内部工具转成 LLM 可调用的 function schema
   │    └─ tools/price_provider.py  价格解析与预算聚合
   │
   └─ tools/mcp_tool.py   自研 MCP 客户端（JSON-RPC over stdio）
        │
        ▼  npx -y @amap/amap-maps-mcp-server
      高德 MCP Server（12 个工具）
```

**关键分工**：模型只负责「编排」（哪几天去哪、怎么排顺序）；所有事实数据（坐标、评分、营业时间、人均消费）由代码通过详情接口回填并覆盖模型输出。模型不提供事实，只提供结构。

## 技术栈

- 后端：Python 3.11 / FastAPI / Pydantic v2 / uvicorn
- 前端：Vue 3.5 / TypeScript / Vite / vue-router / axios
- 模型：任意 OpenAI 兼容接口（默认阿里云百炼）
- 工具：高德地图 MCP Server（Node 20+，通过 `npx` 拉起子进程）

## 快速开始

### 1. 后端

```bash
cd backend
pip install -r requirements.txt

# 复制配置模板，填入自己的 Key
cp .env.example .env
```

`.env` 需要三类 Key：

| 变量 | 用途 | 去哪申请 |
|---|---|---|
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | 大模型（OpenAI 兼容） | 阿里云百炼等 |
| `AMAP_API_KEY` | 后端 MCP 调用高德 **Web 服务** API | 高德开放平台 → Web服务 |
| `AMAP_JS_KEY` + `AMAP_JS_SECURITY_CODE` | 前端地图显示（**与上面不是同一个 Key**） | 高德开放平台 → Web端(JS API) |

```bash
python -m uvicorn app.api.main:app
# 存活性检查：http://127.0.0.1:8000/health  →  {"status":"ok"}
# 接口文档：  http://127.0.0.1:8000/docs
```

> Windows 上**不要加 `--reload`**。重载不会等待 shutdown 钩子，会留下孤儿的 node 子进程，导致 MCP 管道失效、请求挂起到超时。

### 2. 前端

```bash
cd frontend
npm install
# 新建 .env.local，写入 VITE_AMAP_JS_KEY / VITE_AMAP_JS_SECURITY_CODE
npm run dev
# 打开 http://localhost:5173
```

`8000` 只提供接口，直接访问根路径返回 404 是正常的；页面在 `5173`。

## 目录结构

```
backend/
  app/
    config.py              配置读取（__file__ 推导路径 + lru_cache）
    models/schemas.py       全部 Pydantic 模型（请求/响应/价格/预算）
    agents/
      prompts.py            四段提示词，唯一来源
      tool_agent.py         ToolCallingAgent + 工具 schema 转换
      trip_planner.py       主流程：解析 → 编排 → 回填 → 预算
    tools/
      mcp_tool.py           MCP 客户端（JSON-RPC / 子进程 / 请求 id 配对）
      price_provider.py     价格解析、四类报价、预算聚合
    api/
      main.py               应用装配、CORS、生命周期
      routes/trip.py        业务路由 POST /api/trip/plan
  requirements.txt
frontend/
  src/
    views/Home.vue          输入页（表单 → store → 跳转）
    views/Result.vue        输出页（行程 + 地图 + 费用 + 导出）
    components/AmapContainer.vue   高德 JS SDK 容器（动态注入脚本）
    types/index.ts          与后端 schemas 一一对应的 TS 类型
    services/api.ts         唯一的 HTTP 出口
    store.ts               跨页传参（reactive）
    router/index.ts         两条路由
docs/项目拆解.md            逐层拆解文档（含数据流、接口真相表、排查表）
```

## 两个值得说的工程点

**1. 自研 MCP 客户端（`tools/mcp_tool.py`）**

所用 Agent 框架不提供 MCP 支持，因此自行实现了：stdin/stdout 管道管理、换行分隔的 JSON-RPC 报文收发、请求 id 配对与超时、`initialize → notifications/initialized → tools/list → tools/call` 四步握手、工具 schema 到 function-calling 格式的适配。目前稳定接入高德全部 12 个工具。

**2. 数据可信度分层（`PriceQuote`）**

价格字段统一为 `{value, min, max, basis, source, confidence, note}`，`confidence` 取 `confirmed / static / estimated / unknown`：

- `confirmed`：接口返回的真实值（餐厅人均 `cost`）
- `static`：档位估算（住宿/交通）
- `estimated`：有多源但不确定（门票）
- `unknown`：接口没收录，界面显式写「未收录」而不是显示 0

用 `null` 与 `0` 区分「未收录」和「确认免费」，前端三态对齐展示，避免把「不知道」伪装成「0 元」。

## 已知限制

- **门票**：高德不返回景点票价，`unknown` 是当前边界。要真值需接第三方景点 API。
- **房价**：实时报价只有 OTA 联盟接口，个人无法申请；当前为档位估算。
- **餐饮人均**：来自商户自报的 `cost`，是「人均消费」而非「一餐报价」，且存在选店偏差，仅作量级参考。
- **预算无人数/早餐**：一顿三餐按单人累计，早餐未单列。
- 餐饮与住宿候选数量有限（住宿 5 / 餐饮 3 家）。

## 与教材版本的差异

主要是踩坑后的替换，不是重构教材：

| 教材做法 | 本项目 | 原因 |
|---|---|---|
| `@sugarforever/amap-mcp-server` | `@amap/amap-maps-mcp-server` | 前者 npm 已 404 |
| 框架自带 `MCPTool` | 自研 `mcp_tool.py` | 框架版本无此类 |
| 框架内置 Agent | 自研 `ToolCallingAgent` | 多参数工具调用时参数静默错位 |
| 关键词搜全城酒店 | 景点质心 + 半径递进 | 全城搜会返回 12–30 km 外郊区 |
| 全城搜"美食" | 景点周边搜 | 结果落在 10 km 外的高新区 |
| `cost[0]` 取人均 | `parse_cost()` 正则解析 | `cost` 是字符串，`cost[0]` 拿到首字符（140 → "1"） |
| `html2canvas` 导出 | `window.print()` + `@media print` | 高德是 Canvas 渲染，截不全 |
| `router.push({state})` | `reactive` store | Vue Router 4/5 不支持 `state` |

## 出处

骨架来自 Datawhale [Hello-Agents](https://github.com/datawhalechina/hello-agents) 第十三章「智能旅行助手」。