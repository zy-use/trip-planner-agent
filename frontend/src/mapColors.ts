/** 每天一种颜色，地图路线和下面的图例共用同一套色值 */
export const DAY_COLORS = [
  '#2563eb', // 蓝
  '#059669', // 绿
  '#d97706', // 橙
  '#7c3aed', // 紫
  '#dc2626', // 红
  '#0891b2', // 青
  '#be185d', // 洋红
]

export function dayColor(index: number): string {
  return DAY_COLORS[index % DAY_COLORS.length]
}
