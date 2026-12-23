import { Tag } from 'antd'
import type { DataKind } from '../api/types'

// 2026-12-23 PM 결정: 화면 표시는 없애고 내부 표식만 유지. 실제 데이터일 때만 표시한다.
export function DataSourceTag({ source }: { source: DataKind }) {
  if (source !== 'real') return null
  return <Tag color="green">실제 데이터</Tag>
}
