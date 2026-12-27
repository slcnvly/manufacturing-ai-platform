// 그래프의 색과 글자 모양(components/charts.tsx와 현황·KPI 화면이 함께 쓴다).
// 계열 색은 순서를 지켜 쓴다(파랑 → 주황). 상태 색은 설비 상태에만 쓰고 늘 글자와 함께 보인다.

export const COLORS = {
  blue: '#257de0',
  orange: '#f47230',
  target: '#00b894',
  muted: '#8c8c8c',
  light: '#c2c2c2',
  grid: '#e7e7e7',
  hover: 'rgba(0, 0, 0, 0.04)',
  text: '#191919',
}

export const STATE_COLORS: Record<string, string> = {
  RUN: '#0aac23',
  IDLE: '#4f93e0',
  STOP: '#8c8c8c',
  ALARM: '#dc3c3d',
  // 통신 끊김은 색 대신 빗금으로 구분한다(설비가 멈춘 것과 다르다)
  DISCONNECTED: 'repeating-linear-gradient(135deg, #ffffff 0 4px, #c2c2c2 4px 7px)',
  // 기록 없음은 띠의 바탕과 거의 같은 옅은 색(상태가 아니다)
  NO_RECORD: '#ececec',
}

export const AXIS = {
  tick: { fill: '#666666', fontSize: 12 },
  axisLine: { stroke: '#c2c2c2' },
  tickLine: false,
} as const

export const DAY_OPTIONS = [
  { value: 30, label: '최근 30일' },
  { value: 90, label: '최근 90일' },
  { value: 180, label: '최근 180일' },
  { value: 366, label: '최근 1년' },
]

// 서버의 Decimal 문자열을 천 단위 쉼표로. 소수는 둘째 자리까지 보이고 뒤의 0은 뗀다
export function numberText(value: string): string {
  const number = Number(value)
  if (value === '' || Number.isNaN(number)) return value
  return number.toLocaleString('ko-KR', { maximumFractionDigits: 2 })
}

export function toNumber(value: string | null): number | null {
  return value === null ? null : Number(value)
}

// 'YYYY-MM-DD' → 'M/D'
export function dayLabel(day: string): string {
  return `${Number(day.slice(5, 7))}/${Number(day.slice(8, 10))}`
}

export interface DayGroup<T> {
  from: string
  to: string
  label: string
  days: T[]
}

// 막대가 너무 가늘어지지 않게 62일까지는 하루, 그보다 길면 7일(1년은 30일)씩 묶는다
export function groupDays<T extends { day: string }>(days: T[]): DayGroup<T>[] {
  const size = days.length <= 62 ? 1 : days.length <= 200 ? 7 : 30
  const groups: DayGroup<T>[] = []
  // 끝(오늘)에서부터 묶어 마지막 묶음이 덜 찬 것처럼 보이지 않게 한다
  for (let end = days.length; end > 0; end -= size) {
    const part = days.slice(Math.max(0, end - size), end)
    const from = part[0].day
    const to = part[part.length - 1].day
    groups.unshift({ from, to, label: size === 1 ? dayLabel(from) : `${dayLabel(from)}~${dayLabel(to)}`, days: part })
  }
  return groups
}

// 하나라도 값이 있으면 그 합, 모두 모르면 null(0이 아니다)
export function sumKnown(values: (string | null)[]): number | null {
  const known = values.filter((v): v is string => v !== null)
  return known.length === 0 ? null : known.reduce((sum, v) => sum + Number(v), 0)
}
