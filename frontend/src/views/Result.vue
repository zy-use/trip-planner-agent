<script setup lang="ts">
import { computed } from 'vue'
import { store } from '../store'
import AmapContainer from '../components/AmapContainer.vue'
import type { Attraction, BudgetLine, Hotel } from '../types'

const plan = computed(() => store.plan)

function hideImg(e: Event) {
  ;(e.target as HTMLImageElement).style.display = 'none'
}

/** 金额格式化 */
function money(v?: number | null): string {
  return v == null ? '—' : `¥${Math.round(v)}`
}

/** 预算一行的金额：单值或区间，未收录就明说 */
function amountOf(l: BudgetLine): string {
  if (l.confidence === 'unknown') return '未收录'
  if (l.min_value === l.max_value) return money(l.min_value)
  return `${money(l.min_value)}–${Math.round(l.max_value)}`
}

/** 门票三态：unknown=高德未收录，0=确认免费，有值=挂牌价 */
function ticketText(a: Attraction): string {
  const q = a.ticket
  if (q) {
    if (q.confidence === 'unknown') return '门票未收录'
    if (q.value === 0) return '免费'
    if (q.value != null) return `门票 ${Math.round(q.value)} 元`
  }
  if (a.ticket_price == null) return '门票未收录'
  if (a.ticket_price === 0) return '免费'
  return `门票 ${a.ticket_price} 元`
}

function ticketUnknown(a: Attraction): boolean {
  return a.ticket ? a.ticket.confidence === 'unknown' : a.ticket_price == null
}

/** 开放时间：带标注，全天开放不重复说"开放" */
function openTimeText(a: Attraction): string {
  const t = a.open_time
  if (!t) return ''
  return t === '全天开放' ? '全天开放' : `开放 ${t}`
}

/** 房价：只有档位参考区间，必须标"参考" */
function hotelPriceText(h: Hotel): string {
  const q = h.price
  if (!q || q.confidence === 'unknown') return '房价未收录'
  if (q.min_value != null && q.max_value != null) {
    return `${Math.round(q.min_value)}–${Math.round(q.max_value)} 元/晚（参考）`
  }
  return q.value != null ? `${Math.round(q.value)} 元/晚` : '房价未收录'
}

/** 餐饮人均：高德真值 */
function mealPriceText(cost?: number | null): string {
  return cost == null ? '人均未收录' : `${Math.round(cost)} 元/人`
}

const budget = computed(() => plan.value?.budget ?? null)

/** 预算分两段渲染：已查证的、和只能估的 */
const confirmedLines = computed(() =>
  (budget.value?.lines ?? []).filter((l) => l.confidence === 'confirmed'))
const estimatedLines = computed(() =>
  (budget.value?.lines ?? []).filter((l) => l.confidence !== 'confirmed'))

/** 住宿：每天最多 5 个候选，第一个是推荐 */
const hotelRows = computed(() =>
  (plan.value?.days ?? [])
    .map((d) => {
      const raw = d.hotels && d.hotels.length ? d.hotels : d.hotel ? [d.hotel] : []
      return {
        day: d.day_index + 1,
        date: d.date,
        options: raw.map((h, i) => ({
          key: `${h.name}-${i}`,
          badge: i === 0 ? '推荐' : `备选${i}`,
          name: h.name,
          meta: [
            h.business_area || '商圈未知',
            h.distance || '距离未知',
            h.rating ? `评分 ${h.rating}` : '评分未收录',
          ].join(' · '),
          price: hotelPriceText(h),
          unknown: !h.price || h.price.confidence === 'unknown',
        })),
      }
    })
    .filter((g) => g.options.length),
)

/** 餐饮：单独成块，按天列出 */
const mealRows = computed(() =>
  (plan.value?.days ?? [])
    .map((d) => ({
      day: d.day_index + 1,
      date: d.date,
      items: (d.meals ?? []).map((m, i) => ({
        key: `${m.name}-${i}`,
        label: m.type === 'lunch' ? '午餐' : m.type === 'dinner' ? '晚餐' : m.type === 'snack' ? '加餐' : m.type,
        name: m.name,
        meta: [m.distance || '', m.address || '', m.rating ? `评分 ${m.rating}` : '评分未收录']
          .filter(Boolean).join(' · '),
        cost: mealPriceText(m.estimated_cost),
        unknown: m.estimated_cost == null,
      })),
    }))
    .filter((g) => g.items.length),
)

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

      <!-- 行程：景点与地图同一区块 -->
      <div v-for="day in plan.days" :key="day.day_index" class="card">
        <h3>第 {{ day.day_index + 1 }} 天 · {{ day.date }}</h3>
        <p class="desc">{{ day.description }}</p>

        <div class="spot-block">
          <ul class="attr-list">
            <li v-for="a in day.attractions" :key="a.name" class="attr">
              <img
                v-if="a.image_url"
                :src="a.image_url"
                :alt="a.name"
                class="thumb"
                referrerpolicy="no-referrer"
                @error="hideImg"
              />
              <div class="attr-body">
                <strong>{{ a.name }}</strong>
                <span class="addr">{{ a.address }}</span>
                <span class="tags">
                  <span v-if="a.rating" class="tag">评分 {{ a.rating }}</span>
                  <span v-if="a.open_time" class="tag">{{ openTimeText(a) }}</span>
                  <span v-if="a.open_time_note" class="tag note-tag" :title="a.open_time_note">
                    {{ a.open_time_note }}
                  </span>
                  <span class="tag" :class="{ unknown: ticketUnknown(a) }">{{ ticketText(a) }}</span>
                </span>
              </div>
            </li>
          </ul>
          <div class="map-col">
            <AmapContainer :attractions="day.attractions" height="240px" />
          </div>
        </div>
      </div>

      <!-- 住宿单独成块，每天给几个候选 -->
      <div v-if="hotelRows.length" class="card">
        <h3>住宿参考</h3>
        <div v-for="g in hotelRows" :key="g.day" class="group">
          <p class="group-title">第 {{ g.day }} 天 · {{ g.date }}</p>
          <div v-for="h in g.options" :key="h.key" class="row">
            <span class="badge" :class="{ ghost: h.badge !== '推荐' }">{{ h.badge }}</span>
            <div class="row-main">
              <strong>{{ h.name }}</strong>
              <span class="row-meta">{{ h.meta }}</span>
            </div>
            <span class="row-value" :class="{ unknown: h.unknown }">{{ h.price }}</span>
          </div>
        </div>
        <p class="hint">以当天景点为中心周边 2–8 公里搜索，按直线距离排序；推荐 = 离当日行程最近</p>
      </div>

      <!-- 餐饮单独成块 -->
      <div v-if="mealRows.length" class="card">
        <h3>餐饮参考</h3>
        <div v-for="g in mealRows" :key="g.day" class="group">
          <p class="group-title">第 {{ g.day }} 天 · {{ g.date }}</p>
          <div v-for="m in g.items" :key="m.key" class="row">
            <span class="badge ghost">{{ m.label }}</span>
            <div class="row-main">
              <strong>{{ m.name }}</strong>
              <span class="row-meta">{{ m.meta }}</span>
            </div>
            <span class="row-value" :class="{ unknown: m.unknown }">{{ m.cost }}</span>
          </div>
        </div>
        <p class="hint">人均来自高德 POI 消费字段，按预算档位筛选</p>
      </div>

      <!-- 费用：已确认支出 与 预估支出 物理分开 -->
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

      <!-- 结论：总金额放这里，并注明其中多少是确认的 -->
      <div class="card conclusion">
        <h3>出行结论</h3>
        <p class="summary">{{ plan.overall_suggestions }}</p>
        <ul v-if="plan.suggestions?.length" class="sugg-list">
          <li v-for="(s, i) in plan.suggestions" :key="i">{{ s }}</li>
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
  </div>
</template>

<style scoped>
.page {
  max-width: 980px;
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
.desc { color: #374151; margin: 6px 0 14px; }

.spot-block {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr);
  gap: 14px;
  align-items: start;
}
.attr-list { list-style: none; padding: 0; margin: 0; }
.attr {
  display: flex;
  gap: 10px;
  align-items: flex-start;
  padding: 8px 0;
  border-bottom: 1px dashed #eef1f5;
}
.attr:last-child { border-bottom: 0; }
.thumb {
  width: 64px;
  height: 64px;
  object-fit: cover;
  border-radius: 8px;
  flex: 0 0 auto;
  background: #f3f4f6;
}
.attr-body { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.addr { color: #6b7280; font-size: 13px; }
.tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 2px; }
.tag {
  font-size: 12px;
  color: #1d4ed8;
  background: #eff6ff;
  border-radius: 10px;
  padding: 1px 8px;
}
.tag.unknown { color: #9ca3af; background: #f3f4f6; }
.tag.note-tag {
  color: #6b7280;
  background: #f9fafb;
  border: 1px solid #f3f4f6;
  max-width: 300px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.map-col { min-width: 0; }

/* 住宿 / 餐饮 通用行布局 */
.group { margin-top: 12px; }
.group-title {
  margin: 0 0 6px;
  font-size: 13px;
  color: #6b7280;
  font-weight: 600;
}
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

/* 费用明细 */
.bar-row { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; font-size: 14px; }
.bar-label { width: 40px; color: #374151; flex: 0 0 auto; }
.bar { flex: 1; height: 10px; border-radius: 6px; background: #f3f4f6; overflow: hidden; }
.bar-fill { height: 100%; border-radius: 6px; background: linear-gradient(90deg, #60a5fa, #2563eb); }
.bar-value { width: 90px; text-align: right; color: #6b7280; flex: 0 0 auto; }
.unknown { color: #9ca3af !important; }

/* 结论 */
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

@media (max-width: 760px) {
  .spot-block { grid-template-columns: 1fr; }
}
</style>

<style>
@media print {
  body { background: #fff; }
  .topbar { display: none !important; }
  .page { max-width: 100% !important; margin: 0 !important; padding: 0 !important; }
  .card { break-inside: avoid; page-break-inside: avoid; border: 1px solid #ddd; margin: 8px 0; }
  .map-col,
  details { display: none !important; }
  .spot-block { display: block !important; }
  .thumb { width: 56px !important; height: 56px !important; }
  .bar-fill { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  .badge { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  h1 { font-size: 20px; }
  h3 { font-size: 15px; }
}
</style>