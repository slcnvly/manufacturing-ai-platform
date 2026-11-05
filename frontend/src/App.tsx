import { useEffect, useState } from 'react'

type HealthState = 'loading' | 'ok' | 'error'

const LABELS: Record<HealthState, string> = {
  loading: '확인 중…',
  ok: '정상',
  error: '실패',
}

function isHealthyBody(body: unknown): boolean {
  return (
    typeof body === 'object' &&
    body !== null &&
    'status' in body &&
    body.status === 'ok' &&
    'database' in body &&
    body.database === 'ok'
  )
}

// 백엔드 주소를 하드코딩하지 않고 상대 경로만 호출한다(Vite proxy가 전달).
// 네트워크 오류와 503(또는 그 밖의 비정상 응답)은 모두 '실패'로 처리한다.
async function fetchHealth(signal: AbortSignal): Promise<HealthState> {
  try {
    const response = await fetch('/api/health', { signal })
    if (!response.ok) {
      return 'error'
    }
    const body: unknown = await response.json()
    return isHealthyBody(body) ? 'ok' : 'error'
  } catch {
    return 'error'
  }
}

function App() {
  const [state, setState] = useState<HealthState>('loading')

  useEffect(() => {
    const controller = new AbortController()
    void fetchHealth(controller.signal).then((result) => {
      if (!controller.signal.aborted) {
        setState(result)
      }
    })
    return () => {
      controller.abort()
    }
  }, [])

  return (
    <main style={{ fontFamily: 'sans-serif', padding: '2rem' }}>
      <h1>시스템 상태</h1>
      <p data-testid="health-status">
        API / 데이터베이스: <strong>{LABELS[state]}</strong>
      </p>
    </main>
  )
}

export default App
