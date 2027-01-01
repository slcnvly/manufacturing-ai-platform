// PRC-01 공정실적관리: 제작 건별 공정 진행을 보고, 공정마다 시작·종료 시각을 손으로 등록한다.
// 공정 목록·이름은 서버가 회사 설정에서 보낸다. 소요 시간은 시작·종료가 모두 있을 때만 보인다.
import { EditOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, DatePicker, Drawer, Flex, Form, Input, Modal, Segmented, Select, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { OrderProcesses, OrderProgress, OrderProgressPage, ProcessResultRow, ProductionState, SupplierOption } from '../api/types'
import { useMe } from '../auth/context'
import { WorkTodoCard } from '../components/CaseChain'
import { DataSourceTag } from '../components/DataSourceTag'
import { dueDatesHidden, manyWorkOrders, productLabel, word } from '../auth/companyWords'
import { HelpNote } from '../components/HelpNote'
import { useLeaveGuard } from '../components/leaveGuard'
import { ListSummary } from '../components/ListSummary'
import { RegisterOrderButton, WorkOrderButton } from '../components/ProductionOrderActions'
import { PageTitle } from '../components/PageTitle'

const PAGE_SIZE = 20
type StateFilter = 'all' | ProductionState

const STATE_LABEL: Record<ProductionState, { text: string; color: string }> = {
  not_started: { text: '시작 전', color: 'default' },
  in_progress: { text: '진행 중', color: 'blue' },
  completed: { text: '완료', color: 'green' },
}

interface ProcessForm {
  started_at?: Dayjs | null
  ended_at?: Dayjs | null
  vendor_id?: number | null
  remarks?: string
}

function dateTime(value: string | null): string {
  return value === null ? '-' : new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
}

// 초 → "N일 N시간". 값이 없으면 계산하지 않고 "없음"을 보인다.
function duration(seconds: number | null): string {
  if (seconds === null) return '없음'
  const hours = Math.floor(seconds / 3600)
  const days = Math.floor(hours / 24)
  return days > 0 ? `${days}일 ${hours % 24}시간` : `${hours}시간 ${Math.floor((seconds % 3600) / 60)}분`
}

function StateTag({ state }: { state: ProductionState }) {
  return <Tag color={STATE_LABEL[state].color}>{STATE_LABEL[state].text}</Tag>
}

export function ProcessResultsPage() {
  const me = useMe()
  const canWrite = me.permissions.PRC === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [page, setPage] = useState(1)
  // 다른 화면에서 "작업지시·공정 실적" 단추로 오면 주소의 q(수주번호 등)로 바로 찾는다
  const [keyword, setKeyword] = useState(() => new URLSearchParams(window.location.search).get('q') ?? '')
  const [state, setState] = useState<StateFilter>('all')
  const [openId, setOpenId] = useState<number | null>(null)
  const [editing, setEditing] = useState<ProcessResultRow | null>(null)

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

  const orders = useQuery({
    queryKey: ['prc', 'orders', page, keyword, state, focus],
    queryFn: () =>
      apiFetch<OrderProgressPage>('/prc/orders', {
        query: { page, page_size: PAGE_SIZE, state, ...(keyword ? { q: keyword } : {}), ...(focus ? { focus } : {}) },
      }),
    placeholderData: keepPreviousData,
  })
  const detail = useQuery({
    queryKey: ['prc', 'order', openId],
    queryFn: () => apiFetch<OrderProcesses>(`/prc/orders/${openId}`),
    enabled: openId !== null,
  })
  const vendors = useQuery({
    queryKey: ['prc', 'vendors'],
    queryFn: () => apiFetch<SupplierOption[]>('/prc/vendors'),
    enabled: editing !== null,
  })

  const [form] = Form.useForm<ProcessForm>()
  useLeaveGuard(() => editing !== null && form.isFieldsTouched())
  const save = useMutation({
    mutationFn: (values: ProcessForm) =>
      apiFetch<OrderProcesses>(`/prc/orders/${openId}/processes/${encodeURIComponent(editing?.process_code ?? '')}`, {
        method: 'PUT',
        body: {
          started_at: values.started_at ? values.started_at.toISOString() : null,
          ended_at: values.ended_at ? values.ended_at.toISOString() : null,
          vendor_id: values.vendor_id ?? null,
          remarks: values.remarks?.trim() ? values.remarks.trim() : null,
        },
      }),
    onSuccess: () => {
      message.success('공정 실적을 저장했습니다.')
      setEditing(null)
      void queryClient.invalidateQueries({ queryKey: ['prc'] })
    },
  })

  const orderColumns: TableColumnsType<OrderProgress> = [
    // 긴 번호도 한 줄로(줄바꿈하지 않는다)
    { title: '수주번호', dataIndex: 'order_no', render: (value: string) => <span style={{ whiteSpace: 'nowrap' }}>{value}</span> },
    { title: '작업지시', dataIndex: 'work_order_no', render: (_, r) => r.work_order_no ?? '없음' },
    // 수주 1건에 여러 건을 만드는 회사만 계획 수량을 보인다
    ...(manyWorkOrders()
      ? [{ title: '계획 수량', align: 'right' as const, render: (_: unknown, r: OrderProgress) => r.planned_quantity ?? '-' }]
      : []),
    { title: productLabel(), dataIndex: 'product_name' },
    { title: '고객사', dataIndex: 'customer_name' },
    { title: '작업지시 확정', render: (_, r) => dateTime(r.work_order_confirmed_at) },
    { title: '납기', dataIndex: 'due_date', hidden: dueDatesHidden(), render: (_, r) => r.due_date ?? '없음' },
    { title: '상태', render: (_, r) => <StateTag state={r.state} /> },
    { title: '끝난 공정', align: 'right', render: (_, r) => `${r.done_count} / ${r.process_count}` },
    { title: '진행 중인 공정', render: (_, r) => r.current_process_name ?? '-' },
  ]

  const processColumns: TableColumnsType<ProcessResultRow> = [
    { title: '공정', fixed: 'left', render: (_, r) => `${r.process_code} ${r.process_name}` },
    { title: '구분', render: (_, r) => (r.is_outsourced ? <Tag color="purple">외주</Tag> : '사내') },
    { title: '시작', render: (_, r) => dateTime(r.started_at) },
    { title: '종료', render: (_, r) => dateTime(r.ended_at) },
    { title: '소요', align: 'right', render: (_, r) => duration(r.duration_seconds) },
    { title: '외주처', render: (_, r) => r.vendor_name ?? '-' },
    { title: '비고', render: (_, r) => r.remarks ?? '-' },
    ...(canWrite
      ? [
          {
            title: '',
            fixed: 'right' as const,
            render: (_: unknown, r: ProcessResultRow) => (
              <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
                {r.recorded ? '수정' : '등록'}
              </Button>
            ),
          },
        ]
      : []),
  ]

  const initial: ProcessForm = editing
    ? {
        started_at: editing.started_at ? dayjs(editing.started_at) : null,
        ended_at: editing.ended_at ? dayjs(editing.ended_at) : null,
        vendor_id: editing.vendor_id,
        remarks: editing.remarks ?? undefined,
      }
    : {}

  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <ListSummary screen="orders" scope="prc" focus={focus} onFocus={pickFocus} onOpen={(row) => setOpenId(row.id)} />
      <WorkTodoCard />
      <Flex gap={8} wrap align="center">
        <Input.Search
          key={searchKey}
          allowClear
          defaultValue={keyword}
          placeholder="수주번호·작업지시번호·제품·고객사"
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
            { value: 'not_started', label: '시작 전' },
            { value: 'in_progress', label: '진행 중' },
            { value: 'completed', label: '완료' },
          ]}
          onChange={(value) => {
            setState(value)
            setPage(1)
          }}
        />
        {canWrite && <RegisterOrderButton />}
      </Flex>
      <Flex gap={8} align="center" wrap>
        <Typography.Text type="secondary">행을 누르면 공정별 실적이 열립니다.</Typography.Text>
        <HelpNote>[가정] 마지막 공정의 종료 시각이 있으면 "완료"로 봅니다.</HelpNote>
      </Flex>
      {orders.isError && <Alert type="error" showIcon title={errorMessage(orders.error)} />}
      <Table<OrderProgress>
        rowKey="id"
        size="small"
        columns={orderColumns}
        dataSource={orders.data?.items}
        loading={orders.isFetching}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: `${word('production_order')}이 없습니다.` }}
        onRow={(record) => ({ onClick: () => setOpenId(record.id), style: { cursor: 'pointer' } })}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: orders.data?.total ?? 0,
          showSizeChanger: false,
          showTotal: (total) => `총 ${total}건`,
          onChange: setPage,
        }}
      />
      <Drawer
        open={openId !== null}
        size={960}
        title={detail.data ? `공정 실적 — ${detail.data.order.order_no} ${detail.data.order.product_name}` : '공정 실적'}
        onClose={() => setOpenId(null)}
      >
        {detail.isError && <Alert type="error" showIcon title={errorMessage(detail.error)} />}
        {detail.data && (
          <Flex vertical gap={12}>
            <Flex gap={8} align="center" wrap>
              <StateTag state={detail.data.order.state} />
              <DataSourceTag source={detail.data.order.data_source} />
              <Typography.Text>
                {detail.data.order.customer_name} · 작업지시 {detail.data.order.work_order_no ?? '없음'} (확정{' '}
                {dateTime(detail.data.order.work_order_confirmed_at)}) · 납기 {detail.data.order.due_date ?? '없음'}
              </Typography.Text>
              {canWrite && <WorkOrderButton order={detail.data.order} />}
            </Flex>
            <Table<ProcessResultRow>
              rowKey="process_code"
              size="small"
              columns={processColumns}
              dataSource={detail.data.processes}
              loading={detail.isFetching}
              pagination={false}
              scroll={{ x: 'max-content' }}
              locale={{ emptyText: '이 회사의 공정 목록이 비어 있습니다.' }}
            />
            <Typography.Text type="secondary">
              소요는 시작·종료 시각이 모두 있을 때만 나옵니다(없는 값을 0으로 계산하지 않습니다).
            </Typography.Text>
          </Flex>
        )}
      </Drawer>
      <Modal
        open={editing !== null}
        title={editing ? `${editing.process_code} ${editing.process_name} 실적` : ''}
        footer={null}
        onCancel={() => setEditing(null)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && (
          <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />
        )}
        {vendors.isError && (
          <Alert type="error" showIcon title={errorMessage(vendors.error)} style={{ marginBottom: 16 }} />
        )}
        <Form<ProcessForm> form={form} preserve={false} layout="vertical" initialValues={initial} onFinish={(values) => save.mutate(values)}>
          <Form.Item label="시작 시각" name="started_at" rules={[{ required: !editing?.recorded, message: '시작 시각을 넣으세요.' }]}>
            <DatePicker showTime format="YYYY-MM-DD HH:mm" />
          </Form.Item>
          <Form.Item label="종료 시각" name="ended_at" extra="비워 두면 진행 중입니다.">
            <DatePicker showTime format="YYYY-MM-DD HH:mm" />
          </Form.Item>
          <Form.Item label="외주처" name="vendor_id" extra={editing?.is_outsourced ? '외주 공정입니다.' : undefined}>
            <Select
              allowClear
              showSearch
              loading={vendors.isLoading}
              optionFilterProp="label"
              options={(vendors.data ?? []).map((v) => ({ value: v.id, label: `${v.code} ${v.name}` }))}
            />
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
