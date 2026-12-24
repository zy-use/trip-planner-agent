/**
 * 展示用的格式化函数 —— 页面和详情弹窗共用一份
 *
 * 这些函数只负责"把数据翻译成人话"，不做任何业务判断：
 * 判断（比如门票到底可不可信）在 PriceQuote.confidence 里，这里只渲染它。
 */
import type { Attraction, BudgetLine, Hotel } from './types'

/** 金额：null 显示破折号，不显示 ¥0 */
export function money(v?: number | null): string {
  return v == null ? '—' : `¥${Math.round(v)}`
}

/** 预算一行的金额：单值或区间，未收录就明说 */
export function amountOf(l: BudgetLine): string {
  if (l.confidence === 'unknown') return '未收录'
  if (l.min_value === l.max_value) return money(l.min_value)
  return `${money(l.min_value)}–${Math.round(l.max_value)}`
}

/** 门票三态：unknown=高德未收录，0=确认免费，有值=挂牌价 */
export function ticketText(a: Attraction): string {
  const q = a.ticket
  if (q) {
    if (q.confidence === 'unknown') return '门票未收录'
    if (q.value === 0) return '免费'
    if (q.value != null) {
      // conflict：高德和知识库不一致，界面上必须让用户看出来要自己核一下
      const suffix = q.confidence === 'conflict' ? '（与知识库不一致）' : ''
      return `门票 ${Math.round(q.value)} 元${suffix}`
    }
  }
  if (a.ticket_price == null) return '门票未收录'
  if (a.ticket_price === 0) return '免费'
  return `门票 ${a.ticket_price} 元`
}

export function ticketUnknown(a: Attraction): boolean {
  return a.ticket ? a.ticket.confidence === 'unknown' : a.ticket_price == null
}

/** 开放时间：带标注，全天开放不重复说"开放" */
export function openTimeText(a: Attraction): string {
  const t = a.open_time
  if (!t) return ''
  return t === '全天开放' ? '全天开放' : `开放 ${t}`
}

/** 房价：只有档位参考区间，必须标"参考" */
export function hotelPriceText(h: Hotel): string {
  const q = h.price
  if (!q || q.confidence === 'unknown') return '房价未收录'
  if (q.min_value != null && q.max_value != null) {
    return `${Math.round(q.min_value)}–${Math.round(q.max_value)} 元/晚（参考）`
  }
  return q.value != null ? `${Math.round(q.value)} 元/晚` : '房价未收录'
}

/** 餐饮人均：高德真值 */
export function mealPriceText(cost?: number | null): string {
  return cost == null ? '人均未收录' : `${Math.round(cost)} 元/人`
}

/** 日程条目类型 -> 中文 */
export const TYPE_LABEL: Record<string, string> = {
  attraction: '景点',
  lunch: '午餐',
  dinner: '晚餐',
  snack: '加餐',
  travel: '在途',
  hotel: '住宿',
  break: '休息',
}

export function typeLabel(t: string): string {
  return TYPE_LABEL[t] ?? t
}
