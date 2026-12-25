// 설비 값(REQ-IOT): 펀칭 라인이 보낸 수량·속도·코일 코드를 이 작업지시의 것만 보여 준다.
// 저장은 작업자가 확인하고 누를 때만 한다. 연결되지 않았거나 수집이 늦으면 값을 내지 않는다(손 입력).
import { useQuery } from '@tanstack/react-query'
import type { ExtStatusLine, ExtStatusLinesPage } from '../../../api/types'
import { useMe } from '../../../auth/context'
import { fieldFetch } from '../../../field/api'
import type { JobDetail } from '../../../field/types'

const same = (a: string | null, b: string | null) => a !== null && b !== null && a.trim().toLowerCase() === b.trim().toLowerCase()

// 지금 쓸 수 있는 값인가: 라인이 살아 있고, 수집 시각이 있고, 정해 둔 시간보다 오래되지 않았다
export function usable(line: ExtStatusLine, page: ExtStatusLinesPage, now: number): boolean {
  if (!page.connected || line.halted || line.status === 'disconnected' || line.status === 'unknown') return false
  if (line.collected_at === null) return false
  return now - Date.parse(line.collected_at) <= page.stale_after_seconds * 1000
}

export interface EquipmentState {
  // 이 작업지시를 하고 있는 라인의 지금 값. 없으면 손으로 넣는다
  line: ExtStatusLine | null
  // 값을 다시 읽는다. 자동 로그아웃이 되도록 일정 간격으로 부르지 않고, 화면을 열 때와 누를 때만 부른다
  reload: () => Promise<ExtStatusLine | null>
  loading: boolean
}

export function useEquipment(job: JobDetail): EquipmentState {
  const me = useMe()
  const query = useQuery({
    queryKey: ['field', 'equipment'],
    // 서버 시각으로 견준다(태블릿의 시계가 틀릴 수 있다)
    queryFn: async () => {
      const [page, today] = await Promise.all([fieldFetch<ExtStatusLinesPage>('/dsh/ext-status/lines'), fieldFetch<JobDetail>(`/field/jobs/${job.id}`)])
      return { page, now: Date.parse(today.server_time) }
    },
    enabled: me.ext_status && me.permissions.DSH !== undefined,
    staleTime: 0,
  })
  const pick = (data: typeof query.data): ExtStatusLine | null =>
    data?.page.lines.find((line) => same(line.job_no, job.card.work_order_no) && usable(line, data.page, data.now)) ?? null
  return {
    line: query.isError ? null : pick(query.data),
    reload: async () => {
      const result = await query.refetch()
      return result.isError ? null : pick(result.data)
    },
    loading: query.isFetching,
  }
}
