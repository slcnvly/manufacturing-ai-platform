import { Tag } from 'antd'
import type { DataKind } from '../api/types'

// CLAUDE.md "데이터 출처": 가상 데이터는 행·화면 단위로 "가상 데이터"를 표시한다.
const LABELS: Record<DataKind, { text: string; color: string }> = {
  synthetic: { text: '가상 데이터', color: 'orange' },
  real: { text: '실제 데이터', color: 'green' },
}

export function DataSourceTag({ source }: { source: DataKind }) {
  const label = LABELS[source]
  return <Tag color={label.color}>{label.text}</Tag>
}
