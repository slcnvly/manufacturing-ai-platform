// SHP-01 출하관리: 출하 등록·수정·조회. 출하 1건 = 제품 LOT 1개 = 제작 건 1건.
// 출하번호·제품 LOT은 서버가 부여한다. 필수 검사에 합격한 제작 건만 출하 완료를 넣을 수 있다(서버가 판단).
import { EditOutlined, PlusOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, DatePicker, Flex, Form, Input, Modal, Segmented, Select, Table, Tag, Typography } from 'antd'
import type { TableColumnType, TableColumnsType } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { Shipment, ShipmentLine, ShipmentPage, ShippableOrder } from '../api/types'
import { useMe } from '../auth/context'
import { dueDatesHidden, manyLots, productLabel, shipmentColumns, shipmentLineColumns, word } from '../auth/companyWords'
import { BundleCheckBox, BundleLabelButton } from '../components/Bundles'
import { useCurrentCase } from '../components/currentCase'
import { HelpNote } from '../components/HelpNote'
import { ListSummary } from '../components/ListSummary'
import { LateSplit } from '../components/LateSplit'
import { PageTitle } from '../components/PageTitle'

const PAGE_SIZE = 20
type StateFilter = 'all' | 'planned' | 'shipped'

interface ShipmentForm {
  production_order_id?: number
  product_lot_no?: string
  planned_ship_date?: Dayjs | null
  shipped_at?: Dayjs | null
  remarks?: string
  quantity?: string
}

function blankToNull(value: string | undefined): string | null {
  const trimmed = value?.trim() ?? ''
  return trimmed === '' ? null : trimmed
}

function dateTime(value: string | null): string {
  return value === null ? '-' : new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
}

function OnTimeTag({ shipment }: { shipment: Shipment }) {
  if (shipment.shipped_at === null) return <Tag color="blue">출하 전</Tag>
  // 납기 비율을 숨긴 환경에서는 서버가 납기와 판단을 보내지 않는다(ADM-04)
  if (dueDatesHidden()) return <Tag color="green">출하 완료</Tag>
  if (shipment.on_time === null) return <Tag>납기일 없음</Tag>
  return shipment.on_time ? <Tag color="green">납기 안</Tag> : <Tag color="red">납기 넘김</Tag>
}

// 출하 줄(출하 서류의 줄): 줄이 있는 출하는 펼쳐서 본다. 칸의 순서와 머리글은 회사 프로필이 정한다.
function ShipmentLines({ shipment }: { shipment: Shipment }) {
  const canCheck = useMe().actions.includes('shipment.write')
  const lines = useQuery({
    queryKey: ['shp', 'shipments', shipment.id, 'lines'],
    queryFn: () => apiFetch<{ items: ShipmentLine[] }>(`/shp/shipments/${shipment.id}/lines`),
  })
  const cells: Record<string, TableColumnType<ShipmentLine>> = {
    line_no: { dataIndex: 'line_no', width: 60 },
    name: { dataIndex: 'name' },
    spec: { key: 'spec', render: (_, r) => r.spec_code ?? '-' },
    length: { dataIndex: 'length_mm', align: 'right' },
    quantity: { dataIndex: 'quantity', align: 'right' },
    bundle: {
      key: 'bundle',
      render: (_, r) =>
        r.bundle_no === null ? (
          '-'
        ) : (
          <>
            {r.bundle_no} {r.checked_at !== null && <Tag color="green">확인함</Tag>}
          </>
        ),
    },
  }
  if (lines.isError) return <Alert type="error" showIcon title={errorMessage(lines.error)} />
  return (
    <div role="group" aria-label={`출하 줄 ${shipment.shipment_no}`}>
      {shipment.bundle_count > 0 && canCheck && shipment.shipped_at === null && <BundleCheckBox shipment={shipment} />}
      <Table<ShipmentLine>
        size="small"
        rowKey="line_no"
        loading={lines.isLoading}
        pagination={false}
        dataSource={lines.data?.items}
        columns={shipmentLineColumns()
          .filter(([cell]) => cell in cells)
          .map(([cell, title]) => ({ title, ...cells[cell] }))}
      />
      {shipment.bundle_count > 0 && (
        <div style={{ marginTop: 8 }}>
          <BundleLabelButton shipment={shipment} />
        </div>
      )}
    </div>
  )
}

// 출하 줄을 쓰는 회사에서만, 줄이 있는 출하에만 펼침 단추가 나온다
function lineExpand() {
  if (shipmentLineColumns().length === 0) return undefined
  return {
    rowExpandable: (r: Shipment) => r.line_count > 0,
    expandedRowRender: (r: Shipment) => <ShipmentLines shipment={r} />,
  }
}

// 오늘 나갈 것: 오늘까지 나갈 출하 예정을 먼저 보여 주고, 한 줄에서 수량을 확인하고 출하 완료까지 누른다.
// 칸의 순서와 머리글은 회사가 쓰는 출하 서류를 따른다(회사 프로필). 검사가 끝나지 않은 건은 서버가 이유와 함께 막는다.
function TodayShipments({ canWrite }: { canWrite: boolean }) {
  const { message, modal } = App.useApp()
  const client = useQueryClient()
  const today = dayjs().format('YYYY-MM-DD')
  const planned = useQuery({
    queryKey: ['shp', 'shipments', 'today'],
    queryFn: () => apiFetch<ShipmentPage>('/shp/shipments', { query: { state: 'planned', page: 1, page_size: 100 } }),
  })
  const [blocked, setBlocked] = useState<Record<number, string>>({})
  const complete = useMutation({
    mutationFn: (row: Shipment) =>
      apiFetch<Shipment>(`/shp/shipments/${row.id}`, {
        method: 'PATCH',
        body: { planned_ship_date: row.planned_ship_date, shipped_at: new Date().toISOString(), remarks: row.remarks },
      }),
    onSuccess: (saved) => {
      message.success(`출하 완료로 저장했습니다. 출하 ${saved.shipment_no}`)
      void client.invalidateQueries({ queryKey: ['shp'] })
    },
    onError: (error, row) => setBlocked((before) => ({ ...before, [row.id]: errorMessage(error) })),
  })
  // 아직 확인하지 않은 다발이 있으면 막지 않고 한 번 더 묻는다
  const finish = (row: Shipment) => {
    const left = row.bundle_count - row.checked_bundle_count
    if (left === 0) {
      complete.mutate(row)
      return
    }
    modal.confirm({
      title: `확인하지 않은 다발이 ${left}개 있습니다.`,
      content: `다발 ${row.bundle_count}개 가운데 ${row.checked_bundle_count}개만 확인했습니다. 줄을 펼치면 다발번호를 확인할 수 있습니다. 그래도 출하 완료로 저장할까요?`,
      okText: '출하 완료',
      cancelText: '돌아가기',
      onOk: () => complete.mutate(row),
    })
  }
  // 진행 띠에서 고른 주문에 나갈 것이 남아 있으면 그 주문만 보인다(예정일이 없거나 뒤여도).
  // 다른 주문의 "출하 완료"를 잘못 누르지 않게 한다. 띠를 닫으면 모두 보인다
  const { data: orderCase } = useCurrentCase()
  const ids = new Set(orderCase?.orders.map((order) => order.id))
  const all = planned.data?.items ?? []
  const mine = all.filter((row) => ids.has(row.production_order_id))
  const rows = (mine.length > 0 ? mine : all.filter((row) => row.planned_ship_date !== null && row.planned_ship_date <= today))
    // 오늘 예정이 먼저, 지난 것은 가까운 날부터
    .sort((a, b) => (b.planned_ship_date ?? '').localeCompare(a.planned_ship_date ?? ''))
  // 칸의 순서와 머리글은 회사 프로필이 정한다(회사가 쓰는 출하 서류의 순서와 말)
  const cells: Record<string, TableColumnType<Shipment>> = {
    to: { dataIndex: 'customer_name' },
    item: { dataIndex: 'product_name' },
    quantity: { key: 'quantity', align: 'right', render: (_, r) => r.quantity ?? '-' },
    remarks: { key: 'remarks', render: (_, r) => r.remarks ?? '-' },
    shipment_no: { dataIndex: 'shipment_no' },
    lot: { dataIndex: 'product_lot_no' },
    date: { key: 'planned', render: (_, r) => (r.planned_ship_date !== null && r.planned_ship_date < today ? <Tag color="red">{r.planned_ship_date} (지남)</Tag> : r.planned_ship_date) },
  }
  const columns: TableColumnsType<Shipment> = [
    ...shipmentColumns()
      .filter(([cell]) => cell in cells)
      .map(([cell, title]) => ({ title, ...cells[cell] })),
    {
      title: '처리',
      key: 'go',
      render: (_, r) =>
        blocked[r.id] ? (
          <Typography.Text type="danger">{blocked[r.id]}</Typography.Text>
        ) : canWrite ? (
          <Button size="small" type="primary" loading={complete.isPending && complete.variables?.id === r.id} onClick={() => finish(r)}>
            출하 완료
          </Button>
        ) : (
          '출하 전'
        ),
    },
  ]
  return (
    <Card size="small" title={mine.length > 0 ? `이 주문에서 나갈 것 ${rows.length}건` : `오늘 나갈 것 ${rows.length}건`} aria-label="오늘 나갈 것">
      {rows.length === 0 ? (
        <Typography.Text type="secondary">오늘까지 나갈 출하 예정이 없습니다.</Typography.Text>
      ) : (
        <LateSplit<Shipment>
          label="오늘 나갈 것"
          rows={rows}
          isLate={(row) => row.planned_ship_date !== null && row.planned_ship_date < today}
          table={(shown) => (
            <Table<Shipment>
              size="small"
              rowKey="id"
              columns={columns}
              dataSource={shown}
              pagination={{ pageSize: 20, hideOnSinglePage: true }}
              expandable={lineExpand()}
            />
          )}
        />
      )}
    </Card>
  )
}

export function ShipmentsPage() {
  const me = useMe()
  const canWrite = me.actions.includes('shipment.write')
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [page, setPage] = useState(1)
  // 다른 화면에서 "출하" 단추로 오면 주소의 q(수주번호 등)로 바로 찾는다
  const [keyword, setKeyword] = useState(() => new URLSearchParams(window.location.search).get('q') ?? '')
  const [state, setState] = useState<StateFilter>('all')
  // null = 닫힘, 'new' = 등록, 그 밖 = 수정할 출하
  const [editing, setEditing] = useState<Shipment | 'new' | null>(null)

  // 화면 위 요약에서 고른 조건(없으면 null). 고르면 찾는 말과 상태 고르기는 처음으로 돌아간다
  const [focus, setFocus] = useState<string | null>(null)
  // 찾는 말 칸을 화면이 바꿀 때만 새로 그린다(사람이 칠 때는 그대로 둔다)
  const [searchKey, setSearchKey] = useState(0)
  const pickFocus = (next: string | null) => {
    setFocus(next)
    setKeyword('')
    setSearchKey((n) => n + 1)
    setState('all')
    setPage(1)
  }

  const shipments = useQuery({
    queryKey: ['shp', 'shipments', page, keyword, state, focus],
    queryFn: () =>
      apiFetch<ShipmentPage>('/shp/shipments', {
        query: { page, page_size: PAGE_SIZE, state, ...(keyword ? { q: keyword } : {}), ...(focus ? { focus } : {}) },
      }),
    placeholderData: keepPreviousData,
  })
  // 목록은 서버가 50건까지만 준다. 글자를 치면 서버에서 다시 찾는다(제작 건이 많아도 찾을 수 있게).
  const [orderKeyword, setOrderKeyword] = useState('')
  const orders = useQuery({
    queryKey: ['shp', 'shippable-orders', orderKeyword],
    queryFn: () =>
      apiFetch<ShippableOrder[]>('/shp/shippable-orders', { query: orderKeyword ? { q: orderKeyword } : {} }),
    enabled: editing === 'new',
    placeholderData: keepPreviousData,
  })
  const required = shipments.data?.required_inspections ?? []

  const save = useMutation({
    mutationFn: (values: ShipmentForm) => {
      const common = {
        planned_ship_date: values.planned_ship_date ? values.planned_ship_date.format('YYYY-MM-DD') : null,
        shipped_at: values.shipped_at ? values.shipped_at.toISOString() : null,
        remarks: blankToNull(values.remarks),
      }
      return editing === 'new' || editing === null
        ? apiFetch<Shipment>('/shp/shipments', {
            method: 'POST',
            body: {
              ...common,
              production_order_id: values.production_order_id,
              product_lot_no: blankToNull(values.product_lot_no),
              // 수량은 글자 그대로 보낸다(서버가 0보다 큰 수인지 본다)
              ...(manyLots() ? { quantity: blankToNull(values.quantity) } : {}),
            },
          })
        : apiFetch<Shipment>(`/shp/shipments/${editing.id}`, { method: 'PATCH', body: common })
    },
    onSuccess: (shipment) => {
      message.success(`저장했습니다. 출하 ${shipment.shipment_no}, 제품 LOT ${shipment.product_lot_no}`)
      setEditing(null)
      void queryClient.invalidateQueries({ queryKey: ['shp'] })
    },
  })

  // 표가 화면 폭 안에 들어오게 한다: 번호·날짜 칸은 줄을 바꾸지 않고, 제품·고객사처럼 긴 글자 칸이
  // 줄을 바꾼다. 그래도 넘치는 좁은 화면에서만 가로로 민다(오른쪽 끝 칸이 가려지지 않게).
  const oneLine = { onCell: () => ({ style: { whiteSpace: 'nowrap' as const } }) }
  const columns: TableColumnsType<Shipment> = [
    { title: '출하번호', dataIndex: 'shipment_no', ...oneLine },
    { title: '제품 LOT', dataIndex: 'product_lot_no', ...oneLine },
    { title: '수주번호', dataIndex: 'order_no', onCell: () => ({ style: { wordBreak: 'break-all' as const } }) },
    // 한 건에 제품 LOT을 여러 개 내는 회사만 작업지시번호와 LOT 수량을 보인다
    ...(manyLots()
      ? [
          { title: '작업지시', render: (_: unknown, r: Shipment) => r.work_order_no ?? '없음' },
          { title: '수량', align: 'right' as const, render: (_: unknown, r: Shipment) => r.quantity ?? '-' },
        ]
      : []),
    { title: productLabel(), dataIndex: 'product_name' },
    { title: '고객사', dataIndex: 'customer_name' },
    { title: '납기', dataIndex: 'due_date', hidden: dueDatesHidden(), render: (_, r) => r.due_date ?? '없음', ...oneLine },
    { title: '출하 예정일', dataIndex: 'planned_ship_date', render: (_, r) => r.planned_ship_date ?? '-', ...oneLine },
    { title: '출하 완료 시각', render: (_, r) => dateTime(r.shipped_at), ...oneLine },
    { title: dueDatesHidden() ? '상태' : '납기 준수', render: (_, r) => <OnTimeTag shipment={r} />, ...oneLine },
    {
      title: '클레임',
      dataIndex: 'claim_count',
      ...oneLine,
      render: (_, r) => (r.claim_count > 0 ? <Tag color="red">{r.claim_count}건</Tag> : '없음'),
    },
    ...(canWrite
      ? [
          {
            title: '',
            fixed: 'right' as const,
            render: (_: unknown, r: Shipment) => (
              <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
                수정
              </Button>
            ),
          },
        ]
      : []),
  ]

  const initial: ShipmentForm =
    editing !== null && editing !== 'new'
      ? {
          planned_ship_date: editing.planned_ship_date ? dayjs(editing.planned_ship_date) : null,
          shipped_at: editing.shipped_at ? dayjs(editing.shipped_at) : null,
          remarks: editing.remarks ?? undefined,
        }
      : {}

  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <ListSummary
        screen="shipments"
        scope="shp"
        focus={focus}
        onFocus={pickFocus}
        onOpen={(row) => {
          setFocus(null)
          setState('all')
          setKeyword(row.q)
          setSearchKey((n) => n + 1)
          setPage(1)
        }}
      />
      <TodayShipments canWrite={canWrite} />
      <Flex gap={8} wrap align="center">
        <Input.Search
          key={searchKey}
          allowClear
          defaultValue={keyword}
          placeholder="출하번호·제품 LOT·수주번호·고객사"
          style={{ width: 320 }}
          onSearch={(value) => {
            setKeyword(value.trim())
            setPage(1)
          }}
        />
        <Segmented<StateFilter>
          value={state}
          options={[
            { value: 'all', label: '전체' },
            { value: 'planned', label: '출하 전' },
            { value: 'shipped', label: '출하 완료' },
          ]}
          onChange={(value) => {
            setState(value)
            setPage(1)
          }}
        />
        {canWrite && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing('new')}>
            출하 등록
          </Button>
        )}
      </Flex>
      {required.length > 0 && (
        <HelpNote>
          [가정] 출하 완료는 {required.map((r) => r.name).join(', ')}에 합격한 {word('production_order')}만 넣을 수 있습니다.
          {!dueDatesHidden() && ' 납기 준수는 출하 완료일이 납기일 이내인지로 봅니다.'}
        </HelpNote>
      )}
      {shipments.isError && <Alert type="error" showIcon title={errorMessage(shipments.error)} />}
      <Table<Shipment>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={shipments.data?.items}
        loading={shipments.isFetching}
        scroll={{ x: true }}
        expandable={lineExpand()}
        locale={{ emptyText: '출하 내역이 없습니다.' }}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: shipments.data?.total ?? 0,
          showSizeChanger: false,
          showTotal: (total) => `총 ${total}건`,
          onChange: setPage,
        }}
      />
      <Modal
        open={editing !== null}
        title={editing === 'new' ? '출하 등록' : '출하 수정'}
        footer={null}
        onCancel={() => setEditing(null)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && (
          <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />
        )}
        {orders.isError && (
          <Alert type="error" showIcon title={errorMessage(orders.error)} style={{ marginBottom: 16 }} />
        )}
        <Form<ShipmentForm> layout="vertical" initialValues={initial} onFinish={(values) => save.mutate(values)}>
          {editing === 'new' ? (
            <>
              <Form.Item
                label={`${word('production_order')}(수주번호)`}
                name="production_order_id"
                rules={[{ required: true, message: `${word('production_order')}을 고르세요.` }]}
                extra={
                  manyLots()
                    ? `${word('production_order')} 한 건에 제품 LOT을 여러 개 낼 수 있습니다. 50건까지 보여 주고, 수주번호·작업지시번호·품명·고객사의 일부를 치면 다시 찾습니다. 검사 미합격 건은 출하 예정만 등록할 수 있습니다.`
                    : `아직 출하가 없는 ${word('production_order')}을 50건까지 보여 줍니다. 수주번호·작업지시번호·품명·고객사의 일부를 치면 다시 찾습니다. 검사 미합격 건은 출하 예정만 등록할 수 있습니다.`
                }
              >
                <Select
                  showSearch
                  loading={orders.isFetching}
                  filterOption={false}
                  onSearch={(value) => setOrderKeyword(value.trim())}
                  options={(orders.data ?? []).map((o) => ({
                    value: o.id,
                    label:
                      `${o.order_no}${manyLots() && o.work_order_no ? ` / ${o.work_order_no}` : ''} ${o.customer_name} ${o.product_name}` +
                      (o.missing_inspections.length > 0 ? ` (미합격: ${o.missing_inspections.join(', ')})` : ''),
                  }))}
                  notFoundContent={`출하를 등록할 ${word('production_order')}이 없습니다.`}
                />
              </Form.Item>
              <Form.Item
                label="제품 LOT 번호"
                name="product_lot_no"
                extra="비워 두면 등록일 기준으로 자동 부여합니다."
                rules={[{ max: 50 }, { pattern: /^\S*$/, message: '공백 없이 입력하세요.' }]}
              >
                <Input autoComplete="off" placeholder="자동 부여" />
              </Form.Item>
              {manyLots() && (
                <Form.Item
                  label="수량"
                  name="quantity"
                  rules={[{ pattern: /^\d+(\.\d{1,6})?$/, message: '0보다 큰 수를 넣으세요.' }]}
                  extra="이 제품 LOT의 수량입니다. 단위는 아직 정하지 않았습니다. 비워 둘 수 있습니다."
                >
                  <Input inputMode="decimal" autoComplete="off" />
                </Form.Item>
              )}
            </>
          ) : (
            <Form.Item label="출하번호 / 제품 LOT" extra={`출하번호·제품 LOT·${word('production_order')}은 바꿀 수 없습니다(추적 키).`}>
              <Input value={`${editing?.shipment_no ?? ''} / ${editing?.product_lot_no ?? ''}`} disabled />
            </Form.Item>
          )}
          <Form.Item label="출하 예정일" name="planned_ship_date">
            <DatePicker />
          </Form.Item>
          <Form.Item
            label="출하 완료 시각"
            name="shipped_at"
            extra="비워 두면 출하 전입니다. 지금보다 뒤의 시각은 넣을 수 없습니다."
          >
            <DatePicker showTime format="YYYY-MM-DD HH:mm" />
          </Form.Item>
          <Form.Item label="비고" name="remarks" rules={[{ max: 500 }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            저장
          </Button>
        </Form>
      </Modal>
    </Flex>
  )
}
