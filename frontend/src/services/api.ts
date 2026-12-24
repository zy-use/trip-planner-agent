import axios from 'axios'
import type { QaResponse, ReviseResponse, TripPlan, TripPlanRequest } from '../types'

const api = axios.create({
  baseURL: '/api',
  timeout: 180000,
})

export async function generateTripPlan(request: TripPlanRequest): Promise<TripPlan> {
  const { data } = await api.post<TripPlan>('/trip/plan', request)
  return data
}

/** 离线示例行程：不花 Key、不联网，只用来验证页面渲染 */
export async function getDemoPlan(): Promise<TripPlan> {
  const { data } = await api.get<TripPlan>('/trip/demo')
  return data
}

/**
 * 基于当前方案改一天
 * 后端要跑一次模型 + 可能的高德查询 + 路径规划，所以给足超时
 */
export async function revisePlan(
  plan: TripPlan,
  dayIndex: number,
  instruction: string,
): Promise<ReviseResponse> {
  const { data } = await api.post<ReviseResponse>(
    '/trip/revise',
    { plan, day_index: dayIndex, instruction },
    { timeout: 180000 },
  )
  return data
}

/**
 * 知识库问答
 * 只查本地卡片，返回带引用的答案；知识库没收录时 used_knowledge_base=false
 */
export async function askQuestion(question: string, city?: string): Promise<QaResponse> {
  const { data } = await api.post<QaResponse>(
    '/qa/ask',
    { question, city: city ?? null },
    { timeout: 90000 },
  )
  return data
}
