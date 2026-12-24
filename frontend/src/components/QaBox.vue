<script setup lang="ts">
/**
 * 问一句：调本地知识库（卡片 + BM25），答案带引用
 *
 * 为什么要单独一个组件：
 *   问答和"行程"是两件事——行程是结构化数据，问答是一段文字。
 *   放在同一个组件里会让 Result.vue 继续膨胀，而且首页以后也可能要入口。
 *
 * 三个状态要分清（用户最容易被骗的地方）：
 *   used_knowledge_base = true   -> 答案来自卡片，展示引用
 *   used_knowledge_base = false  -> 知识库没收录，用中性样式说明，不让它看起来像"答案"
 *   请求失败                     -> 红色提示，不要伪装成"没收录"
 */
import { ref } from 'vue'
import { askQuestion } from '../services/api'
import type { QaResponse } from '../types'

const props = defineProps<{ city?: string }>()

const question = ref('')
const loading = ref(false)
const result = ref<QaResponse | null>(null)
const errorMsg = ref('')

/** 快捷提问：让用户知道"这里能问什么"，比空输入框友好 */
const QUICK = ['要提前预约吗', '下雨天怎么安排', '一天排几个景点合适', '这里有什么可看的']

async function ask(text?: string) {
  const q = (text ?? question.value).trim()
  if (!q || loading.value) return
  question.value = q
  loading.value = true
  errorMsg.value = ''
  result.value = null
  try {
    result.value = await askQuestion(q, props.city)
  } catch (e: any) {
    errorMsg.value = e?.response?.data?.detail || e?.message || '请求失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="card qa">
    <div class="qa-head">
      <h3>问一句</h3>
      <span class="qa-sub">只查本地知识库，答不上来会直说</span>
    </div>

    <div class="quick">
      <button
        v-for="q in QUICK"
        :key="q"
        type="button"
        class="qbtn"
        :disabled="loading"
        @click="ask(q)"
      >{{ q }}</button>
    </div>

    <form class="qa-form" @submit.prevent="ask()">
      <input
        v-model="question"
        :disabled="loading"
        placeholder="例如：武侯祠需要提前预约吗？青城山一天够吗？"
      />
      <button type="submit" class="primary" :disabled="loading || !question.trim()">
        {{ loading ? '查询中…' : '提问' }}
      </button>
    </form>

    <p v-if="errorMsg" class="err">请求失败：{{ errorMsg }}</p>

    <div v-if="result" class="answer" :class="{ muted: !result.used_knowledge_base }">
      <p class="answer-text">{{ result.answer }}</p>
      <div v-if="result.citations.length" class="cites">
        <span class="cites-label">引用：</span>
        <span v-for="(c, i) in result.citations" :key="i" class="cite">
          {{ c.name }}
          <em v-if="c.city">· {{ c.city }}</em>
          <em v-if="c.updated">· {{ c.updated }}</em>
        </span>
      </div>
      <p v-else class="no-cite">没有引用到任何卡片：这条回答不是知识库给的。</p>
    </div>
  </div>
</template>

<style scoped>
.qa-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.qa-head h3 { margin: 0 0 8px; }
.qa-sub { font-size: 12px; color: #9ca3af; }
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
.qa-form { display: flex; gap: 8px; }
.qa-form input {
  flex: 1;
  min-width: 0;
  padding: 9px 12px;
  border: 1px solid #d1d5db;
  border-radius: 8px;
  font: inherit;
  font-size: 14px;
}
.qa-form input:disabled { background: #f9fafb; }
.primary {
  flex: 0 0 auto;
  padding: 9px 18px;
  border: 0;
  border-radius: 8px;
  background: #2563eb;
  color: #fff;
  font-size: 14px;
  cursor: pointer;
}
.primary:disabled { background: #93c5fd; cursor: wait; }
.err { color: #dc2626; margin: 8px 0 0; font-size: 13px; }
.answer {
  margin-top: 12px;
  padding: 12px 14px;
  border-radius: 10px;
  background: #f8fbff;
  border: 1px solid #dbeafe;
}
.answer.muted { background: #f9fafb; border-color: #e5e7eb; }
.answer-text { margin: 0; font-size: 14px; line-height: 1.75; color: #1f2937; white-space: pre-wrap; }
.cites { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-top: 10px; }
.cites-label { font-size: 12px; color: #6b7280; }
.cite {
  font-size: 12px;
  color: #1d4ed8;
  background: #fff;
  border: 1px solid #dbeafe;
  border-radius: 9px;
  padding: 1px 8px;
}
.cite em { font-style: normal; color: #9ca3af; }
.no-cite { margin: 8px 0 0; font-size: 12px; color: #9ca3af; }
</style>
