// HUB-02 데이터조회(V0.5): 확정된 수주 조회. 필터(수주일자 기간·거래처·품목·업로드 배치), 서버 페이지네이션.
// 수량·단가는 서버가 준 Decimal 문자열을 그대로 표시한다(부동소수점 변환 없음).
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Alert, Collapse, DatePicker, Flex, Input, InputNumber, Table, Tag } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { SalesOrderPage, SalesOrderRow } from '../api/types'
import { dueDatesHidden } from '../auth/companyWords'
import { ListSummary } from '../components/ListSummary'
import { PageTitle } from '../components/PageTitle'
import { WorkBoard } from '../components/WorkBoard'

type DateRange = [Dayjs | null, Dayjs | null] | null

interface Filters {
  range: DateRange
  customerCode: string
  itemCode: string
  batchId: number | null
}

const EMPTY: Filters = { range: null, customerCode: '', itemCode: '', batchId: null }

export function SalesOrdersPage() {
  const [filters, setFilters] = useState<Filters>(EMPTY)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)

  // 화면 위 요약에서 고른 조건(없으면 null). 고르면 다른 조건은 비운다
  const [focus, setFocus] = useState<string | null>(null)
  const pickFocus = (next: string | null) => {
    setFocus(next)
    setFilters(EMPTY)
    setPage(1)
  }

  const update = (next: Partial<Filters>) => {
    setFilters((prev) => ({ ...prev, ...next }))
    setPage(1)
  }

  const query = {
    order_date_from: filters.range?.[0]?.format('YYYY-MM-DD'),
    order_date_to: filters.range?.[1]?.format('YYYY-MM-DD'),
    customer_code: filters.customerCode.trim() || undefined,
    item_code: filters.itemCode.trim() || undefined,
    batch_id: filters.batchId ?? undefined,
    focus: focus ?? undefined,
    page,
    page_size: pageSize,
  }
  const orders = useQuery({
    queryKey: ['hub', 'sales-orders', query],
    queryFn: () => apiFetch<SalesOrderPage>('/hub/sales-orders', { query }),
    placeholderData: keepPreviousData,
  })

  const columns: TableColumnsType<SalesOrderRow> = [
    {
      title: '수주번호',
      dataIndex: 'order_no',
      fixed: 'left',
      render: (value: string, r) => (
        <Flex gap={6}>
          {value}
          {r.date_check_needed && <Tag color="orange">날짜 확인 필요</Tag>}
        </Flex>
      ),
    },
    { title: '행', dataIndex: 'line_no', width: 50 },
    { title: '수주일자', dataIndex: 'order_date' },
    {
      title: '거래처',
      key: 'customer',
      render: (_, r) => `${r.customer_name} (${r.customer_code})`,
    },
    { title: '품목', key: 'item', render: (_, r) => `${r.item_name} (${r.item_code})` },
    { title: '수량', dataIndex: 'quantity', align: 'right' },
    { title: '단위', dataIndex: 'unit' },
    // 금액을 볼 수 없는 역할에는 단가 열이 없다(서버도 값을 보내지 않는다)
    ...(orders.data?.prices_visible
      ? [{ title: '단가', dataIndex: 'unit_price', align: 'right' as const, render: (v: string | null) => v ?? '-' }]
      : []),
    { title: '납기일', dataIndex: 'due_date', hidden: dueDatesHidden(), render: (v: string | null) => v ?? '-' },
    { title: '출하일', dataIndex: 'shipped_on', render: (v: string | null) => v ?? '-' },
    { title: '도면번호', dataIndex: 'drawing_no', render: (v: string | null) => v ?? '-' },
    { title: '견적번호', dataIndex: 'quote_no', render: (v: string | null) => v ?? '-' },
    { title: '비고', dataIndex: 'remarks', render: (v: string | null) => v ?? '-' },
    { title: '배치', dataIndex: 'batch_id', render: (v: number) => `#${v}` },
  ]

  return (
    <>
      <PageTitle spaced />
      {/* 기본 화면은 "지금 처리할 것"이다. 수주 줄 전체와 검색은 한 번 더 들어가면 나온다 */}
      <WorkBoard />
      <Collapse
        size="small"
        style={{ marginTop: 12 }}
        items={[{ key: 'all', label: '전체 목록·검색(수주 줄 전체)', children: allOrders() }]}
      />
    </>
  )

  function allOrders() {
    return (
      <Flex vertical gap={12}>
        <ListSummary screen="sales_orders" scope="hub" focus={focus} onFocus={pickFocus} />
        <Flex gap={8} wrap>
          <DatePicker.RangePicker
            value={filters.range}
            onChange={(range) => update({ range })}
            placeholder={['수주일자 시작', '수주일자 끝']}
          />
          <Input
            allowClear
            prefix="거래처"
            placeholder="거래처코드"
            style={{ width: 200 }}
            value={filters.customerCode}
            onChange={(e) => update({ customerCode: e.target.value })}
          />
          <Input
            allowClear
            prefix="품목"
            placeholder="품목코드"
            style={{ width: 200 }}
            value={filters.itemCode}
            onChange={(e) => update({ itemCode: e.target.value })}
          />
          <InputNumber<number>
            prefix="올린 묶음"
            placeholder="업로드 배치 번호"
            style={{ width: 230 }}
            min={1}
            precision={0}
            value={filters.batchId}
            onChange={(value) => update({ batchId: value })}
          />
        </Flex>
        {orders.isError && <Alert type="error" showIcon title={errorMessage(orders.error)} />}
        <Table<SalesOrderRow>
          rowKey="id"
          size="small"
          columns={columns}
          dataSource={orders.data?.items}
          loading={orders.isFetching}
          scroll={{ x: 'max-content' }}
          locale={{ emptyText: '조회된 수주가 없습니다. 데이터통합관리에서 수주 엑셀을 업로드·확정해 주세요.' }}
          pagination={{
            current: page,
            pageSize,
            total: orders.data?.total ?? 0,
            showSizeChanger: true,
            pageSizeOptions: [20, 50, 100, 200],
            showTotal: (total) => `총 ${total}건`,
            onChange: (nextPage, nextSize) => {
              setPage(nextSize === pageSize ? nextPage : 1)
              setPageSize(nextSize)
            },
          }}
        />
      </Flex>
    )
  }
}
