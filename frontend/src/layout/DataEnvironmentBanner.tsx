import { Alert } from 'antd'
import type { DataEnvironment } from '../api/types'

// CLAUDE.md "데이터 출처": 가상 데이터와 그 결과에는 항상 "가상" 표시를 한다.
// reference 환경의 자료 출처 이름(회사 이름)은 코드에 넣지 않고 서버 설정값(/auth/me)으로 받는다.
function bannerOf(environment: DataEnvironment, label: string): { title: string; type: 'warning' | 'info' } {
  if (environment === 'synthetic') {
    return {
      title: '가상 데이터 환경 — 이 화면의 데이터와 결과는 가상(synthetic) 데이터 기준이며 실제 성능이 아닙니다.',
      type: 'warning',
    }
  }
  if (environment === 'reference') {
    return {
      title: `${label ? `참고 데이터(${label})` : '참고 데이터'} — 외부 기업 참고자료 기준이며 납품 대상 실데이터가 아닙니다.`,
      type: 'info',
    }
  }
  return { title: '원터치 실데이터 환경', type: 'info' }
}

export function DataEnvironmentBanner({ environment, label = '' }: { environment: DataEnvironment; label?: string }) {
  const banner = bannerOf(environment, label)
  return <Alert banner type={banner.type} title={banner.title} data-testid="data-environment" />
}
