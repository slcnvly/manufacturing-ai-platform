// 한 건의 서류가 이어져 보이는 묶음 (QTE-03, PRC-01, SHP-01): 도면 → 견적 → 작업지시 → 출하.
// - 확정한 견적으로 작업지시를 만드는 단추는 작업지시를 만드는 역할에게만 보인다(검사는 서버).
// - 할 일 목록(WorkTodoCard): 확정했지만 작업지시가 없는 견적. 줄을 누르면 그 건의 서류가 옆에 열린다.
// - 금액은 보여 주지 않는다(금액을 볼 수 없는 역할도 본다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, DatePicker, Drawer, Flex, Form, Modal, Select, Steps, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useState } from 'react'
import { Link } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import { useMe } from '../auth/context'
import { CaseNext, CaseSteps } from './CaseBar'
import { useCase } from './currentCase'
import { type FirstStep, FirstStepAlert } from './FirstStepAlert'
import { useLeaveGuard } from './leaveGuard'
import { WorkOrderRevisionAlert } from './WorkOrderRevision'

interface ChainOrder {
  id: number
  order_no: string
  work_order_seq: number
  work_order_no: string | null
  product_name: string
  planned_quantity: string | null
  due_date: string | null
  planned_ship_date: string | null
  site_id: number | null
}
interface ChainShipment {
  id: number
  shipment_no: string
  product_lot_no: string
  planned_ship_date: string | null
  shipped_at: string | null
}
interface Chain {
  estimate: {
    id: number
    estimate_no: string
    revision: number
    title: string
    customer_name: string | null
    source_label: string | null
    status: 'draft' | 'confirmed'
    is_final: boolean
    confirmed_at: string | null
  }
  drawings: { file_id: number; label: string }[]
  work_orders: ChainOrder[]
  shipments: ChainShipment[]
  next_step: string
  can_make_work_orders: boolean
  made_elsewhere: boolean
  // 작업지시를 만들기 전에 먼저 끝내야 하는 일
  first_step: FirstStep | null
}
interface Todo {
  estimate_id: number
  estimate_no: string
  revision: number
  title: string
  customer_name: string | null
  source_label: string | null
  confirmed_at: string | null
  first_step: FirstStep | null
}
interface Todos {
  work_orders_to_make: Todo[]
  can_make_work_orders: boolean
}
interface WorkForm {
  order_confirmed_at: Dayjs
  due_date?: Dayjs
  planned_ship_date?: Dayjs
  sales_order_no?: string
}

const TODO_KEY = ['flow', 'todos'] as const
const chainKey = (id: number) => ['flow', 'chain', id] as const

function MakeWorkOrders({ chain }: { chain: Chain }) {
  const { message } = App.useApp()
  const client = useQueryClient()
  const [open, setOpen] = useState(false)
  const [form] = Form.useForm<WorkForm>()
  useLeaveGuard(() => open && form.isFieldsTouched())
  // 현장 단위 회사: 엑셀로 올린 수주 가운데 이 현장의 것을 미리 골라 둔다(없으면 비워도 된다)
  const orderCase = useCase({ estimate: chain.estimate.id })
  const sales = orderCase.data?.sales_orders ?? []
  const linked = sales.find((s) => s.linked)
  const dueOf = (orderNo: string | undefined) => {
    const due = sales.find((s) => s.order_no === orderNo)?.due_date
    return due ? dayjs(due) : undefined
  }
  const make = useMutation({
    mutationFn: (values: WorkForm) =>
      apiFetch<Chain>(`/flow/estimates/${chain.estimate.id}/work-orders`, {
        method: 'POST',
        body: {
          order_confirmed_at: values.order_confirmed_at.toISOString(),
          due_date: values.due_date?.format('YYYY-MM-DD') ?? null,
          planned_ship_date: values.planned_ship_date?.format('YYYY-MM-DD') ?? null,
          sales_order_no: values.sales_order_no ?? null,
        },
      }),
    onSuccess: (made) => {
      message.success(`작업지시 ${made.work_orders.length}건을 만들었습니다.`)
      setOpen(false)
      client.setQueryData(chainKey(chain.estimate.id), made)
      void client.invalidateQueries({ queryKey: TODO_KEY })
      void client.invalidateQueries({ queryKey: ['prc'] })
    },
  })
  return (
    <>
      <Button type="primary" loading={orderCase.isLoading} onClick={() => setOpen(true)}>
        작업지시 만들기
      </Button>
      <Modal
        open={open}
        title={`작업지시 만들기 — ${chain.estimate.estimate_no}`}
        okText="작업지시 만들기"
        cancelText="취소"
        confirmLoading={make.isPending}
        onCancel={() => setOpen(false)}
        okButtonProps={{ form: 'make-work-orders', htmlType: 'submit' }}
        destroyOnHidden
      >
        <Form<WorkForm>
          id="make-work-orders"
          form={form}
          layout="vertical"
          preserve={false}
          initialValues={{ order_confirmed_at: dayjs(), sales_order_no: linked?.order_no, due_date: dueOf(linked?.order_no) }}
          onFinish={(values) => make.mutate(values)}
        >
          {sales.length > 0 && (
            <Form.Item name="sales_order_no" label="수주" extra="고르면 작업지시에 이 수주번호와 도면번호가 적힙니다. 비워 두면 현장 번호가 적힙니다.">
              <Select
                allowClear
                showSearch
                optionFilterProp="label"
                placeholder="이을 수주를 고르세요(선택)"
                options={sales.map((s) => ({
                  value: s.order_no,
                  label: [s.order_no, s.remarks, `${s.lines}줄 ${Number(s.quantity).toLocaleString('ko-KR')}`, s.due_date ? `납기 ${s.due_date}` : ''].filter(Boolean).join(' · '),
                }))}
                onChange={(value: string | undefined) => form.setFieldValue('due_date', dueOf(value))}
              />
            </Form.Item>
          )}
          <Form.Item name="order_confirmed_at" label="수주 확정 시각" rules={[{ required: true, message: '수주 확정 시각을 넣어 주세요.' }]}>
            <DatePicker showTime style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="due_date" label="납기">
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          <Form.Item name="planned_ship_date" label="출하 예정일">
            <DatePicker style={{ width: '100%' }} />
          </Form.Item>
          {make.isError && <Alert type="error" showIcon title={errorMessage(make.error)} />}
        </Form>
      </Modal>
    </>
  )
}

// 한 건의 서류. compact = 좁은 칸(견적 화면의 오른쪽 칸)에 넣을 때
export function CaseChain({ estimateId, compact = false }: { estimateId: number; compact?: boolean }) {
  const me = useMe()
  // 현장 단위 회사는 여덟 단계와 "다음: ○○"을 보인다. 좁은 칸에서는 화면 위의 띠가 이미 보여 준다
  const orderCase = useCase(me.site_quotes && !compact ? { estimate: estimateId } : null)
  const chain = useQuery({ queryKey: chainKey(estimateId), queryFn: () => apiFetch<Chain>(`/flow/estimates/${estimateId}/chain`) })
  if (chain.isError) return <Alert type="error" showIcon title={errorMessage(chain.error)} />
  const c = chain.data
  if (!c) return null
  const e = c.estimate
  const shipped = c.shipments.filter((s) => s.shipped_at !== null).length
  const made = c.work_orders.length > 0 || c.made_elsewhere
  const current = e.status !== 'confirmed' ? 1 : !made ? 2 : c.shipments.length === 0 || shipped < c.shipments.length ? 3 : 4
  const siteId = me.site_quotes ? (c.work_orders.find((o) => o.site_id !== null)?.site_id ?? null) : null
  const canMake = c.can_make_work_orders && e.status === 'confirmed' && e.is_final && !made && !c.first_step
  const orderColumns: TableColumnsType<ChainOrder> = [
    // 긴 번호도 한 줄로(줄바꿈하지 않는다)
    { title: '작업지시', key: 'no', render: (_, r) => <span style={{ whiteSpace: 'nowrap' }}>{r.work_order_no ?? `${r.order_no}-${r.work_order_seq}`}</span> },
    { title: '품명', dataIndex: 'product_name' },
    { title: '수량', key: 'quantity', align: 'right', render: (_, r) => (r.planned_quantity === null ? '-' : Number(r.planned_quantity).toLocaleString('ko-KR')) },
    { title: '납기', key: 'due', render: (_, r) => r.due_date ?? '-' },
  ]
  return (
    <Flex vertical gap={8} aria-label="이어진 서류">
      {orderCase.data ? (
        <CaseSteps data={orderCase.data} />
      ) : (
        <Steps
          size="small"
          orientation={compact ? 'vertical' : 'horizontal'}
          current={current}
          items={[
            { title: '도면', content: c.drawings.length > 0 ? `${c.drawings.length}장` : (e.source_label ?? '없음') },
            { title: '견적', content: `${e.estimate_no} · 판 ${e.revision}${e.is_final ? ' · 최종' : ''}` },
            { title: '작업지시', content: c.work_orders.length > 0 ? `${c.work_orders.length}건` : c.made_elsewhere ? '다른 화면에서 만듦' : '아직 없음' },
            { title: '출하', content: c.shipments.length > 0 ? `${shipped} / ${c.shipments.length}건 나감` : '아직 없음' },
          ]}
        />
      )}
      {/* 작업지시를 만들 차례에는 만드는 단추가 곧 다음 할 일이다 */}
      {orderCase.data && !canMake ? (
        <CaseNext data={orderCase.data} />
      ) : (
        <Flex justify="space-between" align="center" wrap gap={8}>
          <Typography.Text>
            다음 할 일: <Typography.Text strong>{c.next_step}</Typography.Text>
          </Typography.Text>
          {canMake && <MakeWorkOrders chain={c} />}
        </Flex>
      )}
      {/* 작업지시를 만든 뒤 견적이 바뀐 현장이면 새 판을 만드는 단추가 나온다 */}
      {siteId !== null && <WorkOrderRevisionAlert siteId={siteId} />}
      {c.first_step && <FirstStepAlert step={c.first_step} canGo={me.permissions.QTE === 'write'} />}
      {!compact && (
        <Typography.Text type="secondary">
          {e.title}
          {e.customer_name ? ` · ${e.customer_name}` : ''}
        </Typography.Text>
      )}
      <Flex gap={8} wrap>
        <Link to={`/qte-03?estimate=${e.id}`}>견적서 보기</Link>
        {c.drawings.length > 0 && <Link to="/qte-01">도면 보기</Link>}
        {c.work_orders.length > 0 && <Link to={`/prc-01?q=${encodeURIComponent(c.work_orders[0].order_no)}`}>작업지시·공정 실적</Link>}
        {c.work_orders.length > 0 && <Link to={`/shp-01?q=${encodeURIComponent(c.work_orders[0].order_no)}`}>출하</Link>}
      </Flex>
      {c.work_orders.length > 0 && (
        <Table<ChainOrder> size="small" rowKey="id" pagination={false} columns={compact ? orderColumns.slice(0, 2) : orderColumns} dataSource={c.work_orders} />
      )}
      {c.shipments.length > 0 && (
        <Flex vertical gap={2}>
          {c.shipments.map((s) => (
            <Typography.Text key={s.id}>
              출하 {s.shipment_no} · {s.shipped_at ? <Tag color="green">나감</Tag> : <Tag>예정 {s.planned_ship_date ?? '-'}</Tag>}
            </Typography.Text>
          ))}
        </Flex>
      )}
    </Flex>
  )
}

// 할 일: 작업지시를 만들 견적(만드는 역할에게만 보인다). 없으면 아무것도 그리지 않는다.
export function WorkTodoCard() {
  // 첫 화면의 "작업지시 만들기"로 오면 주소의 todo(견적 id)로 그 건의 서류가 바로 열린다
  const [openId, setOpenId] = useState<number | null>(() => {
    const todo = Number(new URLSearchParams(window.location.search).get('todo'))
    return todo > 0 ? todo : null
  })
  const todos = useQuery({ queryKey: TODO_KEY, queryFn: () => apiFetch<Todos>('/flow/todos') })
  const items = todos.data?.work_orders_to_make ?? []
  // 마지막 건의 작업지시를 만든 직후에도 열려 있는 서류 창은 그대로 둔다
  if (!todos.data?.can_make_work_orders || (items.length === 0 && openId === null)) return null
  const columns: TableColumnsType<Todo> = [
    { title: '견적번호', key: 'no', render: (_, r) => `${r.estimate_no} (판 ${r.revision})` },
    { title: '건명', dataIndex: 'title' },
    { title: '받는 곳', key: 'customer', render: (_, r) => r.customer_name ?? '-' },
    { title: '확정', key: 'at', render: (_, r) => (r.confirmed_at ? dayjs(r.confirmed_at).format('MM-DD HH:mm') : '-') },
    {
      title: '',
      key: 'go',
      width: 190,
      // 먼저 끝낼 일이 있으면 막힐 단추 대신 그 일을 보여 준다(누르면 안내와 가는 단추가 열린다)
      render: (_, r) => (
        <Button size="small" type={r.first_step ? 'default' : 'primary'} ghost={!r.first_step} onClick={() => setOpenId(r.estimate_id)}>
          {r.first_step ? `먼저: ${r.first_step.action}` : '작업지시 만들기'}
        </Button>
      ),
    },
  ]
  return (
    <Card size="small" title={`할 일: 작업지시 만들기 ${items.length}건`} aria-label="할 일: 작업지시 만들기">
      <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
        견적 담당이 확정한 견적입니다. 줄을 누르면 그 건의 도면·견적·작업지시·출하가 옆에 열립니다.
      </Typography.Paragraph>
      <Table<Todo>
        size="small"
        rowKey="estimate_id"
        columns={columns}
        dataSource={items}
        pagination={{ pageSize: 5, hideOnSinglePage: true }}
        onRow={(row) => ({ onClick: () => setOpenId(row.estimate_id), style: { cursor: 'pointer' } })}
      />
      <Drawer open={openId !== null} onClose={() => setOpenId(null)} title="이 건의 서류" size="large" destroyOnHidden>
        {openId !== null && <CaseChain estimateId={openId} />}
      </Drawer>
    </Card>
  )
}
