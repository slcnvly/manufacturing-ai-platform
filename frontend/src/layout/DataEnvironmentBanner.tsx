import { Alert } from 'antd'
import type { DataKind } from '../api/types'

// CLAUDE.md "데이터 출처": 가상 데이터와 그 결과에는 항상 "가상" 표시를 한다.
// 회사 이름은 코드에 넣지 않고 서버의 회사 프로필 값(/auth/me의 company_name)으로 받는다.
function bannerOf(kind: DataKind, company: string): { title: string; type: 'warning' | 'info' } {
  const prefix = company ? `${company} · ` : ''
  if (kind === 'synthetic') {
    return {
      title: `${prefix}가상 데이터 환경 — 이 화면의 데이터와 결과는 가상(synthetic) 데이터 기준이며 실제 성능이 아닙니다.`,
      type: 'warning',
    }
  }
  return { title: `${prefix}실제 데이터 환경`, type: 'info' }
}

export function DataEnvironmentBanner({ kind, company = '' }: { kind: DataKind; company?: string }) {
  const banner = bannerOf(kind, company)
  return <Alert banner type={banner.type} title={banner.title} data-testid="data-environment" />
}
