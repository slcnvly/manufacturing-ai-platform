// 설비 수집 화면(DSH-03, PRC-02) 공통 컴포넌트: 상태 표시.
import { Tag } from 'antd'
import type { EquipmentState } from '../api/types'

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
