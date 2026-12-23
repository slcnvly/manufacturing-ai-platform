// INB-02 원자재 이력조회: 원자재 LOT 하나의 입고 → 입고검사 → 사용한 제작 건 → 출하 → 클레임. 읽기 전용.
// LOT 번호를 직접 넣거나 검색 결과에서 고른다. 단가는 이 화면에 없다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Descriptions, Flex, Input, Statistic, Table, Tag } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { useSearchParams } from 'react-router'
import { ApiError, apiFetch, errorMessage } from '../api/client'
import type { LotHistory, LotUsedOrder, MaterialLotPage } from '../api/types'
import { word } from '../auth/companyWords'
import { DataSourceTag } from '../components/DataSourceTag'
import { ListSummary } from '../components/ListSummary'
import { PageTitle } from '../components/PageTitle'

function dateTime(value: string | null): string {
  return value === null ? '-' : new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
}

function ResultTag({ result }: { result: 'pass' | 'fail' | null }) {
  if (result === null) return <Tag>검사 전</Tag>
  return result === 'pass' ? <Tag color="green">합격</Tag> : <Tag color="red">불합격</Tag>
}

const ORDER_COLUMNS: TableColumnsType<LotUsedOrder> = [
  { title: '수주번호', dataIndex: 'order_no' },
  { title: '작업지시', dataIndex: 'work_order_no', render: (_, r) => r.work_order_no ?? '-' },
  { title: '제품', dataIndex: 'product_name' },
  { title: '고객사', dataIndex: 'customer_name' },
  { title: '납기', dataIndex: 'due_date', render: (_, r) => r.due_date ?? '-' },
  {
    title: '출하',
    render: (_, r) =>
      r.shipped_at === null ? <Tag color="blue">출하 전</Tag> : <Tag color="green">출하 완료</Tag>,
  },
  { title: '제품 LOT', dataIndex: 'product_lot_no', render: (_, r) => r.product_lot_no ?? '-' },
  { title: '출하 시각', render: (_, r) => dateTime(r.shipped_at) },
  {
    title: '클레임',
    dataIndex: 'claim_count',
    render: (_, r) => (r.claim_count > 0 ? <Tag color="red">{r.claim_count}건</Tag> : '없음'),
  },
]

export function LotHistoryPage() {
  // 다른 화면(입고 데이터관리)에서 "?lot=번호"로 넘어오면 그 LOT의 이력을 바로 보여 준다
  const [params] = useSearchParams()
  const [keyword, setKeyword] = useState('')
  const [lotNo, setLotNo] = useState(() => params.get('lot') ?? '')

  // 화면 위 요약에서 고른 조건(없으면 null). 고르면 그 조건의 LOT을 50건까지 보여 준다
  const [focus, setFocus] = useState<string | null>(null)
  const candidates = useQuery({
    queryKey: ['inb', 'lot-candidates', keyword, focus],
    queryFn: () =>
      apiFetch<MaterialLotPage>('/inb/material-lots', {
        query: focus ? { focus, page_size: 50 } : { q: keyword, page_size: 10 },
      }),
    // 찾기 전에는 최근 입고한 것을 보여 준다(빈 화면으로 두지 않는다)
    enabled: lotNo === '',
  })
  const history = useQuery({
    queryKey: ['inb', 'lot-history', lotNo],
    queryFn: () => apiFetch<LotHistory>('/inb/lot-history', { query: { lot_no: lotNo } }),
    enabled: lotNo !== '',
    retry: false,
  })
  const notFound = history.error instanceof ApiError && history.error.status === 404
  const data = history.data

  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <ListSummary
        screen="lot_history"
        scope="inb"
        focus={focus}
        onFocus={(next) => {
          setFocus(next)
          setKeyword('')
          setLotNo('')
        }}
      />
      <Input.Search
        allowClear
        placeholder="원자재 LOT 번호(일부만 넣어도 됩니다) 또는 재질·공급처"
        style={{ maxWidth: 480 }}
        onSearch={(value) => {
          setFocus(null)
          setKeyword(value.trim())
          setLotNo('')
        }}
      />
      {candidates.isError && <Alert type="error" showIcon title={errorMessage(candidates.error)} />}
      {lotNo === '' && (
        <Table
          rowKey="id"
          size="small"
          aria-label={keyword === '' ? '최근 입고' : '찾은 원자재 LOT'}
          title={() => (keyword === '' ? '최근 입고한 원자재 LOT(눌러서 이력 보기). 다른 LOT은 위에서 찾습니다.' : `"${keyword}"로 찾은 원자재 LOT`)}
          loading={candidates.isFetching}
          dataSource={candidates.data?.items}
          pagination={false}
          locale={{ emptyText: keyword === '' ? '입고한 원자재 LOT이 아직 없습니다.' : '찾는 원자재 LOT이 없습니다.' }}
          footer={() =>
            (candidates.data?.total ?? 0) > 10 ? `총 ${candidates.data?.total}건 중 최근 10건만 표시` : null
          }
          onRow={(row) => ({ onClick: () => setLotNo(row.lot_no), style: { cursor: 'pointer' } })}
          columns={[
            { title: '원자재 LOT(눌러서 이력 보기)', dataIndex: 'lot_no' },
            { title: '입고일', dataIndex: 'received_on' },
            { title: '공급처', dataIndex: 'supplier_name' },
            { title: '재질', dataIndex: 'material_grade' },
            { title: '규격', dataIndex: 'spec' },
          ]}
        />
      )}
      {notFound && <Alert type="warning" showIcon title="원자재 LOT을 찾을 수 없습니다." />}
      {history.isError && !notFound && <Alert type="error" showIcon title={errorMessage(history.error)} />}
      {data && (
        <>
          <Card size="small" title="입고">
            <Descriptions size="small" column={{ xs: 1, md: 3 }}>
              <Descriptions.Item label="원자재 LOT">{data.lot.lot_no}</Descriptions.Item>
              <Descriptions.Item label="입고일">{data.lot.received_on}</Descriptions.Item>
              <Descriptions.Item label="공급처">{data.lot.supplier_name}</Descriptions.Item>
              <Descriptions.Item label="재질">{data.lot.material_grade}</Descriptions.Item>
              <Descriptions.Item label="규격">{data.lot.spec}</Descriptions.Item>
              <Descriptions.Item label="중량(kg)">{data.lot.weight_kg}</Descriptions.Item>
              <Descriptions.Item label="성적서 번호">{data.lot.mill_cert_no ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="입고검사">
                <ResultTag result={data.latest_inspection} />
              </Descriptions.Item>
              <Descriptions.Item label="출처">
                <DataSourceTag source={data.lot.data_source} />
              </Descriptions.Item>
            </Descriptions>
          </Card>
          <Card size="small" title="영향 범위(이 LOT을 쓴 곳)">
            <Flex gap={32} wrap>
              <Statistic title={word('production_order')} value={data.impact.order_count} suffix="건" />
              <Statistic title="출하 완료" value={data.impact.shipped_count} suffix="건" />
              <Statistic title="출하 전" value={data.impact.not_shipped_count} suffix="건" />
              <Statistic title="고객사" value={data.impact.customer_count} suffix="곳" />
              <Statistic title="클레임" value={data.impact.claim_count} suffix="건" />
            </Flex>
          </Card>
          <Card size="small" title="검사 기록">
            <Table
              rowKey={(r) => `${r.inspection_type}-${r.inspected_at}`}
              size="small"
              pagination={false}
              dataSource={data.inspections}
              locale={{ emptyText: '검사 기록이 없습니다.' }}
              columns={[
                { title: '검사', dataIndex: 'inspection_name' },
                { title: '결과', render: (_, r) => <ResultTag result={r.result} /> },
                { title: '검사 시각', render: (_, r) => dateTime(r.inspected_at) },
                { title: '검사자', render: (_, r) => r.inspector ?? '-' },
                { title: '내용', render: (_, r) => r.details ?? '-' },
              ]}
            />
          </Card>
          <Card size="small" title={`사용한 ${word('production_order')}과 출하`}>
            <Table<LotUsedOrder>
              // 만드는 일 한 건에 출하(제품 LOT)가 여러 개면 줄도 여러 개다
              rowKey={(r) => `${r.order_no}|${r.work_order_no ?? ''}|${r.shipment_no ?? ''}`}
              size="small"
              pagination={false}
              scroll={{ x: 'max-content' }}
              dataSource={data.orders}
              columns={ORDER_COLUMNS}
              locale={{ emptyText: `이 LOT을 쓴 ${word('production_order')}이 없습니다.` }}
            />
          </Card>
        </>
      )}
    </Flex>
  )
}
