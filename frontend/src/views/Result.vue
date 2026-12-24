<script setup lang="ts">
/**
 * 行程结果页
 *
 * 结构：一张总览地图（所有天的路线，颜色区分）+ 每天一张卡片。
 * 点"第 N 天"的卡片（或地图上的编号），弹出当天的独立窗口，
 * 里面才是景点/美食/住宿/时间规划/当天地图。
 *
 * 为什么卡片是"天"而不是"景点"：
 *   用户看行程的心智单位是"这一天怎么过"，不是"这个点怎么样"。
 *   按天入口，一次就能看完当天的所有安排；按景点入口，反而要在几个
 *   景点卡之间来回拼凑一天的全貌。
 */
import { computed, ref } from 'vue'
import { store } from '../store'
import { revisePlan } from '../services/api'
import PlanOverviewMap from '../components/PlanOverviewMap.vue'
import DayDialog from '../components/DayDialog.vue'
import QaBox from '../components/QaBox.vue'
import { dayColor } from '../mapColors'
import { amountOf, hotelPriceText, money } from '../format'
import type { DayPlan, Hotel, WeatherInfo } from '../types'

const plan = computed(() => store.plan)

/** 天气按日期索引：DayPlan 里没存天气，靠日期去 weather_info 里取 */
const weatherByDate = computed(() => {
  const m = new Map<string, WeatherInfo>()
  for (const w of plan.value?.weather_info ?? []) m.set(w.date, w)
  return m
})

function weatherOf(day: DayPlan | undefined | null): WeatherInfo | null {
  if (!day) return null
  return weatherByDate.value.get(day.date) ?? null
}

function isRainy(w: WeatherInfo | null): boolean {
  return !!w && /雨|雪|雷/.test(`${w.day_weather}${w.night_weather}`)
}

/** 每一天的卡片摘要：景点名、里程、在途 —— 点开才展开细节 */
const dayViews = computed(() =>
  (plan.value?.days ?? []).map((d, i) => ({
    day: d,
    index: i,
    color: dayColor(i),
    spotNames: (d.attractions ?? []).map((a) => a.name),
    metrics: d.metrics ?? null,
    mealCount: (d.meals ?? []).length,
    note: d.schedule_note ?? '',
    weather: weatherOf(d),
  })),
)

const overview = computed(() => {
  const days = plan.value?.days ?? []
  const spots = days.reduce((n, d) => n + (d.attractions ?? []).length, 0)
  const km = days.reduce((n, d) => n + (d.metrics?.distance_km ?? 0), 0)
  const travel = days.reduce((n, d) => n + (d.metrics?.travel_minutes ?? 0), 0)
  return { spots, km: Math.round(km * 10) / 10, travel }
})

/**
 * 住宿：按"连续同一家"切段
 * 同一片区连住几天 = 一段；跨片区才换酒店（一次行程两段是合理的，
 * 三段以上说明景点还是太散，这时顶部 warnings 会提示）
 */
const staySegments = computed(() => {
  const days = plan.value?.days ?? []
  const segs: {
    key: string
    from: number
    to: number
    name: string
    options: {
      key: string
      badge: string
      name: string
      meta: string
      price: string
      unknown: boolean
    }[]
  }[] = []

  days.forEach((d, i) => {
    const list: Hotel[] = d.hotels && d.hotels.length ? d.hotels : d.hotel ? [d.hotel] : []
    const head = list[0]
    if (!head) return
    const last = segs[segs.length - 1]
    if (last && last.name === head.name) {
      last.to = i + 1
      return
    }
    segs.push({
      key: `${head.name}-${i}`,
      from: i + 1,
      to: i + 1,
      name: head.name,
      options: list.map((h, k) => ({
        key: `${h.name}-${k}`,
        badge: k === 0 ? '主推' : `备选${k}`,
        name: h.name,
        meta: [
          h.business_area || '商圈未知',
          h.distance || '距离未知',
          h.rating ? `评分 ${h.rating}` : '评分未收录',
        ].join(' · '),
        price: hotelPriceText(h),
        unknown: !h.price || h.price.confidence === 'unknown',
      })),
    })
  })
  return segs
})

const budget = computed(() => plan.value?.budget ?? null)
const confirmedLines = computed(() =>
  (budget.value?.lines ?? []).filter((l) => l.confidence === 'confirmed'))
const estimatedLines = computed(() =>
  (budget.value?.lines ?? []).filter((l) => l.confidence !== 'confirmed'))

/** 当前打开的天（null = 没开窗口） */
const activeDay = ref<number | null>(null)

/** 改单状态：进行中 / 后端回复 / 实际改动 */
const revising = ref(false)
const reviseReply = ref('')
const reviseChanges = ref<string[]>([])

function openDay(index: number) {
  reviseReply.value = ''
  reviseChanges.value = []
  activeDay.value = index
}

/**
 * 按用户意见改一天
 * 前端把"用户正在看的这份 plan"整份回传：改单后 store.plan 直接换成返回的那份，
 * 窗口保持打开，所以用户能立刻看到这一天被改成什么样、改了什么。
 */
async function onRevise(instruction: string) {
  if (activeDay.value === null || !plan.value) return
  revising.value = true
  reviseReply.value = ''
  reviseChanges.value = []
  try {
    const res = await revisePlan(plan.value, activeDay.value, instruction)
    store.plan = res.plan
    reviseReply.value = res.reply
    reviseChanges.value = res.changes ?? []
  } catch (e: any) {
    reviseReply.value = e?.response?.data?.detail || e?.message || '调整失败，请稍后再试'
  } finally {
    revising.value = false
  }
}

/** 点地图上的编号 → 打开那一天 */
function onPick(dayIndex: number) {
  openDay(dayIndex)
}

function exportPdf() {
  const old = document.title
  document.title = `${plan.value?.city ?? '旅行'}行程-${plan.value?.start_date ?? ''}`
  window.print()
  setTimeout(() => {
    document.title = old
  }, 1000)
}
</script>

<template>
  <div class="page">
    <div class="topbar">
      <a href="/" class="back">← 重新规划</a>
      <button v-if="plan" class="print-btn" @click="exportPdf">导出 PDF</button>
    </div>

    <template v-if="plan">
      <h1>{{ plan.city }} · {{ plan.days.length }} 天行程</h1>
      <p class="sub">{{ plan.start_date }} 至 {{ plan.end_date }}</p>

      <!-- 没满足的需求摆在最前面 -->
      <div v-if="plan.warnings?.length" class="card warn-card">
        <h3>需要你知道的</h3>
        <ul class="warn-list">
          <li v-for="(w, i) in plan.warnings" :key="i">{{ w }}</li>
        </ul>
      </div>

      <!-- ① 一张图看完所有天的路线 -->
      <div class="card">
        <div class="map-head">
          <h3>全程路线</h3>
          <span class="map-stats">
            {{ overview.spots }} 个景点 · 约 {{ overview.km }} 公里 ·
            在途 {{ overview.travel }} 分钟 · 点编号可看当天详情
          </span>
        </div>
        <PlanOverviewMap :days="plan.days" height="440px" @pick="onPick" />
        <div class="legend">
          <span class="legend-item"><i class="legend-pin pin-num">1</i>景点（当天第几个）</span>
          <span class="legend-item"><i class="legend-pin pin-h">H</i>住宿（每天出发/返回）</span>
          <span class="legend-item"><i class="legend-pin pin-meal">餐</i>餐饮</span>
          <span v-for="i in plan.days.length" :key="i" class="legend-item">
            <i class="legend-dot" :style="{ background: dayColor(i - 1) }"></i>
            第 {{ i }} 天
          </span>
        </div>
        <p class="legend-note">
          线条是每天的真实道路路径（高德路径规划），不是点与点的直线；
          点编号可打开当天详情
        </p>
      </div>

      <!-- ② 每天一张卡，点开是当天的完整窗口 -->
      <div
        v-for="v in dayViews"
        :key="v.day.day_index"
        class="card day-card"
        role="button"
        tabindex="0"
        @click="openDay(v.index)"
        @keydown.enter="openDay(v.index)"
        @keydown.space.prevent="openDay(v.index)"
      >
        <div class="day-head">
          <h3>
            <i class="day-dot" :style="{ background: v.color }"></i>
            第 {{ v.index + 1 }} 天 · {{ v.day.date }}
          </h3>
          <span class="day-open">查看当天详情 →</span>
        </div>

        <p class="desc">{{ v.day.description }}</p>

        <div class="chips">
          <span class="chip">{{ v.spotNames.length }} 个景点</span>
          <span v-if="v.metrics" class="chip">{{ v.metrics.distance_km }} 公里</span>
          <span v-if="v.metrics" class="chip">在途 {{ v.metrics.travel_minutes }} 分钟</span>
          <span v-if="v.metrics && v.metrics.max_leg_km > 10" class="chip warn">
            最长一段 {{ v.metrics.max_leg_km }} 公里，跨度偏大
          </span>
          <span v-if="v.mealCount" class="chip">{{ v.mealCount }} 顿餐</span>
          <span
            v-if="v.weather"
            class="chip"
            :class="{ warn: isRainy(v.weather) }"
          >
            {{ v.weather.day_weather }} {{ v.weather.day_temp }}° / {{ v.weather.night_temp }}°
          </span>
        </div>

        <p class="day-spots">{{ v.spotNames.join(' · ') || '这天没有景点' }}</p>
      </div>

      <!-- ③ 问一句：只查本地知识库，答不上来会直说 -->
      <QaBox :city="plan.city" />

      <!-- ④ 住宿：按片区分段，同一段不换酒店 -->
      <div v-if="staySegments.length" class="card">
        <h3>住宿建议</h3>
        <p class="group-title">
          <template v-if="staySegments.length === 1">
            全程住一处，同一家酒店 —— 换酒店要退房、拖行李，同一片区里不折腾
          </template>
          <template v-else>
            行程跨了 {{ staySegments.length }} 个片区，按片区分段住宿：换片区才换酒店
          </template>
        </p>
        <div v-for="seg in staySegments" :key="seg.key" class="group">
          <p class="group-title stay-seg">
            第 {{ seg.from }}–{{ seg.to }} 天 ·
            <strong>{{ seg.name }}</strong>
          </p>
          <div v-for="h in seg.options" :key="h.key" class="row">
            <span class="badge" :class="{ ghost: h.badge !== '主推' }">{{ h.badge }}</span>
            <div class="row-main">
              <strong>{{ h.name }}</strong>
              <span class="row-meta">{{ h.meta }}</span>
            </div>
            <span class="row-value" :class="{ unknown: h.unknown }">{{ h.price }}</span>
          </div>
        </div>
        <p class="hint">
          以每个片区的行程中心为圆心周边 2–8 公里搜索，按直线距离排序；主推 = 离本片区中心最近
        </p>
      </div>

      <!-- ④ 费用 -->
      <div v-if="budget" class="card">
        <h3>费用预估</h3>

        <p class="group-title">已确认支出（可查证）</p>
        <div v-for="l in confirmedLines" :key="l.item" class="row">
          <span class="badge">已确认</span>
          <div class="row-main">
            <strong>{{ l.item }}</strong>
            <span class="row-meta">{{ l.basis }}</span>
          </div>
          <span class="row-value">{{ amountOf(l) }}</span>
        </div>
        <p v-if="!confirmedLines.length" class="hint">暂无可确认的支出项</p>
        <p class="subtotal">已确认合计 <strong>{{ money(budget.confirmed_total) }}</strong></p>

        <p class="group-title">预估支出（未实时报价）</p>
        <div v-for="l in estimatedLines" :key="l.item" class="row">
          <span class="badge ghost">{{ l.confidence === 'unknown' ? '未收录' : '估算' }}</span>
          <div class="row-main">
            <strong>{{ l.item }}</strong>
            <span class="row-meta">{{ l.basis }}</span>
          </div>
          <span class="row-value" :class="{ unknown: l.confidence === 'unknown' }">{{ amountOf(l) }}</span>
        </div>
        <p v-if="!estimatedLines.length" class="hint">无预估项</p>

        <p class="note">覆盖率：{{ budget.coverage }}</p>
        <p class="note">{{ budget.note }}</p>
      </div>

      <!-- ⑤ 结论 -->
      <div class="card conclusion">
        <h3>出行结论</h3>
        <p class="summary">{{ plan.overall_suggestions }}</p>
        <ul v-if="plan.suggestions?.length" class="sugg-list">
          <li v-for="(s, idx) in plan.suggestions" :key="idx">{{ s }}</li>
        </ul>
        <p v-if="budget" class="total-line">
          参考总花费
          <strong>{{ budget.estimated_min }}–{{ budget.estimated_max }}</strong>
          元
          <span class="total-sub">其中已确认 {{ money(budget.confirmed_total) }}，其余为档位估算</span>
        </p>
      </div>

      <details class="card">
        <summary>查看原始 JSON</summary>
        <pre>{{ JSON.stringify(plan, null, 2) }}</pre>
      </details>
    </template>

    <p v-else>没有数据，请先回首页生成行程。</p>

    <DayDialog
      v-if="activeDay !== null && plan"
      :day="plan.days[activeDay]"
      :index="activeDay"
      :weather="weatherOf(plan.days[activeDay])"
      :revising="revising"
      :revise-reply="reviseReply"
      :revise-changes="reviseChanges"
      @revise="onRevise"
      @close="activeDay = null"
    />
  </div>
</template>

<style scoped>
.page {
  max-width: 1080px;
  margin: 40px auto;
  padding: 0 16px;
  font-family: system-ui, "Microsoft YaHei", sans-serif;
}
.topbar { display: flex; align-items: center; justify-content: space-between; }
.back { color: #2563eb; text-decoration: none; font-size: 14px; }
.print-btn {
  padding: 6px 14px;
  border: 1px solid #2563eb;
  border-radius: 8px;
  background: #fff;
  color: #2563eb;
  font-size: 13px;
  cursor: pointer;
}
.print-btn:hover { background: #eff6ff; }

.card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 18px;
  margin: 14px 0;
}
h3 { margin: 0 0 8px; }
.sub { color: #666; margin-top: 4px; }
.desc { color: #374151; margin: 6px 0 10px; }

/* 地图 */
.map-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.map-stats { font-size: 12px; color: #6b7280; }
.legend { display: flex; flex-wrap: wrap; align-items: center; gap: 14px; margin-top: 10px; }
.legend-item { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: #4b5563; }
.legend-dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
.legend-pin {
  width: 18px;
  height: 18px;
  line-height: 15px;
  border-radius: 50%;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  text-align: center;
  font-style: normal;
  border: 1.5px solid #fff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.2);
  box-sizing: border-box;
}
.legend-pin.pin-num { background: #2563eb; }
.legend-pin.pin-h { background: #4b5563; border-radius: 5px; }
.legend-pin.pin-meal { background: #f59e0b; border-radius: 5px; }
.legend-note { margin: 8px 0 0; font-size: 12px; color: #9ca3af; }

/* 每天一张卡 */
.day-card { cursor: pointer; transition: border-color 0.15s, box-shadow 0.15s, transform 0.15s; }
.day-card:hover {
  border-color: #93c5fd;
  box-shadow: 0 6px 18px rgba(37, 99, 235, 0.12);
  transform: translateY(-1px);
}
.day-card:focus-visible { outline: 2px solid #93c5fd; outline-offset: 2px; }
.day-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.day-head h3 { display: flex; align-items: center; gap: 8px; margin: 0; }
.day-dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
.day-open { font-size: 12px; color: #2563eb; }
.chips { display: flex; gap: 6px; flex-wrap: wrap; margin: 4px 0 8px; }
.chip { font-size: 12px; color: #374151; background: #f3f4f6; border-radius: 9px; padding: 2px 8px; }
.chip.warn { color: #92400e; background: #fef3c7; }
.day-spots { margin: 0; font-size: 13px; color: #4b5563; line-height: 1.7; }

/* 住宿 / 费用 通用行 */
.group-title { margin: 0 0 6px; font-size: 13px; color: #6b7280; font-weight: 600; }
.stay-seg { margin-top: 14px; color: #374151; }
.stay-seg strong { color: #111827; }
.row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px dashed #eef1f5;
}
.row:last-child { border-bottom: 0; }
.badge {
  flex: 0 0 auto;
  width: 46px;
  text-align: center;
  font-size: 12px;
  color: #fff;
  background: #2563eb;
  border-radius: 10px;
  padding: 2px 0;
}
.badge.ghost { color: #4b5563; background: #f3f4f6; }
.row-main { display: flex; flex-direction: column; gap: 3px; flex: 1; min-width: 0; }
.row-meta { color: #6b7280; font-size: 13px; }
.row-value { flex: 0 0 auto; font-size: 13px; color: #111827; }
.hint { color: #9ca3af; font-size: 12px; margin: 10px 0 0; }

/* 提示 / 结论 */
.warn-card { border-color: #fde68a; background: #fffdf5; }
.warn-list { margin: 6px 0 0; padding-left: 20px; color: #92400e; font-size: 13px; line-height: 1.7; }
.unknown { color: #9ca3af !important; }
.summary { margin: 4px 0 10px; line-height: 1.7; }
.sugg-list { margin: 0 0 14px; padding-left: 20px; color: #374151; }
.sugg-list li { margin-bottom: 6px; line-height: 1.6; }
.total-line {
  margin: 0;
  padding-top: 12px;
  border-top: 1px solid #eef1f5;
  font-size: 15px;
  color: #374151;
}
.total-line strong { color: #dc2626; font-size: 22px; margin: 0 4px; }
.total-sub { color: #9ca3af; font-size: 12px; margin-left: 4px; }
.subtotal {
  margin: 10px 0 18px;
  padding-top: 8px;
  border-top: 1px dashed #eef1f5;
  font-size: 13px;
  color: #4b5563;
}
.subtotal strong { color: #111827; font-size: 15px; }
.note { color: #9ca3af; font-size: 12px; margin: 8px 0 0; line-height: 1.6; }

pre {
  background: #f9fafb;
  padding: 12px;
  border-radius: 8px;
  overflow: auto;
  font-size: 12px;
}
</style>

<style>
@media print {
  body { background: #fff; }
  .topbar { display: none !important; }
  .page { max-width: 100% !important; margin: 0 !important; padding: 0 !important; }
  .card { break-inside: avoid; page-break-inside: avoid; border: 1px solid #ddd; margin: 8px 0; }
  .plan-map-wrap,
  details { display: none !important; }
  h1 { font-size: 20px; }
  h3 { font-size: 15px; }
}
</style>
