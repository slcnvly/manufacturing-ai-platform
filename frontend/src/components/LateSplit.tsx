// "오늘 들어올 것 / 나갈 것"의 줄을 둘로 가른다: 예정일이 지난 줄은 "지난 예정"으로 따로 묶어 맨 위에
// 빨간색으로, 오늘 것은 그 아래에. 표 모양은 부르는 화면이 정한다(table).
import { Flex, Typography } from 'antd'
import type { ReactNode } from 'react'
import { LATE_COLOR } from './WorkBoard'

export function LateSplit<T>({ rows, isLate, table, label }: { rows: T[]; isLate: (row: T) => boolean; table: (rows: T[]) => ReactNode; label: string }) {
  const late = rows.filter(isLate)
  const today = rows.filter((row) => !isLate(row))
  if (late.length === 0) return <>{table(today)}</>
  return (
    <Flex vertical gap={8}>
      <div aria-label={`${label} 지난 예정`} style={{ borderLeft: `3px solid ${LATE_COLOR}`, paddingLeft: 8 }}>
        <Typography.Text strong style={{ color: LATE_COLOR }}>
          지난 예정 {late.length}건
        </Typography.Text>
        {table(late)}
      </div>
      {today.length > 0 && (
        <div aria-label={`${label} 오늘`}>
          <Typography.Text strong>오늘 {today.length}건</Typography.Text>
          {table(today)}
        </div>
      )}
    </Flex>
  )
}
