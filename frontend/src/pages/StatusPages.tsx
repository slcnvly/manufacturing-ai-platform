// DSH-01 생산현황 · DSH-02 품질현황 · DSH-04 출하현황 분석. 모두 읽기 전용 집계다.
// 위는 핵심 숫자·요약·그래프(components/StatusCharts.tsx), 아래는 전체 기간의 표다.
// 비율은 서버가 계산한 값만 쓰고, 분모가 0이면 "값 없음"이다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Flex, Spin, Statistic, Table, Tag } from 'antd'
import type { ReactNode } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { ProductionStatus, QualityStatus, ShippingStatus } from '../api/types'
import { dueDatesHidden, finalStageLabel, manyWorkOrders, orderRowKey, productLabel, word } from '../auth/companyWords'
import { HelpNote } from '../components/HelpNote'
import { PageTitle } from '../components/PageTitle'
import { ProductionChartsView, QualityChartsView, ShippingChartsView } from '../components/StatusCharts'

// 수주 1건에 만드는 일이 여러 건인 회사만 작업지시번호 열을 보인다(수주번호만으로는 구분되지 않는다)
function workOrderColumn(): { title: string; render: (_: unknown, r: { work_order_no: string | null }) => string }[] {
  return manyWorkOrders() ? [{ title: '작업지시', render: (_, r) => r.work_order_no ?? '없음' }] : []
}

function Frame({
  note,
  charts,
  error,
  loading,
  children,
}: {
  note: string
  charts: ReactNode
  error: unknown
  loading: boolean
  children: ReactNode
}) {
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <HelpNote>{note}</HelpNote>
      {charts}
      {error ? <Alert type="error" showIcon title={errorMessage(error)} /> : null}
      {loading && <Spin />}
      {children}
    </Flex>
  )
}

function rate(value: string | null): string {
  return value === null ? '값 없음' : `${value}%`
}

function dueText(days: number | null): ReactNode {
  if (days === null) return <Tag>납기일 없음</Tag>
  if (days < 0) return <Tag color="red">{-days}일 지남</Tag>
  return days === 0 ? <Tag color="orange">오늘</Tag> : `${days}일 남음`
}

export function ProductionStatusPage() {
  const query = useQuery({
    queryKey: ['dsh', 'production'],
    queryFn: () => apiFetch<ProductionStatus>('/dsh/production'),
  })
  const data = query.data
  return (
    <Frame
      note="[가정] 마지막 공정의 종료 시각이 있으면 완료로 봅니다. 생산 수량은 마지막 공정을 마친 건의 양품 수량이고, 적은 것이 없으면 계획 수량입니다. 설비 가동 상태는 '설비상태 모니터링'에 있습니다. 목표 대비 실적은 자료가 없어 보여 주지 않습니다."
      charts={<ProductionChartsView />}
      error={query.error}
      loading={query.isPending}
    >
      {data && (
        <>
          <Card size="small" title={`${word('production_order')} ${data.order_count}건 (기준일 ${data.today})`}>
            <Flex gap={32} wrap>
              <Statistic title="시작 전" value={data.not_started_count} suffix="건" />
              <Statistic title="진행 중" value={data.in_progress_count} suffix="건" />
              <Statistic title="완료" value={data.completed_count} suffix="건" />
              <Statistic title="진행 중인데 납기 지남" value={data.overdue_open_count} suffix="건" />
              <Statistic title="진행 중인데 납기일 없음" value={data.no_due_date_open_count} suffix="건" />
            </Flex>
          </Card>
          <Card size="small" title={`공정별 재공(지금 그 공정에 있는 ${word('production_order')})`}>
            <Table
              rowKey="process_code"
              size="small"
              pagination={false}
              dataSource={data.processes}
              locale={{ emptyText: '이 회사의 공정 목록이 비어 있습니다.' }}
              columns={[
                { title: '공정', render: (_, r) => `${r.process_code} ${r.process_name}` },
                { title: '구분', render: (_, r) => (r.is_outsourced ? <Tag color="purple">외주</Tag> : '사내') },
                { title: '지금 진행 중', dataIndex: 'running_count', align: 'right' },
                { title: `끝낸 ${word('production_order')}`, dataIndex: 'done_count', align: 'right' },
              ]}
              footer={() => `공정 사이에서 기다리는 건(끝난 공정은 있고 진행 중인 공정이 없음): ${data.waiting_count}건`}
            />
          </Card>
          <Card size="small" title={`진행 중인 ${word('production_order')}(납기 이른 순, 15건까지)`}>
            <Table
              rowKey={orderRowKey}
              size="small"
              pagination={false}
              dataSource={data.open_orders}
              locale={{ emptyText: `진행 중인 ${word('production_order')}이 없습니다.` }}
              columns={[
                { title: '수주번호', dataIndex: 'order_no' },
                ...workOrderColumn(),
                { title: productLabel(), dataIndex: 'product_name' },
                { title: '고객사', dataIndex: 'customer_name' },
                { title: '납기', hidden: dueDatesHidden(), render: (_, r) => r.due_date ?? '없음' },
                { title: '남은 날', hidden: dueDatesHidden(), render: (_, r) => dueText(r.days_to_due) },
                { title: '지금 공정', dataIndex: 'current_process_name' },
                { title: '끝난 공정', align: 'right', render: (_, r) => `${r.done_count} / ${data.process_count}` },
              ]}
            />
          </Card>
        </>
      )}
    </Frame>
  )
}

export function QualityStatusPage() {
  const query = useQuery({
    queryKey: ['dsh', 'quality'],
    queryFn: () => apiFetch<QualityStatus>('/dsh/quality'),
  })
  const data = query.data
  return (
    <Frame
      note="[가정] 불량률 = 불합격 검사 ÷ 검사 건수(재검사도 1건). 첫 검사 합격률 = 첫 검사에서 합격한 대상 ÷ 검사받은 대상. 불량 유형은 불합격 검사의 내용에 적힌 앞부분의 말로 나눕니다."
      charts={<QualityChartsView />}
      error={query.error}
      loading={query.isPending}
    >
      {data && (
        <>
          <Card size="small">
            <Flex gap={32} wrap>
              <Statistic title={`출하가 막혀 있는 ${word('production_order')}`} value={data.blocked_order_count} suffix="건" />
              <Statistic title="클레임" value={data.claim_count} suffix="건" />
              <Statistic title="처리 중인 클레임" value={data.open_claim_count} suffix="건" />
              <Statistic
                title={
                  <>
                    클레임 발생률 (출하 완료 {data.shipped_count}건){' '}
                    <HelpNote label="">계산식은 [가정]입니다. 실제 정의가 확정되면 바뀝니다.</HelpNote>
                  </>
                }
                value={rate(data.claim_rate)}
              />
            </Flex>
          </Card>
          <Card size="small" title="검사 종류별">
            <Table
              rowKey="code"
              size="small"
              pagination={false}
              dataSource={data.inspections}
              columns={[
                { title: '검사', render: (_, r) => (r.required_for_shipment ? `${r.name} (출하 필수)` : r.name) },
                { title: '검사 건수', dataIndex: 'inspection_count', align: 'right' },
                { title: '불합격', dataIndex: 'fail_count', align: 'right' },
                { title: '불량률', align: 'right', render: (_, r) => rate(r.fail_rate) },
                { title: '검사받은 대상', dataIndex: 'target_count', align: 'right' },
                { title: '첫 검사 합격률', align: 'right', render: (_, r) => rate(r.first_pass_rate) },
              ]}
            />
          </Card>
          <Card size="small" title="최근 불합격(10건까지)">
            <Table
              rowKey={(r) => `${r.inspected_at}-${r.target_no}-${r.inspection_name}`}
              size="small"
              pagination={false}
              dataSource={data.recent_fails}
              locale={{ emptyText: '불합격 기록이 없습니다.' }}
              columns={[
                { title: '검사 시각', render: (_, r) => new Date(r.inspected_at).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' }) },
                { title: '검사', dataIndex: 'inspection_name' },
                { title: '대상 번호', dataIndex: 'target_no' },
                { title: '내용', render: (_, r) => r.details ?? '-' },
              ]}
            />
          </Card>
        </>
      )}
    </Frame>
  )
}

export function ShippingStatusPage() {
  const query = useQuery({
    queryKey: ['dsh', 'shipping'],
    queryFn: () => apiFetch<ShippingStatus>('/dsh/shipping'),
  })
  const data = query.data
  return (
    <Frame
      note="[가정] 납기 준수 = 출하 완료일이 납기일 이내. 납기일이 없는 건은 판단에서 뺍니다. 출하 중량은 출하 줄(길이 × 수량 × 규격 단중)이나 kg 단위 수주 수량으로 셉니다. 둘 다 없으면 중량을 모르는 건입니다. 금액은 다루지 않습니다."
      charts={<ShippingChartsView />}
      error={query.error}
      loading={query.isPending}
    >
      {data && (
        <>
          <Card size="small" title={`출하 (기준일 ${data.today})`}>
            <Flex gap={32} wrap>
              <Statistic title="출하 완료" value={data.shipped_count} suffix="건" />
              {data.delivery_rate_visible && (
                <>
                  <Statistic title="납기 안" value={data.on_time_count ?? '값 없음'} suffix="건" />
                  <Statistic title="납기 넘김" value={data.late_count ?? '값 없음'} suffix="건" />
                  <Statistic
                    title={
                      <>
                        납기 준수율{' '}
                        <HelpNote label="">
                          납기 준수 = 출하 완료일이 납기일 이내(납기일이 없는 건은 뺍니다). 계산식은 [가정]입니다. 실제 정의가 확정되면 바뀝니다.
                        </HelpNote>
                      </>
                    }
                    value={rate(data.on_time_rate)}
                  />
                </>
              )}
              <Statistic title="출하 예정만 등록" value={data.planned_count} suffix="건" />
            </Flex>
          </Card>
          <Card size="small" title={`아직 출하하지 않은 ${word('production_order')} ${data.unshipped_order_count}건`}>
            <Flex gap={32} wrap style={{ marginBottom: 12 }}>
              <Statistic title="납기 지남" value={data.overdue_count} suffix="건" />
              <Statistic title={`납기 ${data.soon_days}일 이내`} value={data.due_soon_count} suffix="건" />
              <Statistic title="납기일 없음(판단 안 함)" value={data.no_due_date_unshipped_count} suffix="건" />
            </Flex>
            <Table
              rowKey={orderRowKey}
              size="small"
              pagination={false}
              dataSource={data.pending}
              locale={{ emptyText: `납기가 지났거나 ${data.soon_days}일 이내인 미출하 건이 없습니다.` }}
              columns={[
                { title: '수주번호', dataIndex: 'order_no' },
                ...workOrderColumn(),
                { title: productLabel(), dataIndex: 'product_name' },
                { title: '고객사', dataIndex: 'customer_name' },
                { title: '납기', dataIndex: 'due_date', hidden: dueDatesHidden() },
                { title: '남은 날', hidden: dueDatesHidden(), render: (_, r) => dueText(r.days_to_due) },
                { title: '출하 예정일', render: (_, r) => r.planned_ship_date ?? '-' },
                {
                  title: finalStageLabel(),
                  render: (_, r) => (r.packed ? <Tag color="green">{finalStageLabel()} 완료</Tag> : <Tag>{finalStageLabel()} 전</Tag>),
                },
              ]}
            />
          </Card>
          <Card size="small" title="월별 출하(출하 완료일 기준)">
            <Table
              rowKey="month"
              size="small"
              pagination={false}
              dataSource={data.monthly}
              locale={{ emptyText: '출하 완료 건이 없습니다.' }}
              columns={[
                { title: '월', dataIndex: 'month' },
                { title: '출하 완료', dataIndex: 'shipped_count', align: 'right' },
                ...(data.delivery_rate_visible
                  ? [
                      { title: '납기 안', dataIndex: 'on_time_count', align: 'right' as const },
                      { title: '납기 넘김', dataIndex: 'late_count', align: 'right' as const },
                    ]
                  : []),
              ]}
            />
          </Card>
        </>
      )}
    </Frame>
  )
}
