<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { generateTripPlan, getDemoPlan } from '../services/api'
import { store } from '../store'
import type { TripPlanRequest } from '../types'

const router = useRouter()
const loading = ref(false)
const elapsed = ref(0)
const errorMsg = ref('')

/** 指定景点：一行一个（逗号/顿号也认）。留空就退回"全自动推荐"模式 */
const mustVisitText = ref('')
const autoFill = ref(true)

const form = reactive<TripPlanRequest>({
  city: '成都',
  start_date: '2026-12-15',
  end_date: '2026-12-17',
  days: 3,
  arrival_time: '',
  departure_time: '',
  preferences: '历史文化',
  budget: '中等',
  transportation: '公共交通',
  accommodation: '经济型酒店',
})

function parseMustVisit(): string[] {
  return mustVisitText.value
    .split(/[\n\r,，、;；]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

async function handleSubmit() {
  loading.value = true
  errorMsg.value = ''
  elapsed.value = 0

  const timer = setInterval(() => {
    elapsed.value += 1
  }, 1000)

  try {
    store.plan = await generateTripPlan({
      ...form,
      // 空字符串要转 null：后端按"没填"处理，而不是当成 00:00
      arrival_time: form.arrival_time || null,
      departure_time: form.departure_time || null,
      must_visit: parseMustVisit(),
      auto_fill: autoFill.value,
    })
    router.push('/result')
  } catch (e: any) {
    errorMsg.value = e?.response?.data?.detail || e?.message || '生成失败'
  } finally {
    clearInterval(timer)
    loading.value = false
  }
}

/** 不花 Key 先看渲染效果：用后端写死的样例数据 */
async function loadDemo() {
  loading.value = true
  errorMsg.value = ''
  try {
    store.plan = await getDemoPlan()
    router.push('/result')
  } catch (e: any) {
    errorMsg.value = e?.response?.data?.detail || e?.message || '示例数据加载失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="page">
    <h1>智能旅行助手</h1>
    <p class="sub">AI 生成个性化行程 · 数据来自高德地图</p>

    <form class="card" @submit.prevent="handleSubmit">
      <label>目的地城市
        <input v-model="form.city" required />
      </label>

      <div class="row">
        <label>开始日期
          <input v-model="form.start_date" type="date" required />
        </label>
        <label>结束日期
          <input v-model="form.end_date" type="date" required />
        </label>
        <label>天数
          <input v-model.number="form.days" type="number" min="1" max="30" />
        </label>
      </div>

      <div class="row">
        <label>第一天到达时间（可选）
          <input v-model="form.arrival_time" type="time" />
        </label>
        <label>最后一天返程时间（可选）
          <input v-model="form.departure_time" type="time" />
        </label>
      </div>
      <p class="hint-line">
        填了会按"到达后预留 1.5 小时进城"和"返程提前 2 小时到站"来压缩第一天/最后一天，
        不填则按整天安排
      </p>

      <label>偏好
        <input v-model="form.preferences" placeholder="如：历史文化、自然风光" />
      </label>

      <label>
        指定必去景点（可选，一行一个；留空则由系统推荐）
        <textarea
          v-model="mustVisitText"
          rows="3"
          placeholder="如：武侯祠&#10;杜甫草堂&#10;大熊猫繁育研究基地"
        ></textarea>
      </label>
      <label class="check">
        <input v-model="autoFill" type="checkbox" />
        指定景点不够排满时，自动补充同城推荐
      </label>

      <div class="row">
        <label>预算档位
          <select v-model="form.budget">
            <option>经济</option>
            <option>中等</option>
            <option>舒适</option>
          </select>
        </label>
        <label>交通方式
          <select v-model="form.transportation">
            <option>公共交通</option>
            <option>自驾</option>
            <option>步行</option>
          </select>
        </label>
        <label>住宿类型
          <select v-model="form.accommodation">
            <option>经济型酒店</option>
            <option>民宿</option>
            <option>高档酒店</option>
          </select>
        </label>
      </div>

      <button type="submit" :disabled="loading">
        {{ loading ? `正在规划… 已等待 ${elapsed} 秒` : '开始规划' }}
      </button>

      <button type="button" class="ghost" :disabled="loading" @click="loadDemo">
        先看示例行程（不消耗额度）
      </button>

      <p v-if="errorMsg" class="err">请求失败：{{ errorMsg }}</p>
      <p v-if="loading" class="hint">首次请求较慢，MCP 服务需要几秒启动</p>
    </form>
  </div>
</template>

<style scoped>
.page {
  max-width: 720px;
  margin: 40px auto;
  padding: 0 16px;
  font-family: system-ui, "Microsoft YaHei", sans-serif;
}
h1 { margin-bottom: 4px; }
.sub { color: #666; margin-top: 0; }
.card {
  background: #fff;
  border: 1px solid #e5e7eb;
  border-radius: 12px;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.row { display: flex; gap: 12px; }
.row label { flex: 1; }
label {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 14px;
  color: #374151;
}
input, select {
  padding: 8px 10px;
  border: 1px solid #d1d5db;
  border-radius: 8px;
  font-size: 14px;
}
textarea {
  padding: 8px 10px;
  border: 1px solid #d1d5db;
  border-radius: 8px;
  font-size: 14px;
  font-family: inherit;
  resize: vertical;
}
label.check {
  flex-direction: row;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #4b5563;
}
label.check input { width: auto; }
button {
  padding: 12px;
  border: 0;
  border-radius: 8px;
  background: #2563eb;
  color: #fff;
  font-size: 15px;
  cursor: pointer;
}
button:disabled { background: #93c5fd; cursor: wait; }
button.ghost {
  background: #fff;
  color: #2563eb;
  border: 1px solid #bfdbfe;
}
button.ghost:disabled { color: #93c5fd; border-color: #dbeafe; background: #fff; cursor: wait; }
.err { color: #dc2626; margin: 0; }
.hint { color: #6b7280; font-size: 13px; margin: 0; }
.hint-line { color: #9ca3af; font-size: 12px; margin: -6px 0 0; line-height: 1.6; }
</style>
