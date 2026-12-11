// HUB-03 데이터시각화(V1 수준 C): 현재 DB 데이터의 읽기 전용 집계. 차트는 antd + 간단한 SVG.
// 금액은 서버가 can_view_prices 역할에만 보낸다(그 밖의 역할은 null → 화면에 금액 항목 자체를 숨김).
// 금액 표시는 서버의 Decimal 문자열을 그대로 쓰고, 막대 높이 계산에만 Number로 바꾼다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Col, Empty, Flex, Row, Spin, Statistic, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { Link } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import { HelpNote } from '../components/HelpNote'
import { LeadTimeTile } from '../components/LeadTimeTile'
import { PageTitle } from '../components/PageTitle'
import { SyntheticNote } from '../components/SyntheticNote'
import type { DashboardData, DashboardTopEntry, DataKind, DataQualityMetric } from '../api/types'
import { useMe } from '../auth/context'

const BAR = '#2a78d6'
const MUTED = '#8c8c8c'
// 신뢰도: 순서가 있는 값이라 한 색상의 진하기로 구분(높음이 가장 진함), 없음은 회색
const CONFIDENCE = [
  { key: 'high', text: '높음', color: '#1d5aa3' },
  { key: 'medium', text: '중간', color: '#4f93e0' },
  { key: 'low', text: '낮음', color: '#a9cbf2' },
  { key: 'none', text: '없음', color: '#d9d9d9' },
] as const
const JOB_LABELS: Record<string, string> = {
  queued: '대기',
  running: '처리 중',
  succeeded: '완료',
  failed: '실패',
  no_job: '작업 없음',
}
const AGENT_STATUS: Record<string, string> = {
  running: '진행 중',
  completed: '완료',
  failed: '실패',
  aborted: '중단',
}

// Decimal 문자열에 천 단위 쉼표(부동소수점 변환 없음)
function formatDecimal(value: string): string {
  const negative = value.startsWith('-')
  const [intPart, frac] = (negative ? value.slice(1) : value).split('.')
  const grouped = intPart.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return `${negative ? '-' : ''}${grouped}${frac ? `.${frac}` : ''}`
}

function percent(part: number, total: number): string {
  return total === 0 ? '-' : `${((part * 100) / total).toFixed(1)}%`
}

function EnvironmentHeader({ environment, label }: { environment: DataKind; label: string }) {
  const kindText = environment === 'synthetic' ? '가상 데이터' : '실제 데이터'
  const text = label ? `${label} · ${kindText}` : kindText
  const type = environment === 'synthetic' ? 'warning' : 'info'
  const note =
    environment === 'synthetic' ? '이 화면의 모든 숫자는 가상(synthetic) 데이터 집계이며 실제 업무 실적이 아닙니다.' : ''
  return (
    <Alert
      type={type}
      showIcon
      data-testid="dashboard-environment"
      title={
        <Typography.Title level={2} style={{ margin: 0 }}>
          데이터 환경: {text} <Tag style={{ fontSize: 16, padding: '2px 8px' }}>{environment}</Tag>
        </Typography.Title>
      }
      description={note || undefined}
    />
  )
}

interface BarDatum {
  label: string
  value: number
  display: string
}

// 세로 막대(월별 추이). 막대마다 <title>로 마우스 올림 값 표시, 최댓값·마지막 값만 직접 라벨
function ColumnChart({ data, ariaLabel }: { data: BarDatum[]; ariaLabel: string }) {
  if (data.length === 0) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="데이터 없음" />
  }
  const width = 560
  const height = 200
  const top = 20
  const bottom = 28
  const plot = height - top - bottom
  const max = Math.max(...data.map((d) => d.value), 0)
  const slot = width / data.length
  const barWidth = Math.min(36, slot * 0.6)
  const maxIndex = data.findIndex((d) => d.value === max)
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" role="img" aria-label={ariaLabel}>
      <line x1={0} x2={width} y1={top + plot} y2={top + plot} stroke="#d9d9d9" />
      {data.map((d, i) => {
        const h = max === 0 ? 0 : (d.value / max) * plot
        const x = i * slot + (slot - barWidth) / 2
        const y = top + plot - h
        const showLabel = i === maxIndex || i === data.length - 1
        return (
          <g key={d.label}>
            <title>{`${d.label}: ${d.display}`}</title>
            <rect x={i * slot} y={top} width={slot} height={plot} fill="transparent" />
            {h > 0 && <rect x={x} y={y} width={barWidth} height={h} rx={3} fill={BAR} />}
            {showLabel && (
              <text x={x + barWidth / 2} y={y - 5} textAnchor="middle" fontSize={11} fill="#262626">
                {d.display}
              </text>
            )}
            <text x={i * slot + slot / 2} y={height - 8} textAnchor="middle" fontSize={11} fill={MUTED}>
              {d.label}
            </text>
          </g>
        )
      })}
    </svg>
  )
}

// 가로 막대 한 줄(표 안에서 쓰는 작은 막대)
function InlineBar({ value, max }: { value: number; max: number }) {
  const ratio = max === 0 ? 0 : value / max
  return (
    <svg width={120} height={10} aria-hidden>
      <rect x={0} y={0} width={120} height={10} rx={3} fill="#f0f0f0" />
      {ratio > 0 && <rect x={0} y={0} width={Math.max(120 * ratio, 2)} height={10} rx={3} fill={BAR} />}
    </svg>
  )
}

function TopTable({ title, rows, pricesVisible }: { title: string; rows: DashboardTopEntry[]; pricesVisible: boolean }) {
  const max = Math.max(...rows.map((r) => r.line_count), 0)
  const columns: TableColumnsType<DashboardTopEntry> = [
    { title: '코드', dataIndex: 'code' },
    { title: '이름', dataIndex: 'name' },
    {
      title: '라인 수',
      dataIndex: 'line_count',
      align: 'right',
      render: (v: number) => (
        <Flex gap={8} align="center" justify="flex-end">
          <InlineBar value={v} max={max} />
          <span>{v}</span>
        </Flex>
      ),
    },
  ]
  if (pricesVisible) {
    columns.push({
      title: '금액',
      dataIndex: 'amount',
      align: 'right',
      render: (v: string | null) => (v === null ? '-' : formatDecimal(v)),
    })
  }
  return (
    <Card size="small" title={title}>
      <Table<DashboardTopEntry>
        rowKey="code"
        size="small"
        pagination={false}
        columns={columns}
        dataSource={rows}
        locale={{ emptyText: '수주 데이터가 없습니다.' }}
      />
    </Card>
  )
}

// 100% 누적 가로 막대 한 줄(신뢰도 분포). 구간 사이 2px 간격, 구간마다 <title>
function StackedBar({ counts }: { counts: Record<string, number> }) {
  const total = CONFIDENCE.reduce((sum, c) => sum + (counts[c.key] ?? 0), 0)
  const width = 240
  const segments = CONFIDENCE.map((c, i) => {
    const before = CONFIDENCE.slice(0, i).reduce((sum, p) => sum + (counts[p.key] ?? 0), 0)
    const n = counts[c.key] ?? 0
    return { ...c, n, x: total === 0 ? 0 : (before / total) * width, w: total === 0 ? 0 : (n / total) * width }
  })
  return (
    <svg width={width} height={14} role="img" aria-label="신뢰도 분포">
      {total === 0 && <rect x={0} y={0} width={width} height={14} rx={3} fill="#f0f0f0" />}
      {segments
        .filter((s) => s.n > 0)
        .map((s) => (
          <g key={s.key}>
            <title>{`${s.text}: ${s.n}개 (${percent(s.n, total)})`}</title>
            <rect x={s.x} y={0} width={Math.max(s.w - 2, 1)} height={14} rx={3} fill={s.color} />
          </g>
        ))}
    </svg>
  )
}

function OrdersSection({ data }: { data: DashboardData }) {
  const { orders, prices_visible: pricesVisible } = data
  const counts = orders.monthly.map((m) => ({ label: m.month, value: m.line_count, display: `${m.line_count}` }))
  const amounts = orders.monthly.map((m) => ({
    label: m.month,
    value: m.amount === null ? 0 : Number(m.amount),
    display: m.amount === null ? '-' : formatDecimal(m.amount),
  }))
  return (
    <Card title="1. 수주">
      <Flex vertical gap={12}>
        <Row gutter={[12, 12]}>
          <Col xs={12} md={6}>
            <Statistic title="수주 라인 수" value={orders.line_count} />
          </Col>
          <Col xs={12} md={6}>
            <Statistic title="단가 없는 라인" value={orders.unpriced_line_count} />
          </Col>
          {pricesVisible && orders.amount !== null && (
            <Col xs={24} md={12}>
              <Statistic title="수주 금액 합계(수량 × 단가, 단가 없는 라인 제외)" value={formatDecimal(orders.amount)} />
            </Col>
          )}
        </Row>
        <Row gutter={[12, 12]}>
          <Col xs={24} lg={pricesVisible ? 12 : 24}>
            <Card size="small" title="월별 수주 라인 수">
              <ColumnChart data={counts} ariaLabel="월별 수주 라인 수" />
            </Card>
          </Col>
          {pricesVisible && (
            <Col xs={24} lg={12}>
              <Card size="small" title="월별 수주 금액">
                <ColumnChart data={amounts} ariaLabel="월별 수주 금액" />
              </Card>
            </Col>
          )}
        </Row>
        <Row gutter={[12, 12]}>
          <Col xs={24} lg={12}>
            <TopTable title="거래처 상위 5 (라인 수 기준)" rows={orders.top_customers} pricesVisible={pricesVisible} />
          </Col>
          <Col xs={24} lg={12}>
            <TopTable title="품목 상위 5 (라인 수 기준)" rows={orders.top_items} pricesVisible={pricesVisible} />
          </Col>
        </Row>
      </Flex>
    </Card>
  )
}

function CadSection({ data }: { data: DashboardData }) {
  const { cad } = data
  const statusRows = Object.entries(cad.status_counts).map(([status, count]) => ({ status, count }))
  const maxStatus = Math.max(...statusRows.map((r) => r.count), 0)
  return (
    <Card title="2. 도면 분석">
      <Row gutter={[12, 12]}>
        <Col xs={24} lg={9}>
          <Card size="small" title={`처리 상태별 개수 (도면 ${cad.file_count}개)`}>
            <Table
              rowKey="status"
              size="small"
              pagination={false}
              dataSource={statusRows}
              columns={[
                { title: '상태', dataIndex: 'status', render: (v: string) => JOB_LABELS[v] ?? v },
                {
                  title: '개수',
                  dataIndex: 'count',
                  align: 'right',
                  render: (v: number) => (
                    <Flex gap={8} align="center" justify="flex-end">
                      <InlineBar value={v} max={maxStatus} />
                      <span>{v}</span>
                    </Flex>
                  ),
                },
              ]}
            />
          </Card>
        </Col>
        <Col xs={24} lg={15}>
          <Card
            size="small"
            title="Feature별 신뢰도 분포"
            extra={
              <Flex gap={8} wrap>
                {CONFIDENCE.map((c) => (
                  <Flex key={c.key} gap={4} align="center">
                    <svg width={10} height={10} aria-hidden>
                      <rect width={10} height={10} rx={2} fill={c.color} />
                    </svg>
                    <Typography.Text type="secondary">{c.text}</Typography.Text>
                  </Flex>
                ))}
              </Flex>
            }
          >
            <Table
              rowKey="name"
              size="small"
              pagination={false}
              dataSource={cad.feature_confidence}
              scroll={{ x: 'max-content' }}
              locale={{ emptyText: '추출된 Feature가 없습니다.' }}
              columns={[
                { title: 'Feature', dataIndex: 'label' },
                {
                  title: '분포',
                  key: 'bar',
                  render: (_, r) => (
                    <StackedBar counts={{ high: r.high, medium: r.medium, low: r.low, none: r.none }} />
                  ),
                },
                ...CONFIDENCE.map((c) => ({ title: c.text, dataIndex: c.key, align: 'right' as const })),
              ]}
            />
          </Card>
        </Col>
      </Row>
    </Card>
  )
}

// 원가 불완전 견적서는 합계에서 빼고, 합계 대상이 0건이면 0 대신 "계산 불가"로 보인다(권한 있는 역할만 호출).
function quoteTotalText(quotes: DashboardData['quotes']): string {
  if (quotes.document_count === 0) {
    return '견적서 없음'
  }
  if (quotes.amount_count === 0 || quotes.total_amount === null) {
    return `계산 불가 (원가 불완전 ${quotes.amount_missing_count}건)`
  }
  const total = `완료 ${quotes.amount_count}건 합계 ${formatDecimal(quotes.total_amount)}원`
  return quotes.amount_missing_count === 0 ? total : `${total} (불완전 ${quotes.amount_missing_count}건 제외)`
}

function QuoteSection({ data }: { data: DashboardData }) {
  const { quotes, prices_visible: pricesVisible } = data
  const total = quotes.document_count
  return (
    <Card title="3. 견적">
      <Row gutter={[12, 12]}>
        <Col xs={12} md={6}>
          <Statistic title="견적서 수" value={total} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="원가 완료" value={quotes.complete} suffix={<small>({percent(quotes.complete, total)})</small>} />
        </Col>
        <Col xs={12} md={6}>
          <Statistic
            title="원가 불완전"
            value={quotes.incomplete}
            suffix={<small>({percent(quotes.incomplete, total)})</small>}
          />
        </Col>
        <Col xs={12} md={6}>
          <Statistic
            title="확인 필요"
            value={quotes.needs_review}
            suffix={<small>({percent(quotes.needs_review, total)})</small>}
          />
        </Col>
        {pricesVisible && (
          <Col xs={24}>
            <Statistic title="견적 금액 합계(원가 완료 견적서만)" value={quoteTotalText(quotes)} />
          </Col>
        )}
      </Row>
    </Card>
  )
}

function AgentSection({ data }: { data: DashboardData }) {
  const { agent } = data
  const completed = agent.status_counts.completed ?? 0
  return (
    <Card title="4. AI Agent">
      <Flex vertical gap={12}>
        <Row gutter={[12, 12]}>
          <Col xs={12} md={6}>
            <Statistic title="질문 수" value={agent.question_count} />
          </Col>
          <Col xs={12} md={6}>
            <Statistic
              title="근거 확인 필요"
              value={agent.needs_evidence_check_count}
              suffix={<small>({percent(agent.needs_evidence_check_count, agent.question_count)})</small>}
            />
          </Col>
          <Col xs={12} md={6}>
            <Statistic title="완료된 질문" value={completed} />
          </Col>
          <Col xs={12} md={6}>
            <Statistic title="모델 요청 수(재시도 포함)" value={agent.model_request_count} />
          </Col>
        </Row>
        <Flex gap={6} wrap>
          {Object.entries(agent.status_counts).map(([status, count]) => (
            <Tag key={status}>
              {AGENT_STATUS[status] ?? status} {count}
            </Tag>
          ))}
        </Flex>
        {agent.input_tokens === null ? (
          <Typography.Text type="secondary">토큰 사용량 기록이 없습니다.</Typography.Text>
        ) : (
          <Row gutter={[12, 12]}>
            <Col xs={12} md={6}>
              <Statistic title="입력 토큰" value={agent.input_tokens} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title="캐시된 입력 토큰" value={agent.cached_input_tokens ?? 0} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title="출력 토큰" value={agent.output_tokens ?? 0} />
            </Col>
            <Col xs={12} md={6}>
              <Statistic title="추론 토큰" value={agent.reasoning_tokens ?? 0} />
            </Col>
          </Row>
        )}
      </Flex>
    </Card>
  )
}

function LeadTimeSection({ data }: { data: DashboardData }) {
  const synthetic = data.data_kind === 'synthetic'
  return (
    <Card title="5. 리드타임 KPI" extra={<Link to="/kpi-01">KPI 화면에서 자세히</Link>}>
      <Row gutter={[12, 12]}>
        {data.lead_times.map((kpi) => (
          <Col key={kpi.code} xs={24} md={12} lg={8}>
            <LeadTimeTile
              name={kpi.name}
              averageHours={kpi.average_hours}
              baselineHours={kpi.baseline_hours}
              targetHours={kpi.target_hours}
              count={kpi.count}
              excludedCount={kpi.excluded_count}
              synthetic={synthetic}
            />
          </Col>
        ))}
        <Col xs={24} md={12} lg={8}>
          <Card
            size="small"
            title={
              <>
                납기 준수율 <HelpNote label="">계산식은 [가정]입니다. 실제 정의가 확정되면 바뀝니다.</HelpNote>
              </>
            }
          >
            <Statistic
              title={`판단한 출하 ${data.on_time_judged_count}건`}
              value={data.on_time_rate ?? '값 없음'}
              suffix={data.on_time_rate === null ? undefined : '%'}
            />
          </Card>
        </Col>
      </Row>
    </Card>
  )
}

// 데이터 유효성 지표: 회사 프로필에 목표가 있는 회사만 보인다(없으면 이 구역이 없다).
const QUALITY_COLUMNS: TableColumnsType<DataQualityMetric> = [
  { title: '항목', dataIndex: 'name', render: (value: string, row) => `${value} (${row.reference})` },
  {
    title: '목표',
    align: 'right',
    render: (_, row) => (row.target_percent === null ? '숫자 목표 없음' : `${Number(row.target_percent)}% 이상`),
  },
  {
    title: '현재 값',
    align: 'right',
    render: (_, row) => (row.value_percent === null ? '값 없음' : `${row.value_percent}%`),
  },
  {
    title: '계산',
    align: 'right',
    render: (_, row) => (row.denominator === null ? '-' : `${row.numerator} / ${row.denominator}`),
  },
  {
    title: '목표 대비',
    render: (_, row) =>
      row.met === null ? <Tag>판단 안 함</Tag> : row.met ? <Tag color="green">목표 이상</Tag> : <Tag color="orange">목표 미만</Tag>,
  },
  {
    title: '계산식과 비고',
    render: (_, row) => (
      <>
        {row.note !== null && <div>{row.note}</div>}
        <Typography.Text type="secondary">{row.basis}</Typography.Text>
      </>
    ),
  },
]

function DataQualitySection({ data }: { data: DashboardData }) {
  if (data.data_quality.length === 0) return null
  return (
    <Card title="6. 데이터 유효성" data-testid="data-quality">
      {data.data_kind === 'synthetic' && (
        <SyntheticNote
          style={{ marginBottom: 12 }}
          text="이 값은 가상 데이터로 계산한 것이며 실제 데이터의 유효성이 아닙니다. 계산식은 모두 [가정]입니다."
        />
      )}
      <Table<DataQualityMetric>
        rowKey="code"
        size="small"
        pagination={false}
        dataSource={data.data_quality}
        columns={QUALITY_COLUMNS}
        scroll={{ x: 'max-content' }}
      />
    </Card>
  )
}

export function DashboardPage() {
  const me = useMe()
  const dashboard = useQuery({
    queryKey: ['hub', 'dashboard'],
    queryFn: () => apiFetch<DashboardData>('/hub/dashboard'),
  })
  const environment = dashboard.data?.data_kind ?? me.data_kind
  return (
    <Flex vertical gap={16}>
      <EnvironmentHeader environment={environment} label={me.company_name} />
      <PageTitle />
      <Typography.Text type="secondary">현재 DB 데이터 집계</Typography.Text>
      {dashboard.isError && <Alert type="error" showIcon title={errorMessage(dashboard.error)} />}
      {dashboard.isPending && <Spin />}
      {dashboard.data && (
        <>
          {!dashboard.data.prices_visible && (
            <Alert type="info" showIcon title="금액 항목은 단가·금액 열람 권한이 있는 역할에만 표시됩니다." />
          )}
          <OrdersSection data={dashboard.data} />
          <CadSection data={dashboard.data} />
          <QuoteSection data={dashboard.data} />
          <AgentSection data={dashboard.data} />
          <LeadTimeSection data={dashboard.data} />
          <DataQualitySection data={dashboard.data} />
        </>
      )}
    </Flex>
  )
}
