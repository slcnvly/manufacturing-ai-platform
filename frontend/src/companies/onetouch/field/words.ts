import { microText, numberText, toMicro } from '../../../field/format'
import type { JobDetail } from '../../../field/types'

export const UNIT = 'EA'

// 제목 아래의 한 줄: 주문 · 제품 LOT(마감 뒤) 또는 작업지시 · 부재
export function jobSub(job: JobDetail): string {
  const { card } = job
  return [
    `주문 ${card.order_no}`,
    job.lot ? `제품 LOT ${job.lot.product_lot_no}` : `작업지시 ${card.work_order_no ?? '번호 없음'}`,
    card.line_name ?? '',
    card.rework_seq > 0 ? `재작업 ${card.rework_seq}차` : '',
  ]
    .filter(Boolean)
    .join(' · ')
}

// 부르는 쪽이 앞에 "지시"나 "절단 길이"를 붙인다
export function lengthText(job: JobDetail): string {
  return job.line ? numberText(job.line.length_mm, 'mm') : '없음'
}

// 양품 × 길이(mm) → m와, 확정된 단위중량이 있을 때만 kg. 계산은 정수(백만분의 일)로 하고 넘치는 자리는 버린다
export function goodLength(job: JobDetail): { meters: string; kilograms: string | null } | null {
  const good = toMicro(job.good_qty)
  const length = toMicro(job.line?.length_mm)
  if (good === null || length === null) return null
  const meters = (good * length) / 1_000_000_000n
  const weight = toMicro(job.spec?.unit_weight_kg_per_m)
  return { meters: microText(meters), kilograms: weight === null ? null : microText((meters * weight) / 1_000_000n) }
}
