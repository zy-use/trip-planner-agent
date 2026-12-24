<script setup lang="ts">
/**
 * 当天详情窗口 —— 点主页面的"第 N 天"卡片时弹出
 *
 * 一个窗口里放齐当天所有东西：
 *   当天地图（当天路线，含酒店起终点）
 *   时间规划（几点到几点、在途多久）
 *   出行路线（每一段从哪到哪、多远、多久）
 *   景点（评分/开放时间/门票）
 *   美食（人均/地址）
 *   住宿（当天这一家）
 *
 * 为什么合并成一个窗口：用户点"第 1 天"时，想看的是"这一天怎么过"，
 * 而不是分别去四个地方找答案。
 */
import { computed, onMounted, onUnmounted, ref } from 'vue'
import type { DayPlan, WeatherInfo } from '../types'
import PlanOverviewMap from './PlanOverviewMap.vue'
import { dayColor } from '../mapColors'
import {
  hotelPriceText,
  mealPriceText,
  openTimeText,
  ticketText,
  ticketUnknown,
  typeLabel,
} from '../format'

const props = defineProps<{
  day: DayPlan
  /** 0 起的第几天，用来和总览地图配色一致 */
  index: number
  /** 当天天气（按日期从 weather_info 里取的） */
  weather?: WeatherInfo | null
  /** 改单进行中 */
  revising?: boolean
  /** 后端一句话回复 */
  reviseReply?: string
  /** 实际改了什么 */
  reviseChanges?: string[]
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'revise', instruction: string): void
}>()

const dayNo = computed(() => props.index + 1)
const color = computed(() => dayColor(props.index))
const metrics = computed(() => props.day.metrics ?? null)
const hotel = computed(() => props.day.hotels?.[0] ?? props.day.hotel ?? null)
const route = computed(() => props.day.route ?? [])
const items = computed(() => props.day.items ?? [])
const meals = computed(() => props.day.meals ?? [])

const draft = ref('')
const QUICK = ['太赶了，松一点', '去掉一个景点', '换一个博物馆', '别排户外景点']

function submit() {
  const text = draft.value.trim()
  if (!text || props.revising) return
  emit('revise', text)
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') emit('close')
}

onMounted(() => window.addEventListener('keydown', onKey))
onUnmounted(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <div class="mask" @click.self="emit('close')">
    <div class="dialog" role="dialog" aria-modal="true">
      <button class="close" aria-label="关闭" @click="emit('close')">×</button>

      <header class="head">
        <h3>
          <i class="dot" :style="{ background: color }"></i>
          第 {{ dayNo }} 天 · {{ day.date }}
        </h3>
        <div v-if="metrics" class="chips">
          <span class="chip">{{ metrics.attractions }} 个景点</span>
          <span class="chip">{{ metrics.distance_km }} 公里</span>
          <span class="chip">在途 {{ metrics.travel_minutes }} 分钟</span>
          <span class="chip" :class="{ warn: metrics.max_leg_km > 10 }">
            最长一段 {{ metrics.max_leg_km }} 公里
          </span>
          <span v-if="weather" class="chip" :class="{ warn: /雨|雪|雷/.test(weather.day_weather) }">
            {{ weather.day_weather }} {{ weather.day_temp }}° / {{ weather.night_temp }}°
          </span>
        </div>
      </header>

      <p v-if="day.description" class="desc">{{ day.description }}</p>

      <!-- 当天地图 -->
      <PlanOverviewMap
        :days="[day]"
        :color-offset="index"
        :show-leg-labels="true"
        :show-names="true"
        height="300px"
      />

      <div class="cols">
        <!-- 时间规划 -->
        <section class="block">
          <h4>时间规划</h4>
          <ol v-if="items.length" class="timeline">
            <li v-for="(it, i) in items" :key="`${it.start}-${i}`" class="tl" :class="it.type">
              <span class="tl-time"><b>{{ it.start }}</b><i>{{ it.end }}</i></span>
              <span class="tl-rail"><span class="tl-dot"></span></span>
              <div class="tl-body">
                <div class="tl-head">
                  <strong>{{ it.name || it.title }}</strong>
                  <span class="tl-kind">{{ typeLabel(it.type) }}</span>
                  <span v-if="it.distance_km" class="tl-km">{{ it.distance_km }} 公里</span>
                </div>
                <span v-if="it.note" class="tl-note">{{ it.note }}</span>
              </div>
            </li>
          </ol>
          <p v-else class="hint">没有排到行程条目</p>
        </section>

        <!-- 出行路线 -->
        <section class="block">
          <h4>出行路线（{{ route.length }} 段）</h4>
          <div v-if="route.length" class="legs">
            <div v-for="(l, i) in route" :key="i" class="leg">
              <span class="leg-idx">{{ i + 1 }}</span>
              <span class="leg-path">
                {{ l.from_name }} → {{ l.to_name }}
                <em v-if="l.mode" class="leg-mode">{{ l.mode }}</em>
                <em v-if="l.source === 'straight'" class="leg-est">直线估算</em>
              </span>
              <span class="leg-num">{{ l.distance_km }} 公里 / {{ l.minutes }} 分钟</span>
            </div>
          </div>
          <p v-else class="hint">没有路线数据</p>
          <p class="hint">
            里程与时间为高德路径规划结果（地图上画的是真实道路）；标“直线估算”的
            路段是接口没取到、用两端直连代替的。<b>最长一段</b>超过 10 公里，
            基本等于一天跑了两个片区
          </p>
        </section>
      </div>

      <!-- 景点 -->
      <section class="block">
        <h4>景点（{{ day.attractions.length }}）</h4>
        <div v-for="a in day.attractions" :key="a.name" class="spot">
          <div class="spot-main">
            <strong>{{ a.name }}</strong>
            <span v-if="a.user_specified" class="tag user-tag">指定</span>
            <span class="spot-addr">{{ a.address }}</span>
          </div>
          <div class="spot-tags">
            <span v-if="a.rating" class="tag">评分 {{ a.rating }}</span>
            <span v-if="a.open_time" class="tag">{{ openTimeText(a) }}</span>
            <span v-if="a.open_time_note" class="tag note-tag" :title="a.open_time_note">
              {{ a.open_time_note }}
            </span>
            <span class="tag" :class="{ unknown: ticketUnknown(a) }">{{ ticketText(a) }}</span>
            <span class="tag">建议 {{ a.visit_duration }} 分钟</span>
          </div>
        </div>
        <p v-if="!day.attractions.length" class="hint">这天没有景点</p>
      </section>

      <div class="cols">
        <!-- 美食 -->
        <section class="block">
          <h4>美食（{{ meals.length }}）</h4>
          <div v-for="m in meals" :key="m.name" class="line">
            <span class="tag meal">{{ m.type === 'lunch' ? '午餐' : m.type === 'dinner' ? '晚餐' : m.type }}</span>
            <div class="line-main">
              <strong>{{ m.name }}</strong>
              <span class="line-meta">
                {{ m.address || '地址未收录' }}<template v-if="m.rating"> · 评分 {{ m.rating }}</template>
              </span>
            </div>
            <span class="line-num" :class="{ unknown: m.estimated_cost == null }">
              {{ mealPriceText(m.estimated_cost) }}
            </span>
          </div>
          <p v-if="!meals.length" class="hint">这天没有选到餐厅</p>
        </section>

        <!-- 住宿 -->
        <section class="block">
          <h4>住宿</h4>
          <div v-if="hotel" class="line">
            <div class="line-main">
              <strong>{{ hotel.name }}</strong>
              <span class="line-meta">
                {{ hotel.business_area || '商圈未知' }} · {{ hotel.distance || '距离未知' }}
              </span>
            </div>
            <span class="line-num">{{ hotelPriceText(hotel) }}</span>
          </div>
          <p v-else class="hint">这天没有住宿信息</p>
          <p class="hint">全程住同一家：换酒店要退房、拖行李</p>
        </section>
      </div>

      <p v-if="day.schedule_note" class="foot-note">{{ day.schedule_note }}</p>

      <!-- 基于当前方案提意见：只重算这一天 -->
      <section class="block revise">
        <h4>对这一天提意见</h4>
        <div class="quick">
          <button
            v-for="q in QUICK"
            :key="q"
            type="button"
            class="qbtn"
            :disabled="revising"
            @click="draft = q"
          >{{ q }}</button>
        </div>
        <textarea
          v-model="draft"
          rows="2"
          :disabled="revising"
          placeholder="例如：太赶了，去掉一个；想把下午换成博物馆；这天轻松一点"
        ></textarea>
        <div class="revise-actions">
          <button class="primary" :disabled="revising || !draft.trim()" @click="submit">
            {{ revising ? '正在调整…' : '按这个意见调整' }}
          </button>
          <span class="hint-inline">只重算这一天，其他天不动</span>
        </div>
        <p v-if="reviseReply" class="reply">{{ reviseReply }}</p>
        <ul v-if="reviseChanges && reviseChanges.length" class="changes">
          <li v-for="(c, i) in reviseChanges" :key="i">{{ c }}</li>
        </ul>
      </section>
    </div>
  </div>
</template>

<style scoped>
.mask {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: 24px 16px;
  overflow: auto;
  background: rgba(17, 24, 39, 0.45);
}
.dialog {
  position: relative;
  width: min(980px, 100%);
  background: #fff;
  border-radius: 14px;
  padding: 20px 22px 18px;
  box-shadow: 0 20px 50px rgba(0, 0, 0, 0.25);
}
.close {
  position: absolute;
  top: 8px;
  right: 12px;
  border: 0;
  background: transparent;
  font-size: 24px;
  line-height: 1;
  color: #9ca3af;
  cursor: pointer;
}
.close:hover { color: #374151; }

.head { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap; padding-right: 20px; }
.head h3 { margin: 0; display: flex; align-items: center; gap: 8px; font-size: 18px; }
.dot { width: 10px; height: 10px; border-radius: 50%; display: inline-block; }
.chips { display: flex; gap: 6px; flex-wrap: wrap; }
.chip {
  font-size: 12px;
  color: #374151;
  background: #f3f4f6;
  border-radius: 9px;
  padding: 2px 8px;
}
.chip.warn { color: #92400e; background: #fef3c7; }
.desc { margin: 8px 0 12px; color: #374151; font-size: 14px; }

.cols {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 18px;
}
.block { margin-top: 16px; min-width: 0; }
.block h4 { margin: 0 0 8px; font-size: 14px; color: #111827; }

/* 时间轴 */
.timeline { list-style: none; margin: 0; padding: 0; }
.tl { display: grid; grid-template-columns: 46px 14px minmax(0, 1fr); gap: 8px; padding: 3px 0; }
.tl-time { display: flex; flex-direction: column; align-items: flex-end; font-size: 12px; color: #374151; line-height: 1.45; }
.tl-time b { font-weight: 600; }
.tl-time i { font-style: normal; font-size: 11px; color: #9ca3af; }
.tl-rail { position: relative; display: flex; justify-content: center; }
.tl-rail::before { content: ''; position: absolute; top: 0; bottom: 0; width: 2px; background: #e5e7eb; }
.tl:first-child .tl-rail::before { top: 8px; }
.tl:last-child .tl-rail::before { bottom: calc(100% - 16px); }
.tl-dot { position: relative; z-index: 1; width: 9px; height: 9px; margin-top: 5px; border-radius: 50%; background: #2563eb; box-shadow: 0 0 0 3px #eff6ff; }
.tl.travel .tl-dot { width: 6px; height: 6px; margin-top: 7px; background: #9ca3af; box-shadow: none; }
.tl.lunch .tl-dot, .tl.dinner .tl-dot, .tl.snack .tl-dot { background: #f59e0b; box-shadow: 0 0 0 3px #fffbeb; }
.tl-body { display: flex; flex-direction: column; gap: 2px; min-width: 0; padding-bottom: 4px; }
.tl-head { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; }
.tl-head strong { font-size: 13px; }
.tl.travel .tl-head strong { font-weight: 500; color: #6b7280; }
.tl-kind { font-size: 11px; color: #6b7280; background: #f3f4f6; border-radius: 9px; padding: 0 6px; }
.tl-km { font-size: 11px; color: #9ca3af; }
.tl-note { font-size: 12px; color: #b45309; }

/* 路线 */
.legs { display: flex; flex-direction: column; }
.leg { display: flex; align-items: center; gap: 8px; padding: 6px 0; border-bottom: 1px dashed #eef1f5; font-size: 13px; }
.leg:last-child { border-bottom: 0; }
.leg-idx { flex: 0 0 auto; width: 18px; height: 18px; line-height: 18px; text-align: center; border-radius: 50%; background: #eff6ff; color: #1d4ed8; font-size: 11px; }
.leg-path { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #374151; }
.leg-mode {
  margin-left: 4px;
  font-style: normal;
  font-size: 11px;
  color: #1d4ed8;
  background: #eff6ff;
  border-radius: 8px;
  padding: 0 5px;
}
.leg-est {
  margin-left: 4px;
  font-style: normal;
  font-size: 11px;
  color: #b91c1c;
  background: #fef2f2;
  border: 1px dashed #fca5a5;
  border-radius: 8px;
  padding: 0 5px;
}
.leg-num { flex: 0 0 auto; color: #6b7280; font-size: 12px; }

/* 景点 */
.spot { padding: 8px 0; border-bottom: 1px dashed #eef1f5; }
.spot:last-child { border-bottom: 0; }
.spot-main { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.spot-addr { font-size: 12px; color: #6b7280; }
.spot-tags { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px; }
.tag { font-size: 11px; color: #1d4ed8; background: #eff6ff; border-radius: 9px; padding: 1px 7px; }
.tag.unknown { color: #9ca3af; background: #f3f4f6; }
.tag.meal { color: #b45309; background: #fffbeb; }
.tag.note-tag { color: #6b7280; background: #f9fafb; border: 1px solid #f3f4f6; max-width: 260px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.tag.user-tag { color: #b45309; background: #fffbeb; border: 1px solid #fde68a; font-weight: 600; }

/* 美食 / 住宿 */
.line { display: flex; align-items: center; gap: 8px; padding: 6px 0; border-bottom: 1px dashed #eef1f5; }
.line:last-child { border-bottom: 0; }
.line-main { display: flex; flex-direction: column; gap: 2px; flex: 1; min-width: 0; }
.line-meta { font-size: 12px; color: #6b7280; }
.line-num { flex: 0 0 auto; font-size: 13px; color: #111827; }
.hint { color: #9ca3af; font-size: 12px; margin: 8px 0 0; line-height: 1.6; }
.foot-note { margin: 16px 0 0; padding-top: 10px; border-top: 1px solid #eef1f5; font-size: 12px; color: #6b7280; }

/* 提意见 */
.revise { border-top: 1px solid #eef1f5; padding-top: 14px; }
.quick { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 8px; }
.qbtn {
  border: 1px solid #dbeafe;
  background: #f8fbff;
  color: #1d4ed8;
  border-radius: 12px;
  padding: 3px 10px;
  font-size: 12px;
  cursor: pointer;
}
.qbtn:hover:not(:disabled) { background: #eff6ff; }
.qbtn:disabled { color: #9ca3af; border-color: #e5e7eb; background: #f9fafb; cursor: not-allowed; }
.revise textarea {
  width: 100%;
  box-sizing: border-box;
  padding: 8px 10px;
  border: 1px solid #d1d5db;
  border-radius: 8px;
  font: inherit;
  font-size: 13px;
  resize: vertical;
}
.revise textarea:disabled { background: #f9fafb; color: #9ca3af; }
.revise-actions { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
.primary {
  padding: 8px 16px;
  border: 0;
  border-radius: 8px;
  background: #2563eb;
  color: #fff;
  font-size: 13px;
  cursor: pointer;
}
.primary:disabled { background: #93c5fd; cursor: wait; }
.hint-inline { font-size: 12px; color: #9ca3af; }
.reply { margin: 10px 0 0; font-size: 13px; color: #1f2937; }
.changes { margin: 6px 0 0; padding-left: 20px; font-size: 12px; color: #374151; }
.changes li { margin-bottom: 3px; }

@media (max-width: 760px) {
  .cols { grid-template-columns: 1fr; gap: 0; }
}
@media print {
  .mask { display: none !important; }
}
</style>
