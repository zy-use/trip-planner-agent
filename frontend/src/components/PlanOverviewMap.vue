<script setup lang="ts">
/**
 * 出行地图：可以把"整个行程"或"单独一天"画出来
 *
 * 画三样东西：
 *   1. 路线 —— 用后端给的 route[].path（高德返回的真实道路折线），
 *      只有拿不到路径的那一段才用两端直线，并在地图下方的说明里点出来；
 *   2. 景点 —— 圆形编号，按实际参观顺序；
 *   3. 住宿（H）和餐饮（餐）—— 也是行程的一部分，不能只标景点。
 *
 * 用法：
 *   总览：<PlanOverviewMap :days="plan.days" />
 *   当天：<PlanOverviewMap :days="[day]" :color-offset="i" show-leg-labels show-names />
 */
import { onMounted, onUnmounted, ref, watch } from 'vue'
import type { Attraction, DayPlan, Location, Meal } from '../types'
import { dayColor } from '../mapColors'

const props = defineProps<{
  days: DayPlan[]
  height?: string
  /** 单天窗口里用：让当天的颜色和总览地图保持一致 */
  colorOffset?: number
  /** 是否在每段路线中间标出"距离/时间" */
  showLegLabels?: boolean
  /** 是否在标记旁显示名称（当天窗口开，总览图太挤） */
  showNames?: boolean
}>()

const emit = defineEmits<{
  (e: 'pick', dayIndex: number, name: string): void
}>()

const el = ref<HTMLDivElement | null>(null)
let map: any = null
let overlays: any[] = []

function loadAmap(): Promise<any> {
  const w = window as any
  if (w.AMap) return Promise.resolve(w.AMap)

  return new Promise((resolve, reject) => {
    w._AMapSecurityConfig = {
      securityJsCode: import.meta.env.VITE_AMAP_JS_SECURITY_CODE,
    }
    const s = document.createElement('script')
    s.src = `https://webapi.amap.com/maps?v=2.0&key=${import.meta.env.VITE_AMAP_JS_KEY}&plugin=AMap.Scale,AMap.ToolBar`
    s.onload = () => resolve(w.AMap)
    s.onerror = () => reject(new Error('高德 JS API 加载失败'))
    document.head.appendChild(s)
  })
}

function hasCoord(loc?: Location | null): boolean {
  return !!loc && !!loc.longitude && !!loc.latitude
}

function colorOf(dayIndex: number): string {
  return dayColor((props.colorOffset ?? 0) + dayIndex)
}

/** 标记内容：图标 + 可选名称 */
function pinHtml(cls: string, text: string, color: string, name: string): string {
  const style = color ? ` style="background:${color}"` : ''
  const label = props.showNames && name
    ? `<span class="amap-name">${name}</span>`
    : ''
  return `<div class="amap-pin-wrap"><div class="amap-pin ${cls}"${style}>${text}</div>${label}</div>`
}

/** 当天要标编号的景点：优先按时间轴里的顺序（= 实际参观顺序） */
function daySpots(day: DayPlan): Attraction[] {
  const byName = new Map((day.attractions ?? []).map((a) => [a.name, a]))
  const ordered = (day.items ?? [])
    .filter((i) => i.type === 'attraction')
    .map((i) => byName.get(i.name))
    .filter((a): a is Attraction => !!a && hasCoord(a.location))
  if (ordered.length) return ordered
  return (day.attractions ?? []).filter((a) => hasCoord(a.location))
}

function dayMeals(day: DayPlan): Meal[] {
  return (day.meals ?? []).filter((m) => hasCoord(m.location))
}

/**
 * 当天折线：逐段拼真实道路路径
 * 某段没有 path（高德没取到）就用两端直连，视觉上能看出"这段是直的"
 */
function dayPolyline(day: DayPlan): number[][] {
  const legs = day.route ?? []
  const path: number[][] = []
  for (const leg of legs) {
    const geometry = leg.path?.length
      ? leg.path
      : hasCoord(leg.from_location) && hasCoord(leg.to_location)
        ? [[leg.from_location!.longitude, leg.from_location!.latitude],
           [leg.to_location!.longitude, leg.to_location!.latitude]]
        : []
    for (const p of geometry) {
      const last = path[path.length - 1]
      if (!last || last[0] !== p[0] || last[1] !== p[1]) path.push(p)
    }
  }
  if (path.length) return path
  return daySpots(day).map((a) => [a.location.longitude, a.location.latitude])
}

async function render() {
  if (!el.value) return

  const hasAny = props.days.some((d) => dayPolyline(d).length)
  if (!hasAny) {
    if (map) map.clearMap()
    return
  }

  const AMap = await loadAmap()
  if (!map) {
    map = new AMap.Map(el.value, { zoom: 12, viewMode: '2D' })
    map.addControl(new AMap.Scale())
  }

  map.remove(overlays)
  overlays = []
  const markers: any[] = []

  props.days.forEach((day, dayIndex) => {
    const color = colorOf(dayIndex)
    const legs = day.route ?? []
    const path = dayPolyline(day)

    // ① 路线（真实道路）
    if (path.length > 1) {
      overlays.push(new AMap.Polyline({
        path,
        strokeColor: color,
        strokeWeight: 5,
        strokeOpacity: 0.85,
        lineJoin: 'round',
        showDir: true,
        isOutline: true,
        outlineColor: '#ffffff',
        borderWeight: 1,
      }))
    }

    // ② 住宿：H
    if (legs.length && hasCoord(legs[0].from_location)) {
      const m = new AMap.Marker({
        position: [legs[0].from_location!.longitude, legs[0].from_location!.latitude],
        title: legs[0].from_name,
      })
      m.setLabel({
        direction: 'top',
        offset: new AMap.Pixel(0, -2),
        content: pinHtml('amap-pin-h', 'H', '', legs[0].from_name),
      })
      overlays.push(m)
    }

    // ③ 餐饮：餐
    dayMeals(day).forEach((meal) => {
      const m = new AMap.Marker({
        position: [meal.location!.longitude, meal.location!.latitude],
        title: meal.name,
      })
      m.setLabel({
        direction: 'top',
        offset: new AMap.Pixel(0, -2),
        content: pinHtml('amap-pin-meal', '餐', '', meal.name),
      })
      overlays.push(m)
    })

    // ④ 景点：编号
    daySpots(day).forEach((a, idx) => {
      const m = new AMap.Marker({
        position: [a.location.longitude, a.location.latitude],
        title: a.name,
      })
      m.setLabel({
        direction: 'top',
        offset: new AMap.Pixel(0, -2),
        content: pinHtml('', String(idx + 1), color, a.name),
      })
      m.on('click', () => emit('pick', dayIndex, a.name))
      overlays.push(m)
      markers.push(m)
    })

    // ⑤ 每段路的距离/时间
    if (props.showLegLabels) {
      legs.forEach((leg) => {
        if (!hasCoord(leg.from_location) || !hasCoord(leg.to_location)) return
        if (!leg.distance_km) return
        const path = leg.path?.length ? leg.path : null
        const mid = path && path.length > 1
          ? path[Math.floor(path.length / 2)]
          : [(leg.from_location!.longitude + leg.to_location!.longitude) / 2,
             (leg.from_location!.latitude + leg.to_location!.latitude) / 2]
        overlays.push(new AMap.Text({
          text: `${leg.distance_km}km · ${leg.minutes}分`,
          position: mid,
          anchor: 'center',
          style: {
            'background-color': '#ffffff',
            'border': leg.path?.length ? '1px solid #dbeafe' : '1px dashed #fca5a5',
            'border-radius': '8px',
            'color': '#1f2937',
            'font-size': '11px',
            'padding': '1px 5px',
            'box-shadow': '0 1px 3px rgba(0,0,0,.12)',
          },
        }))
      })
    }
  })

  map.add(overlays)
  map.setFitView(markers.length ? markers : overlays, false, [70, 70, 70, 70])
}

onMounted(render)
watch(() => [props.days, props.colorOffset, props.showNames], render, { deep: true })
onUnmounted(() => {
  map?.destroy()
  map = null
  overlays = []
})
</script>

<template>
  <div class="plan-map-wrap">
    <div ref="el" class="plan-map" :style="{ height: height || '420px' }"></div>
    <p v-if="!days.some((d) => dayPolyline(d).length)" class="plan-map-empty">
      这些景点都没有坐标，暂时画不出路线（高德未收录该地点）
    </p>
  </div>
</template>

<style scoped>
.plan-map-wrap { position: relative; }
.plan-map {
  width: 100%;
  border-radius: 10px;
  overflow: hidden;
  background: #eef2f7;
}
.plan-map-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0;
  color: #9ca3af;
  font-size: 13px;
  background: #f9fafb;
  border: 1px dashed #e5e7eb;
  border-radius: 10px;
}
</style>

<style>
/* 标记 DOM 是高德注入的，scoped 管不到 */
.amap-pin-wrap {
  display: flex;
  align-items: center;
  gap: 4px;
}
.amap-pin {
  width: 22px;
  height: 22px;
  line-height: 20px;
  border-radius: 50%;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  text-align: center;
  border: 2px solid #fff;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.25);
  cursor: pointer;
  box-sizing: border-box;
}
/* 住宿：灰色方形 */
.amap-pin-h {
  border-radius: 6px;
  background: #4b5563;
  font-size: 11px;
  cursor: default;
}
/* 餐饮：橙色 */
.amap-pin-meal {
  border-radius: 6px;
  background: #f59e0b;
  font-size: 11px;
  cursor: default;
}
.amap-name {
  padding: 0 5px;
  border-radius: 8px;
  background: #fff;
  border: 1px solid #e5e7eb;
  color: #374151;
  font-size: 11px;
  line-height: 16px;
  white-space: nowrap;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.1);
}
</style>
