// 설비 수집 화면(DSH-03, PRC-02) 공통 값과 표시 함수.

// 자동 새로 고침 주기(ms). 수집 주기(기본 2초)보다 조금 길게 둔다.
export const REFRESH_MS = 5000

export function formatTime(value: string | null): string {
  if (!value) return '-'
  return new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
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
