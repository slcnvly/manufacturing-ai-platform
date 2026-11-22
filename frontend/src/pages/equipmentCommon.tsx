// 설비 수집 화면(DSH-03, PRC-02) 공통 컴포넌트: 상태 표시, 가상 데이터 안내.
import { Alert, Tag } from 'antd'
import type { DataKind, EquipmentState } from '../api/types'

// 상태는 색만으로 구분하지 않고 항상 글자를 함께 보여준다.
const STATE_COLOR: Record<EquipmentState, string> = {
  RUN: 'green',
  IDLE: 'blue',
  STOP: 'default',
  ALARM: 'red',
}

export function StateTag({ state, label }: { state: EquipmentState; label: string }) {
  return <Tag color={STATE_COLOR[state]}>{label}</Tag>
}

export function SyntheticNotice({ kind }: { kind: DataKind }) {
  if (kind !== 'synthetic') return null
  return (
    <Alert
      type="warning"
      showIcon
      title="가상 데이터"
      description="이 화면의 값은 가상 설비(시뮬레이터)가 만든 데이터이며 실제 설비의 가동 실적이 아닙니다."
    />
  )
}
