// Autodesk 비교 화면 두 곳(도면 항목 / 현장 부재 목록)이 함께 쓰는 말과 표시.
export const AUTODESK_KEY = ['qte', 'autodesk'] as const

// 비교 화면을 보여 주는가(서버의 연결 상태 사유). 이 기능을 쓰지 않는 회사, 꺼 둔 서버, 키가 없는 서버에서는
// 메뉴도 안내도 보이지 않는다. 키를 넣고 켜면 나타난다.
const HIDDEN = new Set(['not_offered', 'disabled', 'no_key'])
export function autodeskShown(reason: string | null): boolean {
  return reason === null || !HIDDEN.has(reason)
}

export const RUN_STATUS: Record<string, { text: string; color: string }> = {
  queued: { text: '기다리는 중', color: 'default' },
  running: { text: '읽는 중', color: 'processing' },
  ok: { text: '읽음', color: 'green' },
  error: { text: '실패', color: 'red' },
  skipped: { text: '읽지 않음', color: 'orange' },
}
const REASON: Record<string, string> = {
  quota: '이번 달에 쓸 수 있는 무료 처리 시간을 다 썼습니다',
  auth: '키가 맞지 않습니다',
  rate_limited: 'Autodesk가 요청이 많다며 거절했습니다',
  timeout: '정해진 시간 안에 끝나지 않았습니다',
  stale: '처리 도중에 멈췄습니다',
  connect: 'Autodesk 서버에 닿지 않았습니다',
}

export function runReason(code: string): string {
  return REASON[code] ?? `읽지 못했습니다(${code})`
}

export function minutes(seconds: string): string {
  return `${Math.round(Number(seconds) / 60)}분`
}

export function percent(part: number, whole: number): string {
  return whole === 0 ? '-' : `${part} / ${whole} (${Math.round((part / whole) * 100)}%)`
}
