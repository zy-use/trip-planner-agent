# 前端（Vue 3 + TypeScript + Vite）

行程页与问答页的实现说明。后端接口约定见仓库根目录 [README](../README.md)。

## 启动

```bash
npm install
# 新建 .env.local，填入高德 JS Key（与后端的 Web 服务 Key 不是同一个）
VITE_AMAP_JS_KEY=xxxx
VITE_AMAP_JS_SECURITY_CODE=xxxx

npm run dev        # http://localhost:5173
npm run build      # vue-tsc -b && vite build
```

开发服务器把 `/api` 代理到 `http://127.0.0.1:8000`（见 `vite.config.ts`），所以后端必须先起来。

## 页面与组件

| 文件 | 职责 |
|---|---|
| `views/Home.vue` | 表单：城市/日期/天数/偏好/预算/交通/住宿 + **指定必去景点** + **到达/返程时间** |
| `views/Result.vue` | 结果页：总览地图、每日卡片、问答入口、住宿、费用、结论、原始 JSON |
| `components/PlanOverviewMap.vue` | 多天路线地图：每天一种颜色、编号标记、住宿 `H`、餐饮标记、真实道路折线、可选里程标注 |
| `components/DayDialog.vue` | 当天弹窗：时间轴、逐段路线、景点、美食、住宿，以及「对这一天提意见」 |
| `components/QaBox.vue` | 知识库问答：输入框 + 快捷问题 + 答案与引用 |
| `services/api.ts` | 唯一的 HTTP 出口：`generateTripPlan` / `getDemoPlan` / `revisePlan` / `askQuestion` |
| `types/index.ts` | 与后端 `schemas.py` 一一对应的类型 |
| `store.ts` | 跨页传参（内存 reactive，刷新即失） |
| `format.ts` | 展示层格式化（金额、门票三态、开放时间、房价口径） |
| `mapColors.ts` | 多天色板（地图与图例共用同一套色值） |

## 三个容易踩的点

1. **地图标记的 DOM 由高德注入**，`scoped` 样式管不到，「编号圆点」「H」「餐」这些样式写在全局 `<style>` 里。
2. **门票三态**：`confirmed / static / estimated / unknown`，另有 `conflict`（高德与知识库矛盾，界面要标注）。`null` 显示「未收录」，`0` 显示「免费」。
3. **问答的三种状态**：`used_knowledge_base=true`（有引用）、`false`（没收录，灰色）、请求失败（红色）——三者不能混，否则用户分不清"没资料"和"服务挂了"。

## 不做什么

- 不在地图上画直线：折线来自后端 `route[].path`（高德真实道路）；
- 不在前端估算距离或时间：所有数字来自后端；
- 不在前端拼提示词或调模型：前端只渲染。
