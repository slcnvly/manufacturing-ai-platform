import type { JobDetail } from '../../../field/types'

// 제목 아래의 한 줄: 제작번호 · 수주 · 부위
export function jobSub(job: JobDetail): string {
  const { card } = job
  return [
    `제작 ${card.work_order_no ?? '번호 없음'}`,
    `수주 ${card.order_no}`,
    card.part ? `부위 ${card.part}` : '',
    card.rework_seq > 0 ? `재작업 ${card.rework_seq}차` : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
