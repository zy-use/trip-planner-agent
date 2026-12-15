import axios from 'axios'
import type { TripPlan, TripPlanRequest } from '../types'

const api = axios.create({
  baseURL: '/api',
  timeout: 180000,
})

export async function generateTripPlan(request: TripPlanRequest): Promise<TripPlan> {
  const { data } = await api.post<TripPlan>('/trip/plan', request)
  return data
}
