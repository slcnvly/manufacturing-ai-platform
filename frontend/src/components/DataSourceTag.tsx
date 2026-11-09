import { Tag } from 'antd'
import type { DataEnvironment } from '../api/types'

// CLAUDE.md "데이터 출처": 가상 데이터는 행·화면 단위로 "가상 데이터"를 표시한다.
const LABELS: Record<DataEnvironment, { text: string; color: string }> = {
  synthetic: { text: '가상 데이터', color: 'orange' },
  reference: { text: '외부 참고자료', color: 'blue' },
  onetouch: { text: '원터치 실데이터', color: 'green' },
}

export function DataSourceTag({ source }: { source: DataEnvironment }) {
  const label = LABELS[source]
  return <Tag color={label.color}>{label.text}</Tag>
}
