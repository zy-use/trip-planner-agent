import { reactive } from 'vue'
import type { TripPlan } from './types'

export const store = reactive<{ plan: TripPlan | null }>({
  plan: null,
})
