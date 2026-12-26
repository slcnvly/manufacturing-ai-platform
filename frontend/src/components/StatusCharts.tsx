// 생산·품질·출하현황의 윗부분: 핵심 숫자, 한 줄 요약, 그래프, 그래프에서 고른 목록 (DSH-01, DSH-02, DSH-04).
// 숫자와 요약은 서버가 센 값이다(backend/app/dsh_charts.py). 그래프를 누르면 아래 목록이 걸러진다.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Alert, Card, Col, Flex, Row, Segmented, Spin, Table, Tag } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type {
  ChartOrderState,
  ProductionChartRow,
  ProductionCharts,
  QualityChartRow,
  QualityCharts,
  ShippingChartRow,
  ShippingCharts,
} from '../api/types'
import { dueDatesHidden, manyWorkOrders, productLabel } from '../auth/companyWords'
import { COLORS, dayLabel, groupDays, numberText, sumKnown, toNumber } from './chartFormat'
import { ChartCard, ColumnBars, DaysSelect, KpiTiles, ParetoChart, PickedTag, RowBars, ShareBar, SummaryBar, TrendLine } from './charts'

// 그래프에서 고른 조건 하나. 고르지 않았으면 null(전체 목록)
interface Picked<T> {
  label: string
  keep: (row: T) => boolean
}

const PAGE = { pageSize: 10, showSizeChanger: false, hideOnSinglePage: true, showTotal: (total: number) => `총 ${total}건` }
const HALF = { xs: 24, xl: 12 }

function useCharts<T>(kind: string, days: number) {
  return useQuery({
    queryKey: ['dsh', kind, days],
    queryFn: () => apiFetch<T>(`/dsh/${kind}`, { query: { days } }),
    placeholderData: keepPreviousData,
  })
}

function Waiting({ error }: { error: unknown }) {
  return error ? <Alert type="error" showIcon title={errorMessage(error)} /> : <Spin />
}

function PickedList<T extends object>({
  title,
  rows,
  rowKey,
  columns,
  picked,
  onClear,
  empty,
}: {
  title: string
  rows: T[]
  rowKey: (row: T) => string | number
  columns: TableColumnsType<T>
  picked: Picked<T> | null
  onClear: () => void
  empty: string
}) {
  const shown = picked === null ? rows : rows.filter(picked.keep)
  return (
    <Card
      size="small"
      data-testid="picked-list"
      title={
        <Flex gap={12} align="center" wrap>
          <span>{`${title} ${shown.length.toLocaleString()}건`}</span>
          <PickedTag label={picked?.label ?? null} onClear={onClear} />
        </Flex>
      }
    >
      {/* 고른 조건이 바뀌면 첫 쪽부터 다시 보인다 */}
      <Table<T>
        key={picked?.label ?? 'all'}
        rowKey={rowKey}
        size="small"
        dataSource={shown}
        columns={columns}
        pagination={PAGE}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: empty }}
      />
    </Card>
  )
}

function workOrder<T extends { work_order_no: string | null }>(): TableColumnsType<T> {
  return manyWorkOrders() ? [{ title: '작업지시', render: (_, r) => r.work_order_no ?? '없음' }] : []
}

// ---------------------------------------------------------------- 생산

const PROGRESS: Record<ChartOrderState, { name: string; color: string }> = {
  not_started: { name: '시작 전', color: COLORS.light },
  in_progress: { name: '진행 중', color: COLORS.blue },
  completed: { name: '완료', color: COLORS.target },
}

export function ProductionChartsView() {
  const [days, setDays] = useState(30)
  const [picked, setPicked] = useState<Picked<ProductionChartRow> | null>(null)
  const query = useCharts<ProductionCharts>('production-charts', days)
  const data = query.data
  if (!data) return <Waiting error={query.error} />
  const byQuantity = data.finished_quantity !== null
  const groups = groupDays(data.daily)
  return (
    <Flex vertical gap={12}>
      <KpiTiles
        tiles={[
          { title: '만드는 중', value: data.in_progress_count, suffix: '건', note: `시작 전 ${data.not_started_count}건` },
          { title: `최근 ${data.days}일에 끝낸 건`, value: data.finished_count, suffix: '건' },
          { title: `최근 ${data.days}일 생산 수량`, value: data.finished_quantity },
          { title: '납기 지난 미완료', value: data.overdue_count, suffix: '건' },
        ]}
      />
      <SummaryBar summary={data.summary} question={`최근 ${data.days}일 생산 현황을 알려 줘. 지금 어느 공정에 일이 가장 많이 몰려 있어?`}>
        <DaysSelect
          value={days}
          onChange={(next) => {
            setDays(next)
            setPicked(null)
          }}
        />
      </SummaryBar>
      <Row gutter={[12, 12]}>
        <Col {...HALF}>
          <ChartCard
            title="공정별 진행량"
            empty={data.processes.every((p) => p.running_count === 0 && p.done_count === 0)}
            hint="막대를 누르면 지금 그 공정에 있는 건이 아래 목록에 나옵니다."
          >
            <RowBars
              rows={data.processes}
              label={(p) => p.process_name}
              values={(p) => ({ running: p.running_count, done: p.done_count })}
              series={[
                { key: 'running', name: '지금 진행 중', color: COLORS.blue },
                { key: 'done', name: '끝낸 건', color: COLORS.light },
              ]}
              unit="건"
              onPick={(p) =>
                setPicked({ label: `${p.process_name} 진행 중`, keep: (r) => r.process_code === p.process_code })
              }
            />
          </ChartCard>
        </Col>
        <Col {...HALF}>
          <Flex vertical gap={12} style={{ height: '100%' }}>
            <ChartCard
              title={byQuantity ? '날짜별 생산량(수량)' : '날짜별 생산량(끝낸 건수)'}
              empty={data.finished_count === 0}
              basis={data.basis}
              hint="막대를 누르면 그날 끝낸 건이 아래 목록에 나옵니다."
            >
              <ColumnBars
                rows={groups}
                label={(g) => g.label}
                values={(g) => ({
                  value: byQuantity ? sumKnown(g.days.map((d) => d.quantity)) : g.days.reduce((sum, d) => sum + d.finished_count, 0),
                })}
                series={[{ key: 'value', name: byQuantity ? '생산 수량' : '끝낸 건', color: COLORS.blue }]}
                unit={byQuantity ? '' : '건'}
                onPick={(g) =>
                  setPicked({
                    label: `${g.label}에 끝낸 건`,
                    keep: (r) => r.finished_on !== null && r.finished_on >= g.from && r.finished_on <= g.to,
                  })
                }
              />
            </ChartCard>
            <ChartCard
              title="상태별 비율(전체 기간)"
              empty={data.not_started_count + data.in_progress_count + data.completed_count === 0}
            >
              <ShareBar
                items={[
                  { key: 'not_started', ...PROGRESS.not_started, count: data.not_started_count },
                  { key: 'in_progress', ...PROGRESS.in_progress, count: data.in_progress_count },
                  { key: 'completed', ...PROGRESS.completed, count: data.completed_count },
                ]}
                onPick={(item) => setPicked({ label: item.name, keep: (r) => r.status === item.key })}
              />
            </ChartCard>
          </Flex>
        </Col>
      </Row>
      <PickedList<ProductionChartRow>
        title="목록(끝낸 건은 고른 기간만)"
        rows={data.rows}
        rowKey={(r) => r.order_id}
        picked={picked}
        onClear={() => setPicked(null)}
        empty="해당하는 건이 없습니다."
        columns={[
          { title: '수주번호', dataIndex: 'order_no' },
          ...workOrder<ProductionChartRow>(),
          { title: productLabel(), dataIndex: 'product_name' },
          { title: '고객사', dataIndex: 'customer_name' },
          { title: '상태', render: (_, r) => PROGRESS[r.status].name },
          { title: '현재 공정', render: (_, r) => r.process_name ?? '-' },
          {
            title: '납기',
            hidden: dueDatesHidden(),
            render: (_, r) => (
              <Flex gap={6}>
                {r.due_date ?? '없음'}
                {r.overdue && <Tag color="red">지남</Tag>}
              </Flex>
            ),
          },
          { title: '끝낸 날', render: (_, r) => r.finished_on ?? '-' },
          { title: '수량', align: 'right', render: (_, r) => (r.quantity === null ? '-' : numberText(r.quantity)) },
        ]}
      />
    </Flex>
  )
}

// ---------------------------------------------------------------- 품질

export function QualityChartsView() {
  const [days, setDays] = useState(90)
  const [code, setCode] = useState<string | null>(null)
  const [picked, setPicked] = useState<Picked<QualityChartRow> | null>(null)
  const query = useCharts<QualityCharts>('quality-charts', days)
  const data = query.data
  if (!data) return <Waiting error={query.error} />
  // 처음에는 검사 건수가 가장 많은 종류를 보인다
  const busiest = data.inspections.reduce<QualityCharts['inspections'][number] | null>(
    (best, i) => (best === null || i.inspection_count > best.inspection_count ? i : best),
    null,
  )
  const chosen = data.inspections.find((i) => i.code === code) ?? busiest
  return (
    <Flex vertical gap={12}>
      <KpiTiles
        tiles={[
          { title: `최근 ${data.days}일 검사`, value: data.inspection_count, suffix: '건' },
          { title: '불합격', value: data.fail_count, suffix: '건' },
          { title: '불량률', value: data.fail_rate, suffix: '%' },
          { title: '출하 막힘', value: data.blocked_order_count, suffix: '건', note: `처리 중 클레임 ${data.open_claim_count}건` },
        ]}
      />
      <SummaryBar summary={data.summary} question={`최근 ${data.days}일 품질 현황을 알려 줘. 불량률과 가장 많은 불량 유형은 뭐야?`}>
        <DaysSelect
          value={days}
          onChange={(next) => {
            setDays(next)
            setPicked(null)
          }}
        />
      </SummaryBar>
      <Row gutter={[12, 12]}>
        <Col {...HALF}>
          <ChartCard
            title={chosen ? `주별 불량률 추이 — ${chosen.name}` : '주별 불량률 추이'}
            empty={data.inspection_count === 0}
            basis={data.basis}
            hint={`점을 누르면 그 주의 불합격이 아래 목록에 나옵니다.${chosen && chosen.target === null ? ' 이 검사는 목표값을 정하지 않아 목표선이 없습니다.' : ''}`}
          >
            <div style={{ overflowX: 'auto' }}>
              <Segmented
                aria-label="검사 종류"
                value={chosen?.code}
                options={data.inspections.map((i) => ({ value: i.code, label: i.name }))}
                onChange={(value) => setCode(value)}
              />
            </div>
            {chosen && (
              <TrendLine
                rows={chosen.points}
                label={(p) => `${dayLabel(p.week_start)}~`}
                value={(p) => Number(p.fail_rate)}
                name="불량률"
                unit="%"
                target={toNumber(chosen.target)}
                onPick={(p) =>
                  setPicked({
                    label: `${chosen.name} ${dayLabel(p.week_start)}부터 한 주`,
                    keep: (r) => r.inspection_code === chosen.code && r.week_start === p.week_start,
                  })
                }
              />
            )}
          </ChartCard>
        </Col>
        <Col {...HALF}>
          <ChartCard
            title="불량 유형(많은 순서와 누적 비율)"
            empty={data.defects.length === 0}
            basis={data.basis}
            hint={`막대를 누르면 그 유형의 불합격이 아래 목록에 나옵니다.${data.defects.length > 8 ? ` 유형 ${data.defects.length}가지 가운데 많은 8가지입니다.` : ''}`}
          >
            <ParetoChart
              rows={data.defects.slice(0, 8)}
              total={data.fail_count}
              label={(d) => d.name}
              count={(d) => d.count}
              cumulative={(d) => Number(d.cumulative_percent)}
              onPick={(d) => setPicked({ label: d.name, keep: (r) => r.defect_type === d.name })}
            />
          </ChartCard>
        </Col>
      </Row>
      <PickedList<QualityChartRow>
        title="불합격 목록"
        rows={data.rows}
        rowKey={(r) => r.inspection_id}
        picked={picked}
        onClear={() => setPicked(null)}
        empty="해당하는 불합격이 없습니다."
        columns={[
          { title: '검사일', dataIndex: 'inspected_on' },
          { title: '검사', dataIndex: 'inspection_name' },
          { title: '대상 번호', dataIndex: 'target_no' },
          { title: '불량 유형', dataIndex: 'defect_type' },
          { title: '내용', render: (_, r) => r.details ?? '-' },
        ]}
      />
    </Flex>
  )
}

// ---------------------------------------------------------------- 출하

function delayText(days: number): string {
  if (days === 0) return '당일'
  return days > 0 ? `${days}일 늦음` : `${-days}일 빠름`
}

export function ShippingChartsView() {
  const [days, setDays] = useState(30)
  const [picked, setPicked] = useState<Picked<ShippingChartRow> | null>(null)
  const query = useCharts<ShippingCharts>('shipping-charts', days)
  const data = query.data
  if (!data) return <Waiting error={query.error} />
  const byWeight = data.weight_kg !== null
  const groups = groupDays(data.daily)
  const unknown = data.shipped_count - data.weighed_count
  const weightHint = byWeight && unknown > 0 ? ` 중량을 모르는 ${unknown}건은 뺐습니다.` : ''
  const series = [{ key: 'value', name: byWeight ? '출하 중량' : '출하 건수', color: COLORS.blue }]
  const unit = byWeight ? 'kg' : '건'
  return (
    <Flex vertical gap={12}>
      <KpiTiles
        tiles={[
          { title: `최근 ${data.days}일 출하`, value: data.shipped_count, suffix: '건' },
          { title: '출하 중량', value: data.weight_kg, suffix: 'kg' },
          { title: '납기 지난 미출하', value: data.overdue_count, suffix: '건' },
          data.delivery_rate_visible
            ? {
                title: '납기 지킴',
                value: data.on_time_rate,
                suffix: '%',
                note: data.judged_count ? `${data.judged_count}건 가운데 ${data.on_time_count ?? 0}건` : undefined,
              }
            : { title: '납기 임박', value: data.due_soon_count, suffix: '건', note: `${data.soon_days}일 안에 나갈 건` },
        ]}
      />
      <SummaryBar summary={data.summary} question={`최근 ${data.days}일 동안 몇 건을 출하했고 총 중량은 얼마야? 중량이 가장 많은 거래처는 어디야?`}>
        <DaysSelect
          value={days}
          onChange={(next) => {
            setDays(next)
            setPicked(null)
          }}
        />
      </SummaryBar>
      <Row gutter={[12, 12]}>
        <Col {...HALF}>
          <ChartCard
            title={byWeight ? '날짜별 출하 중량(kg)' : '날짜별 출하 건수'}
            empty={data.shipped_count === 0}
            basis={data.basis}
            hint={`막대를 누르면 그날 나간 건이 아래 목록에 나옵니다.${weightHint}`}
          >
            <ColumnBars
              rows={groups}
              label={(g) => g.label}
              values={(g) => ({
                value: byWeight ? sumKnown(g.days.map((d) => d.weight_kg)) : g.days.reduce((sum, d) => sum + d.shipped_count, 0),
              })}
              series={series}
              unit={unit}
              onPick={(g) => setPicked({ label: `${g.label} 출하`, keep: (r) => r.shipped_on >= g.from && r.shipped_on <= g.to })}
            />
          </ChartCard>
        </Col>
        <Col {...HALF}>
          <ChartCard
            title={byWeight ? '거래처별 출하 중량(많은 10곳, kg)' : '거래처별 출하 건수(많은 10곳)'}
            empty={data.customers.length === 0}
            basis={data.basis}
            hint={`막대를 누르면 그 거래처의 출하가 아래 목록에 나옵니다.${weightHint}`}
          >
            <RowBars
              rows={data.customers.slice(0, 10)}
              label={(c) => c.customer_name}
              values={(c) => ({ value: byWeight ? toNumber(c.weight_kg) : c.shipped_count })}
              series={series}
              unit={unit}
              onPick={(c) => setPicked({ label: c.customer_name, keep: (r) => r.customer_name === c.customer_name })}
            />
          </ChartCard>
        </Col>
        {data.delivery_rate_visible && (
          <Col span={24}>
            <ChartCard
              title="납기보다 며칠 빠르거나 늦었나"
              empty={data.delays.every((d) => d.count === 0)}
              basis={{ ...data.basis, count: data.judged_count ?? 0 }}
              hint={`파랑은 납기 안에, 주황은 납기를 넘겨 나간 건입니다. 평균 ${data.average_delay_days === null ? '-' : delayAverage(data.average_delay_days)}, 가운데 값 ${data.median_delay_days === null ? '-' : delayAverage(data.median_delay_days)}. 막대를 누르면 아래 목록이 걸러집니다.`}
            >
              <ColumnBars
                rows={data.delays}
                label={(d) => (d.code.startsWith('late') ? `${d.name} 늦음` : d.name)}
                values={(d) => ({ count: d.count })}
                series={[{ key: 'count', name: '출하', color: COLORS.blue }]}
                color={(d) => (d.code.startsWith('late') ? COLORS.orange : COLORS.blue)}
                unit="건"
                showLabels
                height={220}
                onPick={(d) => setPicked({ label: `납기 차이 ${d.name}`, keep: (r) => r.delay_code === d.code })}
              />
            </ChartCard>
          </Col>
        )}
      </Row>
      {data.date_check_count > 0 && (
        <Alert
          type="warning"
          showIcon
          title={`날짜 확인 필요 ${data.date_check_count}건: 수주일이 납기나 출하일보다 뒤입니다. 값은 고치지 않았습니다.`}
        />
      )}
      <PickedList<ShippingChartRow>
        title="출하 목록"
        rows={data.rows}
        rowKey={(r) => r.shipment_id}
        picked={picked}
        onClear={() => setPicked(null)}
        empty="해당하는 출하가 없습니다."
        columns={[
          { title: '출하일', dataIndex: 'shipped_on' },
          {
            title: '수주번호',
            render: (_, r) => (
              <Flex gap={6}>
                {r.order_no}
                {r.date_check_needed && <Tag color="orange">날짜 확인 필요</Tag>}
              </Flex>
            ),
          },
          ...workOrder<ShippingChartRow>(),
          { title: productLabel(), dataIndex: 'product_name' },
          { title: '고객사', dataIndex: 'customer_name' },
          { title: '납기', hidden: dueDatesHidden(), render: (_, r) => r.due_date ?? '없음' },
          ...(data.delivery_rate_visible
            ? [{ title: '납기 차이', render: (_: unknown, r: ShippingChartRow) => (r.delay_days === null ? '-' : delayText(r.delay_days)) }]
            : []),
          { title: '중량(kg)', align: 'right', render: (_, r) => (r.weight_kg === null ? '-' : numberText(r.weight_kg)) },
        ]}
      />
    </Flex>
  )
}

function delayAverage(value: string): string {
  const days = Number(value)
  if (days === 0) return '0일'
  return `${numberText(String(Math.abs(days)))}일 ${days > 0 ? '늦음' : '빠름'}`
}
