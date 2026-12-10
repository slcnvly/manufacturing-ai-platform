// PRC-04 공정이력조회(번호 하나로 제작 건의 공정 진행 이력), PRC-05 공정데이터 분석(공정별 소요 시간·병목). 읽기 전용.
// 소요·대기 시간은 두 시각이 모두 있을 때만 서버가 계산한다. 없으면 "없음"이다(0이 아니다).
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, DatePicker, Flex, Input, Spin, Statistic, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { ApiError, apiFetch, errorMessage } from '../api/client'
import type { ProcessAnalysis, ProcessHistory, ProcessStat } from '../api/types'
import { word } from '../auth/companyWords'
import { DataSourceTag } from '../components/DataSourceTag'
import { HelpNote } from '../components/HelpNote'
import { PageTitle } from '../components/PageTitle'
import { SyntheticNote } from '../components/SyntheticNote'

type Range = [Dayjs | null, Dayjs | null] | null

const MATCHED: Record<ProcessHistory['matched_by'], () => string> = {
  order: () => '수주번호',
  work_order: () => '작업지시번호',
  product_lot: () => '제품 LOT 번호',
  shipment: () => '출하번호',
  material_lot: () => `원자재 LOT 번호(이 LOT을 쓴 ${word('production_order')})`,
}
const STATE = { not_started: '시작 전', in_progress: '진행 중', completed: '완료' } as const

function dateTime(value: string | null): string {
  return value === null ? '-' : new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
}

function span(seconds: number | null): string {
  if (seconds === null) return '없음'
  const hours = Math.floor(seconds / 3600)
  const days = Math.floor(hours / 24)
  return days > 0 ? `${days}일 ${hours % 24}시간` : `${hours}시간 ${Math.floor((seconds % 3600) / 60)}분`
}

interface NumberCandidate {
  kind: string
  number: string
  label: string
}
const CANDIDATE_KIND: Partial<Record<string, string>> = {
  order: '수주번호',
  work_order: '작업지시번호',
  product_lot: '제품 LOT',
  shipment: '출하번호',
  material_lot: '원자재 LOT',
}

export function ProcessHistoryPage() {
  const [text, setText] = useState('')
  const [key, setKey] = useState('')
  const history = useQuery({
    queryKey: ['prc', 'history', key],
    queryFn: () => apiFetch<ProcessHistory>('/prc/history', { query: { q: key } }),
    enabled: key !== '',
    retry: false,
  })
  const notFound = history.error instanceof ApiError && history.error.status === 404
  const data = history.data
  // 번호 전체가 맞지 않으면 그 글자가 들어간 번호를 후보로 보여 주고 고르게 한다(두 글자부터)
  const candidates = useQuery({
    queryKey: ['prc', 'number-candidates', key],
    queryFn: () => apiFetch<{ items: NumberCandidate[] }>('/prc/number-candidates', { query: { q: key } }),
    enabled: notFound && key.length >= 2,
  })
  const found = candidates.data?.items ?? []
  const recent = useQuery({
    queryKey: ['prc', 'recent-numbers'],
    queryFn: () => apiFetch<{ items: NumberCandidate[] }>('/prc/recent-numbers'),
    enabled: key === '',
  })
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <Input.Search
        allowClear
        value={text}
        onChange={(event) => setText(event.target.value)}
        placeholder="수주번호·작업지시번호·제품 LOT·출하번호·원자재 LOT(일부만 넣으면 후보에서 고릅니다)"
        style={{ maxWidth: 560 }}
        onSearch={(value) => setKey(value.trim())}
      />
      {/* 찾기 전에는 최근 건을 보여 준다(빈 화면으로 두지 않는다) */}
      {key === '' && (
        <Card size="small" title={`최근 ${word('production_order')}(눌러서 조회)`} aria-label="최근 건">
          {recent.isError ? (
            <Alert type="error" showIcon title={errorMessage(recent.error)} />
          ) : (
            <Table<NumberCandidate>
              size="small"
              rowKey={(row) => `${row.kind}|${row.number}`}
              pagination={false}
              loading={recent.isFetching}
              dataSource={recent.data?.items ?? []}
              locale={{ emptyText: `등록한 ${word('production_order')}이 아직 없습니다.` }}
              onRow={(row) => ({
                onClick: () => {
                  setText(row.number)
                  setKey(row.number)
                },
                style: { cursor: 'pointer' },
              })}
              columns={[
                { title: '수주번호', dataIndex: 'number' },
                { title: '내용', dataIndex: 'label' },
              ]}
            />
          )}
          <Typography.Text type="secondary">
            다른 번호는 위에서 찾습니다. 원자재 LOT 번호를 넣으면 그 LOT을 쓴 {word('production_order')}이 모두 나옵니다.
          </Typography.Text>
        </Card>
      )}
      {notFound && (
        <Card size="small" title={`"${key}"와 정확히 같은 번호는 없습니다. 이 글자가 들어간 번호 ${found.length}건`} aria-label="번호 후보">
          {candidates.isError ? (
            <Alert type="error" showIcon title={errorMessage(candidates.error)} />
          ) : found.length === 0 ? (
            <Typography.Text>{candidates.isFetching ? '찾는 중입니다.' : '일치하는 번호가 없습니다. 번호를 두 글자 이상 넣어 다시 찾아 주세요.'}</Typography.Text>
          ) : (
            <Table<NumberCandidate>
              size="small"
              rowKey={(row) => `${row.kind}|${row.number}`}
              pagination={false}
              dataSource={found}
              onRow={(row) => ({
                onClick: () => {
                  setText(row.number)
                  setKey(row.number)
                },
                style: { cursor: 'pointer' },
              })}
              columns={[
                { title: '번호(눌러서 조회)', dataIndex: 'number' },
                { title: '종류', key: 'kind', render: (_, row) => CANDIDATE_KIND[row.kind] ?? row.kind },
                { title: '내용', dataIndex: 'label' },
              ]}
            />
          )}
        </Card>
      )}
      {history.isError && !notFound && <Alert type="error" showIcon title={errorMessage(history.error)} />}
      {history.isFetching && <Spin />}
      {data && (
        <>
          {data.data_kind === 'synthetic' && (
            <SyntheticNote text="이 공정 이력은 가상 데이터이며 실제 생산 실적이 아닙니다." />
          )}
          <Typography.Text>
            {MATCHED[data.matched_by]()}로 찾음 · {word('production_order')} {data.orders.length}건{data.truncated ? ' (50건까지만 표시)' : ''}
          </Typography.Text>
          {data.orders.map((item) => (
            <Card
              key={item.order.id}
              size="small"
              title={`${item.order.order_no} ${item.order.product_name} — ${item.order.customer_name}`}
              extra={<DataSourceTag source={item.order.data_source} />}
            >
              <Flex gap={8} wrap align="center" style={{ marginBottom: 8 }}>
                <Tag color={item.order.state === 'completed' ? 'green' : item.order.state === 'in_progress' ? 'blue' : 'default'}>
                  {STATE[item.order.state]}
                </Tag>
                <Typography.Text>
                  작업지시 {item.order.work_order_no ?? '없음'} (확정 {dateTime(item.order.work_order_confirmed_at)}) · 납기{' '}
                  {item.order.due_date ?? '없음'} · 제품 LOT {item.product_lot_no ?? '출하 전'} · 출하 완료 {dateTime(item.shipped_at)}
                </Typography.Text>
                {item.claim_count > 0 && <Tag color="red">클레임 {item.claim_count}건</Tag>}
                <Typography.Text type="secondary">
                  도면 {item.drawing_no ?? '없음'}
                  {item.drawing_no !== null && (item.drawing_file_id === null ? ' (시스템에 없음)' : ' (시스템에 있음)')} · 견적{' '}
                  {item.quote_no ?? '없음'}
                  {item.quote_no !== null && (item.quote_document_id === null ? ' (시스템에 없음)' : ' (시스템에 있음)')}
                </Typography.Text>
              </Flex>
              <Table
                rowKey="process_code"
                size="small"
                pagination={false}
                dataSource={item.processes}
                scroll={{ x: 'max-content' }}
                locale={{ emptyText: '이 회사의 공정 목록이 비어 있습니다.' }}
                columns={[
                  { title: '공정', render: (_, r) => `${r.process_code} ${r.process_name}` },
                  { title: '구분', render: (_, r) => (r.is_outsourced ? <Tag color="purple">외주</Tag> : '사내') },
                  { title: '앞 공정 뒤 대기', align: 'right', render: (_, r) => span(r.wait_seconds) },
                  { title: '시작', render: (_, r) => dateTime(r.started_at) },
                  { title: '종료', render: (_, r) => dateTime(r.ended_at) },
                  { title: '소요', align: 'right', render: (_, r) => span(r.duration_seconds) },
                  { title: '외주처', render: (_, r) => r.vendor_name ?? '-' },
                  { title: '비고', render: (_, r) => r.remarks ?? '-' },
                ]}
              />
            </Card>
          ))}
        </>
      )}
    </Flex>
  )
}

export function ProcessAnalysisPage() {
  const [range, setRange] = useState<Range>(null)
  const dateFrom = range?.[0]?.format('YYYY-MM-DD')
  const dateTo = range?.[1]?.format('YYYY-MM-DD')
  const query = useQuery({
    queryKey: ['prc', 'analysis', dateFrom, dateTo],
    queryFn: () =>
      apiFetch<ProcessAnalysis>('/prc/analysis', {
        query: { ...(dateFrom ? { date_from: dateFrom } : {}), ...(dateTo ? { date_to: dateTo } : {}) },
      }),
  })
  const data = query.data
  const nameOf = (code: string | null) => data?.processes.find((p) => p.process_code === code)?.process_name ?? '없음'
  const hours = (value: string | null) => (value === null ? '없음' : `${value}시간`)
  const columns: TableColumnsType<ProcessStat> = [
    {
      title: '공정',
      render: (_, r) => (
        <Flex gap={4} align="center">
          {`${r.process_code} ${r.process_name}`}
          {r.process_code === data?.longest_process_code && <Tag color="red">가장 긺</Tag>}
          {r.process_code === data?.most_running_process_code && <Tag color="orange">진행 중 최다</Tag>}
        </Flex>
      ),
    },
    { title: '구분', render: (_, r) => (r.is_outsourced ? <Tag color="purple">외주</Tag> : '사내') },
    { title: '잰 실적', dataIndex: 'measured_count', align: 'right' },
    { title: '평균 소요', align: 'right', render: (_, r) => hours(r.average_hours) },
    { title: '최소', align: 'right', render: (_, r) => hours(r.min_hours) },
    { title: '최대', align: 'right', render: (_, r) => hours(r.max_hours) },
    { title: '비중', align: 'right', render: (_, r) => (r.share === null ? '없음' : `${r.share}%`) },
    { title: '앞 공정 뒤 평균 대기', align: 'right', render: (_, r) => `${hours(r.average_wait_hours)} (${r.waited_count}건)` },
    { title: '지금 진행 중', dataIndex: 'running_count', align: 'right' },
    { title: '시각 누락', dataIndex: 'missing_time_count', align: 'right' },
  ]
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      {data?.data_kind === 'synthetic' && (
        <SyntheticNote text="이 화면의 소요 시간은 가상 데이터로 계산한 값이며 실제 실적이 아닙니다." />
      )}
      <Flex gap={8} align="center" wrap>
        <Typography.Text>기간(공정 종료일)</Typography.Text>
        <DatePicker.RangePicker allowEmpty={[true, true]} value={range} onChange={(value) => setRange(value)} />
        <Typography.Text type="secondary">비워 두면 전체 기간입니다. "지금 진행 중"·"시각 누락"은 기간과 무관한 지금 값입니다.</Typography.Text>
      </Flex>
      <HelpNote>
        [가정] 병목은 하나로 판정하지 않고 "평균 소요 시간이 가장 긴 공정"과 "지금 진행 중인 건이 가장 많은 공정"을 각각 표시합니다. 시작·종료가
        모두 있는 실적만 평균에 넣습니다. 수율·불량률·공정 조건과의 통합 분석은 자료가 없습니다.
      </HelpNote>
      {query.isError && <Alert type="error" showIcon title={errorMessage(query.error)} />}
      {query.isPending && <Spin />}
      {data && (
        <>
          <Card size="small">
            <Flex gap={32} wrap>
              <Statistic title="공정 평균 소요 시간의 합" value={data.total_average_hours ?? '값 없음'} suffix={data.total_average_hours === null ? undefined : '시간'} />
              <Statistic title="평균 소요 시간이 가장 긴 공정" value={nameOf(data.longest_process_code)} />
              <Statistic title="지금 진행 중인 건이 가장 많은 공정" value={nameOf(data.most_running_process_code)} />
            </Flex>
          </Card>
          <Table<ProcessStat>
            rowKey="process_code"
            size="small"
            pagination={false}
            dataSource={data.processes}
            columns={columns}
            scroll={{ x: 'max-content' }}
            locale={{ emptyText: '이 회사의 공정 목록이 비어 있습니다.' }}
          />
        </>
      )}
    </Flex>
  )
}
