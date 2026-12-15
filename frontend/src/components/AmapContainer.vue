<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'
import type { Attraction } from '../types'

const props = defineProps<{
  attractions: Attraction[]
  height?: string
}>()

const el = ref<HTMLDivElement | null>(null)
let map: any = null
let markers: any[] = []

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

async function renderMap() {
  const pts = props.attractions.filter(
    (a) => a.location && a.location.longitude && a.location.latitude,
  )
  if (!el.value || pts.length === 0) return

  const AMap = await loadAmap()

  if (!map) {
    map = new AMap.Map(el.value, { zoom: 12, viewMode: '2D' })
    map.addControl(new AMap.Scale())
  }

  map.remove(markers)
  markers = pts.map((a) => {
    const marker = new AMap.Marker({
      position: [a.location.longitude, a.location.latitude],
      title: a.name,
    })
    marker.setLabel({
      direction: 'top',
      offset: new AMap.Pixel(0, -2),
      content: `<div class="amap-label">${a.name}</div>`,
    })
    return marker
  })

  map.add(markers)
  map.setFitView(markers, false, [60, 60, 60, 60])
}

onMounted(renderMap)
watch(() => props.attractions, renderMap, { deep: true })
onUnmounted(() => {
  map?.destroy()
  map = null
  markers = []
})
</script>

<template>
  <div class="map-wrap">
    <div ref="el" class="map" :style="{ height: height || '300px' }"></div>
    <p
      v-if="!attractions.some((a) => a.location && a.location.longitude)"
      class="map-empty"
    >
      这一天没有带坐标的景点，无法绘制地图
    </p>
  </div>
</template>

<style scoped>
.map-wrap { position: relative; margin: 10px 0; }
.map { width: 100%; border-radius: 10px; overflow: hidden; background: #eef2f7; }
.map-empty {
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
/* 标记文字要全局样式，因为 DOM 是高德注入的，scoped 管不到 */
.amap-label {
  padding: 2px 8px;
  border-radius: 12px;
  background: #2563eb;
  color: #fff;
  font-size: 12px;
  white-space: nowrap;
  box-shadow: 0 2px 6px rgba(0, 0, 0, 0.2);
}
</style>
