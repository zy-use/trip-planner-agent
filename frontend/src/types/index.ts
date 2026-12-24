export interface Location {
  longitude: number
  latitude: number
}

/** 一条价格：值和口径一起带，前端才知道这是"查到的"还是"估的" */
export interface PriceQuote {
  value?: number | null
  min_value?: number | null
  max_value?: number | null
  basis: string
  source: string
  /** conflict = 高德与知识库不一致（已按高德，需人工核对） */
  confidence: 'confirmed' | 'static' | 'estimated' | 'unknown' | 'conflict'
  note: string
}

export interface Attraction {
  name: string
  address: string
  location: Location
  visit_duration: number
  description: string
  /** 是否用户指定的必去景点 */
  user_specified?: boolean
  /** 是否室内景点（雨天排前面） */
  indoor?: boolean
  category?: string | null
  rating?: number | null
  image_url?: string | null
  open_time?: string | null
  open_time_note?: string | null
  ticket_price?: number | null
  ticket?: PriceQuote | null
}

export interface Meal {
  type: string
  name: string
  address?: string | null
  location?: Location | null
  description?: string | null
  rating?: number | null
  distance?: string
  estimated_cost?: number | null
  price?: PriceQuote | null
}

export interface Hotel {
  name: string
  address: string
  price_range: string
  rating: string
  distance: string
  business_area: string
  type: string
  location?: Location | null
  estimated_cost?: number | null
  price?: PriceQuote | null
}

export interface BudgetLine {
  item: string
  min_value: number
  max_value: number
  basis: string
  confidence: 'confirmed' | 'estimated' | 'unknown'
}

export interface Budget {
  lines: BudgetLine[]
  confirmed_total: number
  estimated_min: number
  estimated_max: number
  coverage: string
  note: string
}

export interface WeatherInfo {
  date: string
  day_weather: string
  night_weather: string
  day_temp: number
  night_temp: number
  wind_direction: string
  wind_power: string
}

export type DayItemType =
  | 'attraction'
  | 'lunch'
  | 'dinner'
  | 'snack'
  | 'travel'
  | 'hotel'
  | 'break'

/** 日程里的一条：几点到几点、在哪、干什么 */
export interface DayItem {
  type: DayItemType
  start: string
  end: string
  title: string
  name: string
  address: string
  location?: Location | null
  duration_min: number
  distance_km?: number | null
  note: string
}

export interface DayPlan {
  date: string
  day_index: number
  description: string
  transportation: string
  accommodation: string
  hotel?: Hotel | null
  hotels?: Hotel[]
  attractions: Attraction[]
  meals: Meal[]
  /** 后端 scheduler 算出来的时间轴；老数据可能没有 */
  items?: DayItem[]
  /** 当天逐段路线（含从酒店出发、返回酒店） */
  route?: RouteLeg[]
  /** 当天里程/在途等汇总 */
  metrics?: DayMetrics | null
  /** 排程依据：里程、在途时长、未安排的原因 */
  schedule_note?: string
}

/** 一段路：从哪到哪、多远、多久 */
export interface RouteLeg {
  from_name: string
  from_location?: Location | null
  to_name: string
  to_location?: Location | null
  distance_km: number
  minutes: number
  /** 高德返回的真实道路折线 [[经度,纬度],...]；空 = 只有两端直连 */
  path?: number[][]
  /** 步行 / 驾车 / 公交 */
  mode?: string
  /** amap=高德实测路径；straight=直线估算 */
  source?: 'amap' | 'straight'
}

/** 一天的量：走多远、路上多久、最长一程多远 */
export interface DayMetrics {
  distance_km: number
  travel_minutes: number
  visit_minutes: number
  max_leg_km: number
  attractions: number
}

export interface TripPlan {
  city: string
  start_date: string
  end_date: string
  days: DayPlan[]
  weather_info: WeatherInfo[]
  overall_suggestions: string
  suggestions: string[]
  budget?: Budget | null
  /** 没能满足或需要提示用户的事项，如"某景点未找到，已跳过" */
  warnings?: string[]
  /** 生成这份计划时的原始请求（改单时复用） */
  request?: TripPlanRequest | null
}

/** 改单结果：调整后的完整行程 + 实际改动 + 一句话回复 */
export interface ReviseResponse {
  plan: TripPlan
  changes: string[]
  reply: string
}

/** 知识库问答的引用卡片 */
export interface QaCitation {
  name: string
  city: string
  source: string
  updated: string
  score: number
}

export interface QaResponse {
  answer: string
  citations: QaCitation[]
  /** false 表示知识库没检索到，answer 是固定话术 */
  used_knowledge_base: boolean
}

export interface TripPlanRequest {
  city: string
  start_date: string
  end_date: string
  days: number
  /** 第一天到达时间 HH:MM（外地游客常见：中午/下午到） */
  arrival_time?: string | null
  /** 最后一天返程时间 HH:MM（按提前 2 小时到站倒推） */
  departure_time?: string | null
  preferences: string
  budget: string
  transportation: string
  accommodation: string
  /** 用户指定的必去景点；为空则由系统推荐 */
  must_visit?: string[]
  /** 指定景点不够排满时，是否允许补充推荐 */
  auto_fill?: boolean
}
