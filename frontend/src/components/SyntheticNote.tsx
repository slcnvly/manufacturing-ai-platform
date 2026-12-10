// 화면 안의 "가상 데이터" 표시: 한 줄짜리 띠. 맨 위의 노란 띠가 이미 있으므로 화면마다 큰 상자를
// 또 두지 않고(표가 위로 올라온다), 이 화면의 값이 무엇인지만 한 줄로 적는다. 표시 자체는 없애지 않는다.
import { Alert } from 'antd'
import type { ReactNode } from 'react'

export function SyntheticNote({ text, style }: { text: ReactNode; style?: React.CSSProperties }) {
  return (
    <Alert
      type="warning"
      showIcon
      style={{ paddingBlock: 4, ...style }}
      title={
        <>
          <b>가상 데이터</b> · {text}
        </>
      }
    />
  )
}
