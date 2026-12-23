import { Alert } from 'antd'
import type { DataKind } from '../api/types'

// 2026-12-23 PM 결정: 화면 표시는 없애고 내부 표식만 유지. 실제 데이터 환경에서만 띠를 그린다.
// 회사 이름은 코드에 넣지 않고 서버의 회사 프로필 값(/auth/me의 company_name)으로 받는다.
export function DataEnvironmentBanner({ kind, company = '' }: { kind: DataKind; company?: string }) {
  if (kind !== 'real') return null
  const prefix = company ? `${company} · ` : ''
  return <Alert banner type="info" title={`${prefix}실제 데이터 환경`} data-testid="data-environment" />
}
