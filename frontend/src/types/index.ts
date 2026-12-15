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
  confidence: 'confirmed' | 'static' | 'estimated' | 'unknown'
  note: string
}

export interface Attraction {
  name: string
  address: string
  location: Location
  visit_duration: number
  description: string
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
}

export interface TripPlanRequest {
  city: string
  start_date: string
  end_date: string
  days: number
  preferences: string
  budget: string
  transportation: string
  accommodation: string
}