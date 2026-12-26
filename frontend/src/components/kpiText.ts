// KPI 화면(KPI-01, KPI-02)의 한 줄 요약과 자료 범위. 서버가 계산한 값의 크기만 비교한다.

export interface KpiValue {
  name: string
  current: string | null
  target: string | null
  direction: 'lower' | 'higher'
}

export function reachedTarget(kpi: KpiValue): boolean | null {
  if (kpi.current === null || kpi.target === null) return null
  return kpi.direction === 'lower' ? Number(kpi.current) <= Number(kpi.target) : Number(kpi.current) >= Number(kpi.target)
}

export function kpiSummary(kpis: KpiValue[]): string {
  const judged = kpis.filter((k) => reachedTarget(k) !== null)
  if (judged.length === 0) {
    return kpis.some((k) => k.current !== null) ? '목표값을 정한 KPI가 없습니다.' : '이 기간의 자료가 없습니다.'
  }
  const left = judged.filter((k) => reachedTarget(k) === false).map((k) => k.name)
  const reached = `목표와 비교한 KPI ${judged.length}개 가운데 ${judged.length - left.length}개가 목표를 이뤘습니다.`
  if (left.length === 0) return reached
  return `${reached} 남은 것은 ${left.slice(0, 3).join(', ')}${left.length > 3 ? ` 외 ${left.length - 3}개` : ''}입니다.`
}

// 월별 값이 있는 첫 달과 마지막 달
export function monthBasis(monthly: { month: string }[], count: number) {
  return { date_from: monthly[0]?.month ?? null, date_to: monthly[monthly.length - 1]?.month ?? null, count }
}
