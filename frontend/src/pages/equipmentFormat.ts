// 설비 수집 화면(DSH-03, PRC-02) 공통 값과 표시 함수.
import type { TimelineSegment, TimelineState } from '../api/types'

// 자동 새로 고침 주기(ms). 수집 주기(기본 2초)보다 조금 길게 둔다.
export const REFRESH_MS = 5000

export function formatTime(value: string | null): string {
  if (!value) return '-'
  return new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
}

// 시각 글자를 만드는 도구는 한 번만 만든다(toLocaleTimeString은 부를 때마다 새로 만들어 구간이 수천 개면 느리다)
const CLOCK = new Intl.DateTimeFormat('sv-SE', { hour: '2-digit', minute: '2-digit' })

export function clock(value: string | number): string {
  return CLOCK.format(new Date(value))
}

// 상태 띠를 나누는 칸 수. 한 칸보다 짧은 구간은 눈으로 구분되지 않아 같은 칸끼리 묶어 그린다
const STRIP_CELLS = 300

export interface StripPiece {
  state: TimelineState
  state_name: string
  start: number
  end: number
  // 묶인 구간 수. 1이면 구간 하나 그대로다
  count: number
}

// 긴 구간은 그대로, 짧은 구간은 칸마다 하나로 묶는다. 묶은 조각의 상태는 알람이 있으면 알람, 없으면 가장 오래 이어진 상태다.
// 칸은 창의 시작이 아니라 절대 시각으로 나눈다(새로 고칠 때마다 조각이 바뀌지 않게).
export function stripPieces(segments: TimelineSegment[], width: number): StripPiece[] {
  const cell = Math.max(width / STRIP_CELLS, 1)
  const pieces: StripPiece[] = []
  let longest = 0
  let openCell: number | null = null
  for (const s of segments) {
    const start = Date.parse(s.started_at)
    const end = Date.parse(s.ended_at)
    const own = { state: s.state, state_name: s.state_name }
    const at = end - start >= cell ? null : Math.floor(start / cell)
    const last = pieces.at(-1)
    if (at === null || at !== openCell || last === undefined) {
      pieces.push({ ...own, start, end, count: 1 })
      longest = end - start
      openCell = at
      continue
    }
    last.end = end
    last.count += 1
    const wins = s.state === 'ALARM' ? last.state !== 'ALARM' : last.state !== 'ALARM' && end - start > longest
    if (wins) Object.assign(last, own)
    longest = Math.max(longest, end - start)
  }
  return pieces
}

export function formatDuration(seconds: number | null): string {
  if (seconds === null) return '-'
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  const s = seconds % 60
  if (h > 0) return `${h}시간 ${m}분`
  if (m > 0) return `${m}분 ${s}초`
  return `${s}초`
}
