// 리드타임 KPI 한 칸: 현재값(평균), 기준값·목표값, 대상 건수와 빠진 건수 (KPI-01, HUB-03).
// 값은 서버의 Decimal 문자열을 그대로 보여 준다. 대상이 0건이면 "값 없음"(0으로 보이지 않게).
import { Card, Flex, Statistic, Tag, Typography } from 'antd'

export interface LeadTimeTileProps {
  name: string
  averageHours: string | null
  baselineHours: string | null
  targetHours: string | null
  count: number
  excludedCount: number
  synthetic: boolean
}

function grouped(value: string): string {
  const [intPart, frac] = value.split('.')
  return `${intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}${frac ? `.${frac}` : ''}`
}

function hours(value: string | null): string {
  return value === null ? '없음' : `${grouped(value)}시간`
}

// 비교는 표시용 판단뿐이다(낮을수록 좋다). 값이 없으면 판단하지 않는다.
function Verdict({ average, baseline, target }: { average: string | null; baseline: string | null; target: string | null }) {
  if (average === null) return <Tag>판단 안 함</Tag>
  const value = Number(average)
  if (target !== null && value <= Number(target)) return <Tag color="green">목표 달성</Tag>
  if (baseline !== null && value <= Number(baseline)) return <Tag color="blue">기준 이내, 목표 미달</Tag>
  if (baseline !== null) return <Tag color="red">기준보다 김</Tag>
  return <Tag>기준값 없음</Tag>
}

export function LeadTimeTile(props: LeadTimeTileProps) {
  return (
    <Card size="small" title={props.name} extra={props.synthetic ? <Tag color="orange">가상 데이터</Tag> : null}>
      <Flex vertical gap={8}>
        <Statistic
          title="현재값(평균)"
          value={props.averageHours === null ? '값 없음' : grouped(props.averageHours)}
          suffix={props.averageHours === null ? undefined : '시간'}
        />
        <Verdict average={props.averageHours} baseline={props.baselineHours} target={props.targetHours} />
        <Typography.Text>
          기준 {hours(props.baselineHours)} · 목표 {hours(props.targetHours)}
        </Typography.Text>
        <Typography.Text type="secondary">
          대상 {props.count}건 · 시각 누락 등으로 빠진 건 {props.excludedCount}건
        </Typography.Text>
      </Flex>
    </Card>
  )
}
