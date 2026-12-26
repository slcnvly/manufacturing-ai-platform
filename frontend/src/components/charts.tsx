// 현황(DSH-01~04)과 KPI(KPI-01·KPI-02) 화면이 함께 쓰는 그래프 부품: 색, 핵심 숫자, 한 줄 요약, 그래프 상자.
// - 요약 문장과 숫자는 서버가 계산한 값이다. 여기서는 그리기만 한다(그림 크기를 정할 때만 숫자로 바꾼다).
// - 자료가 없으면 0을 그리지 않고 "자료 없음"을 보인다.
// - 색만으로 구분하지 않는다: 막대 옆 숫자, 범례 글자, 아래의 표가 같은 값을 말한다.
import { RobotOutlined } from '@ant-design/icons'
import { Button, Card, Col, Empty, Flex, Row, Select, Statistic, Tag, Typography } from 'antd'
import type { ReactNode } from 'react'
import { useNavigate } from 'react-router'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  LabelList,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import type { ChartBasis } from '../api/types'
import { useMe } from '../auth/context'
import { AXIS, COLORS, DAY_OPTIONS, numberText } from './chartFormat'

const HEIGHT = 260
const MARGIN = { top: 24, right: 16, bottom: 4, left: 4 }

export interface Tile {
  title: string
  // null = 자료 없음
  value: string | number | null
  suffix?: string
  // 숫자 아래의 짧은 설명
  note?: string
}

export function KpiTiles({ tiles }: { tiles: Tile[] }) {
  return (
    <Row gutter={[12, 12]} data-testid="kpi-tiles">
      {tiles.map((tile) => (
        <Col key={tile.title} xs={12} lg={24 / tiles.length}>
          <Card size="small" style={{ height: '100%' }}>
            <Statistic
              title={tile.title}
              value={tile.value === null ? '자료 없음' : tile.value}
              formatter={(value) => (tile.value === null ? value : numberText(String(value)))}
              suffix={tile.value === null ? undefined : tile.suffix}
              styles={{ content: { fontSize: tile.value === null ? 20 : 30, whiteSpace: 'nowrap' } }}
            />
            {tile.note && <Typography.Text type="secondary">{tile.note}</Typography.Text>}
          </Card>
        </Col>
      ))}
    </Row>
  )
}

// 이 화면에 맞는 질문을 통합 AI질의의 입력 칸에 채워 넘긴다(자동으로 보내지 않는다)
export function AskAiButton({ question }: { question: string }) {
  const me = useMe()
  const navigate = useNavigate()
  if (me.permissions.AGT === undefined) return null
  return (
    <Button icon={<RobotOutlined />} onClick={() => void navigate(`/agt-01?q=${encodeURIComponent(question)}`)}>
      AI에게 물어보기
    </Button>
  )
}

export function SummaryBar({ summary, question, children }: { summary: string; question: string; children?: ReactNode }) {
  return (
    <Flex gap={12} align="center" justify="space-between" wrap>
      <Typography.Text strong data-testid="chart-summary" style={{ fontSize: 16, flex: '1 1 360px', wordBreak: 'keep-all' }}>
        {summary}
      </Typography.Text>
      <Flex gap={8} wrap>
        {children}
        <AskAiButton question={question} />
      </Flex>
    </Flex>
  )
}

export function DaysSelect({ value, onChange }: { value: number; onChange: (days: number) => void }) {
  return <Select aria-label="기간" value={value} options={DAY_OPTIONS} onChange={onChange} style={{ width: 130 }} />
}

// 실제 자료를 보는 환경에서만: 어느 자료인지, 기간, 건수를 작게 적는다
export function BasisNote({ basis }: { basis: ChartBasis }) {
  const me = useMe()
  if (me.data_kind !== 'real' || basis.count === 0) return null
  return (
    <Typography.Text type="secondary" style={{ fontSize: 12 }} data-testid="chart-basis">
      {me.company_name} 제공 자료 기준 · {basis.date_from} ~ {basis.date_to} · {basis.count.toLocaleString()}건
    </Typography.Text>
  )
}

export function ChartCard({
  title,
  empty,
  basis,
  extra,
  hint,
  children,
}: {
  title: string
  empty: boolean
  basis?: ChartBasis
  extra?: ReactNode
  hint?: string
  children: ReactNode
}) {
  return (
    <Card size="small" title={title} extra={extra} style={{ height: '100%' }}>
      {empty ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="자료 없음" />
      ) : (
        <Flex vertical gap={4}>
          {children}
          {hint && (
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              {hint}
            </Typography.Text>
          )}
          {basis && <BasisNote basis={basis} />}
        </Flex>
      )}
    </Card>
  )
}

// 그래프에서 고른 조건. 닫으면 전체 목록으로 돌아간다
export function PickedTag({ label, onClear }: { label: string | null; onClear: () => void }) {
  if (label === null) return null
  return (
    <Flex gap={8} align="center" data-testid="picked">
      <Tag color="blue" closable onClose={onClear} style={{ fontSize: 14, padding: '2px 8px' }}>
        {label}
      </Tag>
      <Button size="small" type="link" onClick={onClear}>
        전체 보기
      </Button>
    </Flex>
  )
}

function picked(state: { activeTooltipIndex?: unknown }): number | null {
  const index = Number(state.activeTooltipIndex)
  return state.activeTooltipIndex === undefined || state.activeTooltipIndex === null || Number.isNaN(index) ? null : index
}

// 막대를 바로 누르면 그 막대를 고른다. 그래프 전체의 클릭은 한 박자 늦은 마우스 위치를 쓰므로(recharts가
// 움직임을 모아서 처리한다) 화면을 톡 누르면 놓치거나 앞에 가리킨 막대를 고를 수 있다. 막대 밖은 그대로 둔다
function pickBar<T>(rows: T[], onPick?: (row: T) => void) {
  if (!onPick) return undefined
  return (_: unknown, index: number, event: { stopPropagation: () => void }) => {
    event.stopPropagation()
    if (rows[index]) onPick(rows[index])
  }
}

export interface Series {
  key: string
  name: string
  color: string
}

interface BarsProps<T> {
  rows: T[]
  label: (row: T) => string
  // 이름(키) → 값. null = 자료 없음(그리지 않는다)
  values: (row: T) => Record<string, number | null>
  series: Series[]
  unit: string
  onPick?: (row: T) => void
  // 막대마다 다른 색(뜻이 다른 막대에만). 없으면 계열 색
  color?: (row: T) => string
  showLabels?: boolean
  height?: number
}

function barData<T>({ rows, label, values }: BarsProps<T>) {
  return rows.map((row) => ({ label: label(row), ...values(row) }))
}

function tip(unit: string) {
  return (value: unknown, name: unknown) => [`${numberText(String(value))}${unit}`, String(name)] as [string, string]
}

// 세로 막대: 날짜나 구간처럼 순서가 있는 것
export function ColumnBars<T>(props: BarsProps<T>) {
  const { rows, series, unit, onPick, color, showLabels, height } = props
  return (
    <ResponsiveContainer width="100%" height={height ?? HEIGHT}>
      <BarChart
        data={barData(props)}
        margin={MARGIN}
        onClick={(state) => {
          const index = picked(state)
          if (index !== null && rows[index]) onPick?.(rows[index])
        }}
        style={{ cursor: onPick ? 'pointer' : undefined }}
      >
        <CartesianGrid vertical={false} stroke={COLORS.grid} />
        <XAxis dataKey="label" {...AXIS} minTickGap={12} />
        <YAxis {...AXIS} width={56} tickFormatter={(v: number) => v.toLocaleString()} allowDecimals={false} />
        <Tooltip formatter={tip(unit)} cursor={{ fill: COLORS.hover }} />
        {series.length > 1 && <Legend />}
        {series.map((s) => (
          <Bar key={s.key} dataKey={s.key} name={s.name} fill={s.color} radius={[4, 4, 0, 0]} maxBarSize={28} isAnimationActive={false} onClick={pickBar(rows, onPick)}>
            {color && rows.map((row, i) => <Cell key={i} fill={color(row)} />)}
            {showLabels && <LabelList dataKey={s.key} position="top" formatter={(v) => numberText(String(v ?? ''))} fill={COLORS.text} />}
          </Bar>
        ))}
      </BarChart>
    </ResponsiveContainer>
  )
}

// 막대 옆 글자: 1,000이 넘으면 소수점을 적지 않는다(정확한 값은 누르거나 표에서 본다)
function barText(value: unknown): string {
  if (value === null || value === undefined) return ''
  const n = Number(value)
  return Math.abs(n) >= 1000 ? Math.round(n).toLocaleString() : numberText(String(value))
}

// 가로 막대: 이름이 긴 것(공정, 거래처)
export function RowBars<T>(props: BarsProps<T>) {
  const { rows, series, unit, onPick } = props
  const rowHeight = series.length > 1 ? 40 : 30
  return (
    <ResponsiveContainer width="100%" height={Math.max(HEIGHT, rows.length * rowHeight + 48)}>
      <BarChart
        layout="vertical"
        data={barData(props)}
        margin={{ ...MARGIN, top: 4, right: 72 }}
        barGap={2}
        onClick={(state) => {
          const index = picked(state)
          if (index !== null && rows[index]) onPick?.(rows[index])
        }}
        style={{ cursor: onPick ? 'pointer' : undefined }}
      >
        <CartesianGrid horizontal={false} stroke={COLORS.grid} />
        <XAxis type="number" {...AXIS} tickFormatter={(v: number) => v.toLocaleString()} allowDecimals={false} />
        <YAxis type="category" dataKey="label" {...AXIS} width={112} interval={0} />
        <Tooltip formatter={tip(unit)} cursor={{ fill: COLORS.hover }} />
        {series.length > 1 && <Legend />}
        {series.map((s) => (
          <Bar key={s.key} dataKey={s.key} name={s.name} fill={s.color} radius={[0, 4, 4, 0]} maxBarSize={16} isAnimationActive={false} onClick={pickBar(rows, onPick)}>
            <LabelList dataKey={s.key} position="right" formatter={barText} fill={COLORS.text} />
          </Bar>
        ))}
      </BarChart>
    </ResponsiveContainer>
  )
}

// 이름이 긴 칸: 낱말마다 줄을 바꾸고 맨 아래에 건수를 적는다(좁은 폭에서 옆 이름, 선과 겹치지 않게)
function WrappedTick({ x, y, index, lines }: { x?: number | string; y?: number | string; index?: number; lines: string[][] }) {
  return (
    <text x={x} y={y} textAnchor="middle" fontSize={12} fill={COLORS.text}>
      {(lines[index ?? 0] ?? []).map((line, i) => (
        <tspan key={i} x={x} dy={i === 0 ? 12 : 15}>
          {line}
        </tspan>
      ))}
    </text>
  )
}

// 많은 순서 막대와 누적 비율 선. 축은 하나(%)다: 막대도 전체에서 차지하는 비율로 그리고 건수는 글자로 적는다
export function ParetoChart<T>({
  rows,
  total,
  label,
  count,
  cumulative,
  onPick,
}: {
  rows: T[]
  // 비율의 분모(rows에 넣지 않은 것까지 모두)
  total: number
  label: (row: T) => string
  count: (row: T) => number
  cumulative: (row: T) => number
  onPick: (row: T) => void
}) {
  const data = rows.map((row) => ({
    label: label(row),
    share: Math.round((count(row) * 1000) / total) / 10,
    cumulative: cumulative(row),
  }))
  const lines = rows.map((row) => [...label(row).split(' '), `${count(row)}건`])
  const longest = Math.max(...lines.map((l) => l.length), 1)
  return (
    <ResponsiveContainer width="100%" height={HEIGHT + longest * 15}>
      <ComposedChart
        data={data}
        margin={MARGIN}
        onClick={(state) => {
          const index = picked(state)
          if (index !== null && rows[index]) onPick(rows[index])
        }}
        style={{ cursor: 'pointer' }}
      >
        <CartesianGrid vertical={false} stroke={COLORS.grid} />
        <XAxis dataKey="label" {...AXIS} interval={0} height={longest * 15 + 10} tick={<WrappedTick lines={lines} />} />
        <YAxis {...AXIS} width={48} domain={[0, 100]} tickFormatter={(v: number) => `${v}%`} />
        <Tooltip formatter={tip('%')} cursor={{ fill: COLORS.hover }} />
        <Legend />
        <Bar dataKey="share" name="차지하는 비율" fill={COLORS.blue} radius={[4, 4, 0, 0]} maxBarSize={40} isAnimationActive={false} onClick={pickBar(rows, onPick)} />
        <Line dataKey="cumulative" name="누적 비율" stroke={COLORS.orange} strokeWidth={2} dot={{ r: 4 }} isAnimationActive={false} />
      </ComposedChart>
    </ResponsiveContainer>
  )
}

// 추이 선 하나와 목표선(있으면 기준선도)
export function TrendLine<T>({
  rows,
  label,
  value,
  name,
  unit,
  target,
  baseline,
  onPick,
  height,
  dots = true,
}: {
  rows: T[]
  // 점이 많은 추이(설비 값)에서는 점을 그리지 않는다
  dots?: boolean
  label: (row: T) => string
  value: (row: T) => number
  name: string
  unit: string
  target?: number | null
  baseline?: number | null
  onPick?: (row: T) => void
  height?: number
}) {
  const limits = [target, baseline].filter((v): v is number => v !== null && v !== undefined)
  const top = Math.max(...rows.map(value), ...limits, 0)
  // 비율이 100%에 가까우면 눈금을 100에서 끝낸다. 나머지는 읽기 쉬운 눈금을 알아서 고른다
  const max = unit === '%' && top > 60 ? 100 : 'auto'
  return (
    <ResponsiveContainer width="100%" height={height ?? HEIGHT}>
      <LineChart
        data={rows.map((row) => ({ label: label(row), value: value(row) }))}
        margin={{ ...MARGIN, right: limits.length > 0 ? 96 : 32 }}
        onClick={(state) => {
          const index = picked(state)
          if (index !== null && rows[index]) onPick?.(rows[index])
        }}
        style={{ cursor: onPick ? 'pointer' : undefined }}
      >
        <CartesianGrid vertical={false} stroke={COLORS.grid} />
        <XAxis dataKey="label" {...AXIS} minTickGap={12} />
        <YAxis {...AXIS} width={56} domain={[0, max]} tickFormatter={(v: number) => v.toLocaleString()} />
        <Tooltip formatter={tip(unit)} />
        {baseline !== null && baseline !== undefined && (
          <ReferenceLine
            y={baseline}
            ifOverflow="extendDomain"
            stroke={COLORS.muted}
            strokeDasharray="2 4"
            strokeWidth={2}
            label={{ value: `기준 ${numberText(String(baseline))}`, position: 'right', fill: COLORS.text, fontSize: 12 }}
          />
        )}
        {target !== null && target !== undefined && (
          <ReferenceLine
            y={target}
            ifOverflow="extendDomain"
            stroke={COLORS.target}
            strokeDasharray="6 4"
            strokeWidth={2}
            label={{ value: `목표 ${numberText(String(target))}`, position: 'right', fill: COLORS.text, fontSize: 12 }}
          />
        )}
        <Line dataKey="value" name={name} stroke={COLORS.blue} strokeWidth={2} dot={dots ? { r: 4 } : false} activeDot={{ r: 6 }} isAnimationActive={false} />
      </LineChart>
    </ResponsiveContainer>
  )
}

export interface ShareItem {
  key: string
  name: string
  count: number
  color: string
}

// 전체에서 차지하는 비율: 이어진 막대 하나와 글자. 누르면 그 상태만 걸러 본다
export function ShareBar({ items, onPick }: { items: ShareItem[]; onPick: (item: ShareItem) => void }) {
  const total = items.reduce((sum, item) => sum + item.count, 0)
  return (
    <Flex vertical gap={16} style={{ padding: '24px 0' }}>
      <div style={{ display: 'flex', height: 28, gap: 2, borderRadius: 4, overflow: 'hidden' }}>
        {items
          .filter((item) => item.count > 0)
          .map((item) => (
            <button
              key={item.key}
              type="button"
              aria-label={`${item.name} ${item.count}건`}
              title={`${item.name} ${item.count}건`}
              onClick={() => onPick(item)}
              style={{ flex: item.count, background: item.color, border: 0, padding: 0, cursor: 'pointer' }}
            />
          ))}
      </div>
      <Flex vertical gap={4}>
        {items.map((item) => (
          <Button key={item.key} type="text" style={{ justifyContent: 'flex-start', height: 36 }} onClick={() => onPick(item)}>
            <span aria-hidden style={{ width: 12, height: 12, borderRadius: 2, background: item.color, display: 'inline-block' }} />
            <span>{item.name}</span>
            <strong>{item.count.toLocaleString()}건</strong>
            <Typography.Text type="secondary">{total === 0 ? '-' : `${((item.count * 100) / total).toFixed(1)}%`}</Typography.Text>
          </Button>
        ))}
      </Flex>
    </Flex>
  )
}
