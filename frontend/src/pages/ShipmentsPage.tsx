// SHP-01 출하관리: 출하 등록·수정·조회. 출하 1건 = 제품 LOT 1개 = 제작 건 1건.
// 출하번호·제품 LOT은 서버가 부여한다. 필수 검사에 합격한 제작 건만 출하 완료를 넣을 수 있다(서버가 판단).
import { EditOutlined, PlusOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, DatePicker, Flex, Form, Input, Modal, Segmented, Select, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { Shipment, ShipmentPage, ShippableOrder } from '../api/types'
import { useMe } from '../auth/context'
import { word } from '../auth/companyWords'
import { DataSourceTag } from '../components/DataSourceTag'

const PAGE_SIZE = 20
type StateFilter = 'all' | 'planned' | 'shipped'

interface ShipmentForm {
  production_order_id?: number
  product_lot_no?: string
  planned_ship_date?: Dayjs | null
  shipped_at?: Dayjs | null
  remarks?: string
}

function blankToNull(value: string | undefined): string | null {
  const trimmed = value?.trim() ?? ''
  return trimmed === '' ? null : trimmed
}

function dateTime(value: string | null): string {
  return value === null ? '-' : new Date(value).toLocaleString('ko-KR', { hour12: false })
}

function OnTimeTag({ shipment }: { shipment: Shipment }) {
  if (shipment.shipped_at === null) return <Tag color="blue">출하 전</Tag>
  if (shipment.on_time === null) return <Tag>납기일 없음</Tag>
  return shipment.on_time ? <Tag color="green">납기 안</Tag> : <Tag color="red">납기 넘김</Tag>
}

export function ShipmentsPage() {
  const me = useMe()
  const canWrite = me.actions.includes('shipment.write')
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState('')
  const [state, setState] = useState<StateFilter>('all')
  // null = 닫힘, 'new' = 등록, 그 밖 = 수정할 출하
  const [editing, setEditing] = useState<Shipment | 'new' | null>(null)

  const shipments = useQuery({
    queryKey: ['shp', 'shipments', page, keyword, state],
    queryFn: () =>
      apiFetch<ShipmentPage>('/shp/shipments', {
        query: { page, page_size: PAGE_SIZE, state, ...(keyword ? { q: keyword } : {}) },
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

  const columns: TableColumnsType<Shipment> = [
    { title: '출하번호', dataIndex: 'shipment_no' },
    { title: '제품 LOT', dataIndex: 'product_lot_no' },
    { title: '수주번호', dataIndex: 'order_no' },
    { title: '제품', dataIndex: 'product_name' },
    { title: '고객사', dataIndex: 'customer_name' },
    { title: '납기', dataIndex: 'due_date', render: (_, r) => r.due_date ?? '없음' },
    { title: '출하 예정일', dataIndex: 'planned_ship_date', render: (_, r) => r.planned_ship_date ?? '-' },
    { title: '출하 완료 시각', render: (_, r) => dateTime(r.shipped_at) },
    { title: '납기 준수', render: (_, r) => <OnTimeTag shipment={r} /> },
    {
      title: '클레임',
      dataIndex: 'claim_count',
      render: (_, r) => (r.claim_count > 0 ? <Tag color="red">{r.claim_count}건</Tag> : '없음'),
    },
    { title: '출처', render: (_, r) => <DataSourceTag source={r.data_source} /> },
    ...(canWrite
      ? [
          {
            title: '',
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
      <Typography.Title level={4} style={{ margin: 0 }}>
        출하관리
      </Typography.Title>
      {shipments.data?.data_kind === 'synthetic' && (
        <Alert
          type="warning"
          showIcon
          title="가상 데이터"
          description="이 화면의 출하 내역은 가상 데이터이며 실제 출하 실적이 아닙니다."
        />
      )}
      <Flex gap={8} wrap align="center">
        <Input.Search
          allowClear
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
        <Typography.Text type="secondary">
          [가정] 출하 완료는 {required.map((r) => r.name).join(', ')}에 합격한 {word('production_order')}만 넣을 수 있습니다. 납기 준수는
          출하 완료일이 납기일 이내인지로 봅니다.
        </Typography.Text>
      )}
      {shipments.isError && <Alert type="error" showIcon title={errorMessage(shipments.error)} />}
      <Table<Shipment>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={shipments.data?.items}
        loading={shipments.isFetching}
        scroll={{ x: 'max-content' }}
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
                extra={`아직 출하가 없는 ${word('production_order')}을 50건까지 보여 줍니다. 수주번호나 고객사를 치면 다시 찾습니다. 검사 미합격 건은 출하 예정만 등록할 수 있습니다.`}
              >
                <Select
                  showSearch
                  loading={orders.isFetching}
                  filterOption={false}
                  onSearch={(value) => setOrderKeyword(value.trim())}
                  options={(orders.data ?? []).map((o) => ({
                    value: o.id,
                    label:
                      `${o.order_no} ${o.customer_name} ${o.product_name}` +
                      (o.missing_inspections.length > 0 ? ` (미합격: ${o.missing_inspections.join(', ')})` : ''),
                  }))}
                  notFoundContent={`출하를 등록할 ${word('production_order')}이 없습니다.`}
                />
              </Form.Item>
              <Form.Item
                label="제품 LOT 번호"
                name="product_lot_no"
                extra="비워 두면 등록일 기준으로 자동 부여합니다. [가정] 번호 체계 미확정"
                rules={[{ max: 50 }, { pattern: /^\S*$/, message: '공백 없이 입력하세요.' }]}
              >
                <Input autoComplete="off" placeholder="자동 부여" />
              </Form.Item>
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
