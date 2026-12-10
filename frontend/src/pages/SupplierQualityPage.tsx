// INB-04 공급처 품질분석: 공급처별 입고 LOT·입고검사 불합격률·납품 기간. 읽기 전용.
// 공급처 줄을 누르면 그 공급처의 납품 이력(입고 LOT 목록)을 아래에 보여 준다. 단가는 이 화면에 없다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, DatePicker, Flex, Spin, Statistic, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { MaterialLot, MaterialLotPage, SupplierQualityData, SupplierQualityRow } from '../api/types'
import { word } from '../auth/companyWords'
import { SyntheticNote } from '../components/SyntheticNote'

type Range = [Dayjs | null, Dayjs | null] | null

const COLUMNS: TableColumnsType<SupplierQualityRow> = [
  { title: '공급처', render: (_, r) => `${r.supplier_code} ${r.supplier_name}` },
  { title: '입고 LOT', dataIndex: 'lot_count', align: 'right' },
  { title: '검사받은 LOT', dataIndex: 'inspected_lot_count', align: 'right' },
  { title: '불합격 LOT', dataIndex: 'failed_lot_count', align: 'right' },
  { title: '불합격률', align: 'right', render: (_, r) => (r.fail_rate === null ? '값 없음' : `${r.fail_rate}%`) },
  { title: '검사 전 LOT', dataIndex: 'uninspected_lot_count', align: 'right' },
  { title: '입고 중량(kg)', dataIndex: 'total_weight_kg', align: 'right' },
  { title: '납품 기간', render: (_, r) => `${r.first_received_on} ~ ${r.last_received_on}` },
  { title: () => `쓴 ${word('production_order')}`, dataIndex: 'used_order_count', align: 'right' },
  {
    title: () => `그 ${word('production_order')}의 클레임(참고)`,
    align: 'right',
    render: (_, r) => (r.linked_claim_count > 0 ? <Tag color="red">{r.linked_claim_count}건</Tag> : '없음'),
  },
]

export function SupplierQualityPage() {
  const [range, setRange] = useState<Range>(null)
  const [selected, setSelected] = useState<SupplierQualityRow | null>(null)
  const dateFrom = range?.[0]?.format('YYYY-MM-DD')
  const dateTo = range?.[1]?.format('YYYY-MM-DD')
  const query = useQuery({
    queryKey: ['inb', 'supplier-quality', dateFrom, dateTo],
    queryFn: () =>
      apiFetch<SupplierQualityData>('/inb/supplier-quality', {
        query: { ...(dateFrom ? { date_from: dateFrom } : {}), ...(dateTo ? { date_to: dateTo } : {}) },
      }),
  })
  const lots = useQuery({
    queryKey: ['inb', 'supplier-lots', selected?.supplier_name],
    queryFn: () =>
      apiFetch<MaterialLotPage>('/inb/material-lots', { query: { q: selected?.supplier_name ?? '', page_size: 200 } }),
    enabled: selected !== null,
  })
  const data = query.data
  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        공급처 품질분석
      </Typography.Title>
      {data?.data_kind === 'synthetic' && (
        <SyntheticNote text="이 화면의 공급처와 숫자는 가상 데이터이며 실제 공급처 평가가 아닙니다." />
      )}
      <Flex gap={8} align="center" wrap>
        <Typography.Text>기간(입고일)</Typography.Text>
        <DatePicker.RangePicker allowEmpty={[true, true]} value={range} onChange={(value) => setRange(value)} />
        <Typography.Text type="secondary">비워 두면 전체 기간입니다.</Typography.Text>
      </Flex>
      <Typography.Text type="secondary">
        [가정] 불합격률 = 가장 최근 입고검사 결과가 불합격인 LOT ÷ 검사받은 LOT. 검사 전인 LOT은 분모에 넣지 않습니다. "그 {word('production_order')}의 클레임"은
        이 공급처 자재를 쓴 {word('production_order')}에 접수된 클레임 수이며, 원인이 그 자재라는 뜻은 아닙니다. 위험 공급처를 자동으로 판정하지 않습니다.
      </Typography.Text>
      {query.isError && <Alert type="error" showIcon title={errorMessage(query.error)} />}
      {query.isPending && <Spin />}
      {data && (
        <>
          <Card size="small">
            <Flex gap={32} wrap>
              <Statistic title="공급처" value={data.suppliers.length} suffix="곳" />
              <Statistic title="입고 LOT" value={data.lot_count} suffix="건" />
              <Statistic title="검사받은 LOT" value={data.inspected_lot_count} suffix="건" />
              <Statistic title="불합격 LOT" value={data.failed_lot_count} suffix="건" />
              <Statistic title="전체 불합격률" value={data.fail_rate === null ? '값 없음' : `${data.fail_rate}%`} />
            </Flex>
          </Card>
          <Table<SupplierQualityRow>
            rowKey="supplier_code"
            size="small"
            pagination={false}
            dataSource={data.suppliers}
            columns={COLUMNS}
            scroll={{ x: 'max-content' }}
            locale={{ emptyText: '입고 내역이 없습니다.' }}
            onRow={(row) => ({ onClick: () => setSelected(row), style: { cursor: 'pointer' } })}
          />
          <Typography.Text type="secondary">공급처 줄을 누르면 납품 이력이 아래에 나옵니다.</Typography.Text>
        </>
      )}
      {selected && (
        <Card size="small" title={`납품 이력 — ${selected.supplier_code} ${selected.supplier_name} (이름으로 찾은 입고 LOT, 최대 200건)`}>
          {lots.isError && <Alert type="error" showIcon title={errorMessage(lots.error)} />}
          <Table<MaterialLot>
            rowKey="id"
            size="small"
            loading={lots.isFetching}
            pagination={{ pageSize: 10, showSizeChanger: false }}
            dataSource={lots.data?.items.filter((lot) => lot.supplier_name === selected.supplier_name)}
            columns={[
              { title: '입고일', dataIndex: 'received_on' },
              { title: '원자재 LOT', dataIndex: 'lot_no' },
              { title: '재질', dataIndex: 'material_grade' },
              { title: '규격', dataIndex: 'spec' },
              { title: '중량(kg)', dataIndex: 'weight_kg', align: 'right' },
              {
                title: '입고검사',
                render: (_, r) =>
                  r.latest_inspection === null ? <Tag>검사 전</Tag> : r.latest_inspection === 'pass' ? <Tag color="green">합격</Tag> : <Tag color="red">불합격</Tag>,
              },
              { title: `쓴 ${word('production_order')}`, dataIndex: 'used_order_count', align: 'right' },
            ]}
          />
        </Card>
      )}
    </Flex>
  )
}
