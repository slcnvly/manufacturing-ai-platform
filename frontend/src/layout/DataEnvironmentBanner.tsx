import { Alert } from 'antd'
import type { DataEnvironment } from '../api/types'

// CLAUDE.md "데이터 출처": 가상 데이터와 그 결과에는 항상 "가상" 표시를 한다.
const BANNERS: Record<DataEnvironment, { title: string; type: 'warning' | 'info' }> = {
  synthetic: {
    title: '가상 데이터 환경 — 이 화면의 데이터와 결과는 가상(synthetic) 데이터 기준이며 실제 성능이 아닙니다.',
    type: 'warning',
  },
  reference: { title: '외부 참고자료 데이터 환경', type: 'info' },
  onetouch: { title: '원터치 실데이터 환경', type: 'info' },
}

export function DataEnvironmentBanner({ environment }: { environment: DataEnvironment }) {
  const banner = BANNERS[environment]
  return <Alert banner type={banner.type} title={banner.title} data-testid="data-environment" />
}
