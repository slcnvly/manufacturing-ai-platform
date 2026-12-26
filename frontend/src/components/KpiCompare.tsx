// KPI 하나: 기준값·현재값·목표값 비교 막대, 목표까지 남은 값, 월별 추이와 목표선 (KPI-01, KPI-02).
// 값은 서버가 계산한 것이다. 현재값이 없으면 "자료 없음"이고 목표와 비교하지 않는다.
import { Card, Col, Empty, Flex, Row, Tag, Typography } from 'antd'
import type { ReactNode } from 'react'
import { COLORS, numberText, toNumber } from './chartFormat'
import { BasisNote, TrendLine } from './charts'

export interface KpiCompareProps {
  name: string
  title?: ReactNode
  currentLabel: string
  unit: string
  current: string | null
  baseline: string | null
  target: string | null
  direction: 'lower' | 'higher'
  monthly: { month: string; value: string }[]
  // 계산에 쓴 건수 등 작은 글
  note: string
  basis?: { date_from: string | null; date_to: string | null; count: number }
}

function gapText({ current, target, unit, direction }: KpiCompareProps): { text: string; done: boolean | null } {
  if (current === null) return { text: '현재값이 없어 비교하지 않습니다.', done: null }
  if (target === null) return { text: '목표값을 정하지 않았습니다.', done: null }
  const gap = direction === 'lower' ? Number(current) - Number(target) : Number(target) - Number(current)
  const size = `${numberText(Math.abs(gap).toFixed(2))}${unit === '%' ? '%p' : unit}`
  if (gap <= 0) return { text: gap === 0 ? '목표와 같습니다.' : `목표보다 ${size} 좋습니다.`, done: true }
  return { text: `목표까지 ${size} ${direction === 'lower' ? '더 줄여야' : '더 올려야'} 합니다.`, done: false }
}

function CompareBars({ rows, unit }: { rows: { name: string; value: number | null; color: string }[]; unit: string }) {
  const top = Math.max(...rows.map((r) => r.value ?? 0), 0) || 1
  return (
    <div style={{ display: 'grid', gridTemplateColumns: 'max-content 1fr', gap: '10px 12px', alignItems: 'center' }}>
      {rows.map((row) => (
        <div key={row.name} style={{ display: 'contents' }}>
          <Typography.Text>{row.name}</Typography.Text>
          <Flex align="center" gap={8} title={`${row.name} ${row.value ?? '없음'}`}>
            {row.value !== null && (
              <div
                aria-hidden
                style={{ width: `${(row.value * 70) / top}%`, minWidth: 2, height: 18, background: row.color, borderRadius: '0 4px 4px 0' }}
              />
            )}
            <Typography.Text strong={row.name.startsWith('현재')} style={{ whiteSpace: 'nowrap' }}>
              {row.value === null ? (row.name.startsWith('현재') ? '자료 없음' : '없음') : `${numberText(String(row.value))}${unit}`}
            </Typography.Text>
          </Flex>
        </div>
      ))}
    </div>
  )
}

export function KpiCompare(props: KpiCompareProps) {
  const gap = gapText(props)
  const target = toNumber(props.target)
  return (
    <Card size="small" title={props.title ?? props.name} data-testid="kpi-compare" style={{ height: '100%' }}>
      <Row gutter={[24, 16]}>
        <Col xs={24} xl={10}>
          <Flex vertical gap={12}>
            <CompareBars
              unit={props.unit}
              rows={[
                { name: '기준값', value: toNumber(props.baseline), color: COLORS.light },
                { name: props.currentLabel, value: toNumber(props.current), color: COLORS.blue },
                { name: '목표값', value: target, color: COLORS.target },
              ]}
            />
            <Flex gap={8} align="center" wrap>
              {gap.done !== null && <Tag color={gap.done ? 'green' : 'orange'}>{gap.done ? '목표 달성' : '목표 전'}</Tag>}
              <Typography.Text strong data-testid="kpi-gap" style={{ wordBreak: 'keep-all' }}>
                {gap.text}
              </Typography.Text>
            </Flex>
            <Typography.Text type="secondary">{props.note}</Typography.Text>
          </Flex>
        </Col>
        <Col xs={24} xl={14}>
          {props.monthly.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="자료 없음" />
          ) : (
            <TrendLine
              rows={props.monthly}
              label={(m) => m.month}
              value={(m) => Number(m.value)}
              name={props.name}
              unit={props.unit}
              target={target}
              height={190}
            />
          )}
        </Col>
      </Row>
      {props.basis && <BasisNote basis={props.basis} />}
    </Card>
  )
}
