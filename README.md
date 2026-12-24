# 智能旅行助手 · LLM Agent 全栈项目

输入城市、日期、偏好，输出一份**能照着走的行程**：每天几点去哪、怎么走、门票多少、几点关门、下雨怎么办、到哪儿吃什么。

后端 FastAPI，前端 Vue3，事实数据来自**高德地图 MCP**，玩法与门票规则来自**本地知识库**。

> 起点是 Datawhale《Hello-Agents》第十三章的教程骨架，本仓库在此之上做了完整的工程化改造，差异见文末。

---

## 当前能力

| 能力 | 实现方式 |
|---|---|
| 选点 | 推荐模式**只从知识库挑**（109 个成都热门景点，评分 4.0–4.8）；用户点名景点时走高德外部检索 |
| 行程编排 | 模型只负责「挑哪些点、写文案」，不产出任何事实字段 |
| 片区聚类 | 按坐标分片，**一天只玩一个片区**；片区少于天数时均分景点（10 个点 2 天 → 5/5） |
| 时间轴 | 纯算术排程：开工时间、通勤时长、营业时间、用餐时段、空档 |
| 真实路线 | 高德路径规划（步行/驾车/公交），地图折线是真实道路，不是两点直线 |
| 到达/返程 | 填了到达时间就按「+90 分钟进城」压缩第一天；返程按「提前 2 小时到站」收尾 |
| 天气决策 | 雨雪天把室内景点排前面并提示；高温天提示避开正午 |
| 餐饮 | 高德周边搜（3km 内、按预算档位），**按当时所在位置**选最近的一家，跨天去重 |
| 住宿 | 按片区分段：同一片区连住，换片区才换酒店 |
| 门票/开放时间 | **高德优先 + 知识库补缺 + 冲突标记**（见「数据可信」） |
| 预算 | 门票/餐饮用真值，住宿/交通按档位估算，已确认与预估分开列 |
| 知识库问答 | `POST /api/qa/ask`：BM25 检索本地卡片 → 模型只用卡片内容作答 → 返回引用 |
| 按天改单 | `POST /api/trip/revise`：模型把意见翻译成动作，代码执行，只重算那一天 |
| 前端 | 总览地图（多天多色+编号）+ 每日卡片 + 当天弹窗（时间轴/路线/景点/美食/住宿）+ 问答入口 |

## 架构

```
frontend (Vue3 + TS + Vite, 5173)
   │  POST /api/trip/plan · /api/trip/revise · /api/qa/ask
   ▼
FastAPI (api/main.py, 8000)
   │
   ├── routes/trip.py    plan / revise / demo
   ├── routes/qa.py      知识库问答
   │
   ├── agents/trip_planner.py      主流程：候选 → 规划 → 回填 → 聚类 → 排程 → 预算
   │     ├── prompts.py            四段提示词（唯一来源）
   │     ├── tool_agent.py         ToolCallingAgent（原生 function calling）
   │     └── reviser / weather_plan / geo_plan / facts / price_provider / scheduler
   │
   ├── rag/               知识库：卡片解析、BM25、检索、问答、生成与维护脚本
   │
   └── tools/mcp_tool.py  自研 MCP 客户端（JSON-RPC over stdio）
         │  npx -y @amap/amap-maps-mcp-server
         ▼
       高德 MCP Server（12 个工具）
```

**关键分工**：模型不产出事实。坐标、评分、营业时间、门票、路线全部由工具回填；
模型只决定「去哪几个、怎么分组、写什么文案」。

## 技术栈

- 后端：Python 3.11 / FastAPI / Pydantic v2 / uvicorn
- 前端：Vue 3.5 / TypeScript / Vite / vue-router / axios
- 模型：任意 OpenAI 兼容接口（默认阿里云百炼）
- 工具：高德地图 MCP（Node 20+，`npx` 拉子进程）+ 高德 Web 服务（路径规划/POI 搜索）
- 知识库：Markdown 卡片 + BM25（零依赖，无向量库）

## 快速开始

### 1. 后端

```bash
cd backend
pip install -r requirements.txt

cp .env.example .env          # 填入自己的 Key
```

| 变量 | 用途 |
|---|---|
| `LLM_API_KEY` / `LLM_BASE_URL` / `LLM_MODEL` | 大模型（OpenAI 兼容） |
| `AMAP_API_KEY` | 后端：MCP 与 Web 服务（POI/路径规划） |
| `AMAP_JS_KEY` + `AMAP_JS_SECURITY_CODE` | 前端地图（**与上面不是同一个 Key**） |
| `UNSPLASH_ACCESS_KEY` | 可选，景点配图 |

```bash
python -m uvicorn app.api.main:app --port 8000
# 存活检查：http://127.0.0.1:8000/health
# 接口文档：http://127.0.0.1:8000/docs
```

> Windows 上**不要加 `--reload`**：重载不等 shutdown 钩子，会留下孤儿子进程，MCP 管道失效后请求挂起。

### 2. 前端

```bash
cd frontend
npm install
# 新建 .env.local：VITE_AMAP_JS_KEY / VITE_AMAP_JS_SECURITY_CODE
npm run dev        # http://localhost:5173
```

首页有「先看示例行程（不消耗额度）」按钮，走 `GET /api/trip/demo`，不花模型/高德额度即可看完整界面。

## 数据可信：高德 × 知识库

门票与开放时间由 `tools/facts.py` 合并，规则固定：

| 高德 | 知识库 | 结果 |
|---|---|---|
| 有 | 有且一致 | 用高德，`confidence=confirmed`（一致是常态，界面上**不标注**） |
| 有 | 有但矛盾 | 用高德，`confidence=conflict`，界面与告警里写明两边数值 |
| 有 | 无 | 用高德 |
| 无 | 有 | 用知识库，`confidence=static`，注明来源与更新日期 |
| 无 | 无 | `unknown`，界面写「未收录」，不显示 0 |

原则：`null` 表示「不知道」，`0` 表示「确认免费」——不把不知道伪装成 0 元。

## 知识库

目录：`backend/data/kb/<城市>/*.md`（`_shared/` 放全国通用规则）。一张卡 = 一个景点或一条规则。

```bash
# 1) 拉热门 POI（评分 + 类型 + 必收名单过滤）
python -m app.rag.fetch_pois --city 成都 --limit 120 --per-keyword 40 \
  --min-rating 4.0 --curated "武侯祠,杜甫草堂,宽窄巷子,锦里,成都博物馆,..."

# 2) 生成骨架卡 + 索引
python -m app.rag.generate --city 成都 --pois data/pois/成都.json
python -m app.rag.generate --city 成都 --index

# 3) 用高德营业时间补 open_time / closed（只补空，不覆盖人工值）
python -m app.rag.enrich_facts --city 成都

# 4) 门票清单：导出 → Excel 填票价 → 导入
python -m app.rag.tickets --city 成都 --export
python -m app.rag.tickets --city 成都 --import-file data/tickets/成都.csv

# 5) 看覆盖度
python -m app.rag.generate --coverage
```

卡片字段：`scope/city/name/type/tags/rating/ticket/price_note/open_time/closed/source/status`。

## 目录结构

```
backend/
  app/
    config.py                 配置（__file__ 推导路径 + lru_cache）
    models/schemas.py         全部 Pydantic 模型
    agents/
      prompts.py              四段提示词
      tool_agent.py           ToolCallingAgent
      trip_planner.py         主流程（候选/回填/聚类/排程/预算）
    tools/
      mcp_tool.py             MCP 客户端（JSON-RPC / 子进程 / id 配对）
      scheduler.py            时间轴排程（纯函数，可测）
      geo_plan.py             片区聚类与按天分配
      weather_plan.py         天气 → 室内外排序与提示
      facts.py                门票/开放时间的双源合并规则
      price_provider.py       价格三态与预算聚合
      amap_route.py           真实路径规划（步行/驾车/公交）
      reviser.py              按天改单：动作执行
      demo_plan.py            离线示例行程
    rag/                      知识库：cards / bm25 / index / qa / generate / fetch_pois / enrich_facts / tickets
    api/
      main.py                 应用装配、CORS
      routes/trip.py          plan / revise / demo
      routes/qa.py            知识库问答
  data/
    kb/                       知识库卡片（_shared + 成都）
    pois/                     fetch_pois 导出的 POI 列表
    tickets/                  门票清单 CSV
  scripts/                    一次性维护脚本（写攻略、补闭馆日、审计）
  tests/                      17 个离线自检（见下）
frontend/
  src/
    views/Home.vue            表单（含到达/返程时间）
    views/Result.vue          总览地图 + 每日卡片 + 问答入口
    components/
      PlanOverviewMap.vue     多天路线地图（编号/住宿/餐饮/折线）
      DayDialog.vue           当天详情弹窗（时间轴/路线/景点/美食/住宿/改单）
      QaBox.vue               知识库问答
    services/api.ts           唯一 HTTP 出口
    types/index.ts            与后端 schemas 对应
```

## 测试

全部离线可跑（不联网、不调模型），共 17 个：

```bash
cd backend
python tests/check_scheduler.py     # 排程器
python tests/check_geo.py           # 片区聚类与按天分配
python tests/check_windows.py       # 到达/返程时间窗
python tests/check_facts.py         # 双源合并规则
python tests/check_rag.py           # 检索与结构约束
python tests/check_rag_eval.py      # 检索效果基线（11 条）
python tests/check_qa.py            # 问答与相关度门槛
python tests/check_kb_candidates.py # 推荐候选只来自知识库
python tests/check_day_text.py      # 当天概述校对
# 其余：check_weather / check_must_visit / check_revise / check_revise_pipeline
#       check_enrich_facts / check_gen_cards / check_fetch_pois / check_tickets
```

## 已知限制

- **门票 24/109 未收录**：小型私人博物馆、区级寺庙等没有可靠公开票价，字段留空而不是猜；
- **闭馆日 13/109**：高德只对部分场馆返回「周一关闭」，其余不推断；
- **房价是档位估算**（经济/中等/舒适），不是实时报价；
- **餐饮人均**是商户自报值，量级参考；
- **长尾 73 张景点卡只有骨架内容**（Top 36 有完整攻略）；
- **知识库覆盖决定推荐面**：某城市建多少卡，推荐池就只有多大；
- **外部检索只服务指定景点**：不在知识库的点讲不出玩法与门票。

## 与教材版本的差异

| 教材做法 | 本项目 | 原因 |
|---|---|---|
| `@sugarforever/amap-mcp-server` | `@amap/amap-maps-mcp-server` | 前者 npm 已 404 |
| 框架自带 `MCPTool` | 自研 `mcp_tool.py` | 框架版本无此类 |
| 框架内置 Agent | 自研 `ToolCallingAgent` | 正则解析工具调用会静默错位参数 |
| 模型直接输出行程 | 模型只选点，排程由 `scheduler` 算 | 模型算不准营业时间与通勤 |
| 全城搜「景点」 | 知识库候选 + 片区聚类 | 全城搜会把 40 公里外的点排进同一天 |
| 只用高德 | 高德 + 知识库双源合并 | 高德缺票价，且需要交叉校验 |
| `cost[0]` 取人均 | `parse_cost()` 正则解析 | `cost` 是字符串，取 `[0]` 会得到首字符 |
| 直线距离估通勤 | 高德路径规划 | 直线是「穿楼过河」的假线 |
| `html2canvas` 导出 | `window.print()` + `@media print` | 高德是 Canvas 渲染，截不全 |

## 版本

- `v0.1-基础版`：最初实现（基础生成，无排程/知识库）
- `v0.2-成都-知识库-问答-2026-12-24`：真实排程 + 知识库 + 问答 + 到达返程时间窗

变更记录见 [CHANGELOG.md](CHANGELOG.md)。

## 出处

骨架来自 Datawhale [Hello-Agents](https://github.com/datawhalechina/hello-agents) 第十三章「智能旅行助手」。
