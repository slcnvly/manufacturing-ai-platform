// PRC-01: 확정 수주에서 제작 건 등록, 작업지시 확정(시각 기록). 생산·품질과 관리자만 버튼이 보인다(검사는 서버).
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, DatePicker, Form, Input, Modal, Select } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useRef, useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { OrderCandidate, OrderProgress, ProductionOrderOut } from '../api/types'
import { manyWorkOrders, word } from '../auth/companyWords'
import { AlreadyExistsModal, alreadyExists } from './AlreadyExists'
import { useGo } from './currentCase'
import { useLeaveGuard } from './leaveGuard'

interface RegisterForm {
  order_no: string
  order_confirmed_at: Dayjs
  product_name?: string
  remarks?: string
  planned_quantity?: string
}

function blankToNull(value: string | undefined): string | null {
  const trimmed = value?.trim() ?? ''
  return trimmed === '' ? null : trimmed
}

export function RegisterOrderButton() {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const go = useGo()
  const trigger = useRef<HTMLButtonElement>(null)
  const [open, setOpen] = useState(false)
  // 목록은 서버가 50건까지만 준다. 글자를 치면 서버에서 다시 찾는다(수주가 많아도 찾을 수 있게).
  const [keyword, setKeyword] = useState('')
  const candidates = useQuery({
    queryKey: ['prc', 'order-candidates', keyword],
    queryFn: () => apiFetch<OrderCandidate[]>('/prc/order-candidates', { query: keyword ? { q: keyword } : {} }),
    enabled: open,
    placeholderData: keepPreviousData,
  })
  const [form] = Form.useForm<RegisterForm>()
  useLeaveGuard(() => open && form.isFieldsTouched())
  const save = useMutation({
    mutationFn: ({ values, again }: { values: RegisterForm; again: boolean }) =>
      apiFetch<ProductionOrderOut>('/prc/orders', {
        method: 'POST',
        body: {
          order_no: values.order_no,
          order_confirmed_at: values.order_confirmed_at.toISOString(),
          product_name: blankToNull(values.product_name),
          remarks: blankToNull(values.remarks),
          // 수량은 글자 그대로 보낸다(서버가 0보다 큰 수인지 본다)
          ...(manyWorkOrders() ? { planned_quantity: blankToNull(values.planned_quantity) } : {}),
          again,
        },
      }),
    onSuccess: (order) => {
      message.success(`${word('production_order')}을 등록했습니다. 수주번호 ${order.order_no}`)
      setOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['prc'] })
    },
  })
  // 여러 건을 만드는 회사에서 이 수주에 만든 건이 이미 있으면 서버가 만들지 않고 알린다
  const made = alreadyExists(save.error)
  return (
    <>
      <Button ref={trigger} type="primary" onClick={() => setOpen(true)}>
        {word('production_order')} 등록
      </Button>
      <AlreadyExistsModal
        error={made}
        openLabel={`있는 ${word('production_order')} 보기`}
        makeLabel="하나 더 만들기"
        making={save.isPending}
        onOpen={() => {
          const orderNo: string = form.getFieldValue('order_no')
          setOpen(false)
          save.reset()
          go(`/prc-01?q=${encodeURIComponent(orderNo)}`)
        }}
        onMake={() => save.mutate({ values: form.getFieldsValue(), again: true })}
        onClose={() => save.reset()}
      />
      <Modal
        open={open}
        title={`${word('production_order')} 등록 (확정 수주에서)`}
        footer={null}
        onCancel={() => setOpen(false)}
        destroyOnHidden
        // 창은 닫히는 움직임이 끝난 뒤에 초점을 이 단추로 돌린다. 저장하자마자 찾기 칸에서 Enter를 누르면
        // 그 Enter를 단추가 받아 창이 다시 열렸다. 사람이 이미 다른 칸으로 갔으면 초점을 뺏지 않는다
        focusable={{ focusTriggerAfterClose: false }}
        afterClose={() => {
          save.reset()
          if (document.activeElement === document.body) trigger.current?.focus()
        }}
      >
        {save.isError && !made && <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
        {candidates.isError && (
          <Alert type="error" showIcon title={errorMessage(candidates.error)} style={{ marginBottom: 16 }} />
        )}
        <Form<RegisterForm> form={form} preserve={false} layout="vertical" onFinish={(values) => save.mutate({ values, again: false })}>
          <Form.Item
            label="수주번호"
            name="order_no"
            rules={[{ required: true, message: '수주를 고르세요.' }]}
            extra={
              manyWorkOrders()
                ? `수주 1건에 ${word('production_order')}을 여러 건 만들 수 있습니다. 확정 수주를 50건까지 보여 줍니다. 수주번호나 고객사를 치면 다시 찾습니다. 수주는 데이터허브관리에서 엑셀로 올립니다.`
                : `수주 1건에 제작 1건. 아직 ${word('production_order')}이 없는 확정 수주를 50건까지 보여 줍니다. 수주번호나 고객사를 치면 다시 찾습니다. 수주는 데이터허브관리에서 엑셀로 올립니다.`
            }
          >
            <Select
              showSearch
              loading={candidates.isFetching}
              filterOption={false}
              onSearch={(value) => setKeyword(value.trim())}
              options={(candidates.data ?? []).map((c) => ({
                value: c.order_no,
                label: `${c.order_no} ${c.customer_name} ${c.first_item_name}${c.line_count > 1 ? ` 외 ${c.line_count - 1}건` : ''} (수주일 ${c.order_date}, 납기 ${c.due_date ?? '없음'})`,
              }))}
              notFoundContent={`${word('production_order')}을 만들 확정 수주가 없습니다.`}
            />
          </Form.Item>
          <Form.Item
            label="수주 확정 시각"
            name="order_confirmed_at"
            rules={[{ required: true, message: '수주 확정 시각을 넣으세요.' }]}
            extra="수주출하 리드타임의 시작 시각입니다. 수주 자료에는 시각이 없어 직접 넣습니다."
          >
            <DatePicker showTime format="YYYY-MM-DD HH:mm" />
          </Form.Item>
          <Form.Item label="제품 이름" name="product_name" rules={[{ max: 200 }]} extra="비우면 수주 첫 라인의 품목 이름입니다.">
            <Input />
          </Form.Item>
          {manyWorkOrders() && (
            <Form.Item
              label="계획 수량"
              name="planned_quantity"
              rules={[{ pattern: /^\d+(\.\d{1,6})?$/, message: '0보다 큰 수를 넣으세요.' }]}
              extra="이 건으로 만들 수량입니다. 단위는 아직 정하지 않았습니다. 비워 둘 수 있습니다."
            >
              <Input inputMode="decimal" autoComplete="off" />
            </Form.Item>
          )}
          <Form.Item label="비고" name="remarks" rules={[{ max: 500 }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            등록
          </Button>
        </Form>
      </Modal>
    </>
  )
}

interface WorkOrderForm {
  confirmed_at: Dayjs
  work_order_no?: string
}

export function WorkOrderButton({ order }: { order: OrderProgress }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [open, setOpen] = useState(false)
  const confirmed = order.work_order_confirmed_at !== null
  const [form] = Form.useForm<WorkOrderForm>()
  useLeaveGuard(() => open && form.isFieldsTouched())
  const save = useMutation({
    mutationFn: (values: WorkOrderForm) =>
      apiFetch<ProductionOrderOut>(`/prc/orders/${order.id}/work-order`, {
        method: 'POST',
        body: {
          confirmed_at: values.confirmed_at.toISOString(),
          work_order_no: blankToNull(values.work_order_no),
        },
      }),
    onSuccess: (saved) => {
      message.success(`작업지시를 확정했습니다. ${saved.work_order_no ?? ''}`)
      setOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['prc'] })
    },
  })
  return (
    <>
      <Button size="small" onClick={() => setOpen(true)}>
        {confirmed ? '작업지시 확정 시각 고치기' : '작업지시 확정'}
      </Button>
      <Modal
        open={open}
        title={`작업지시 확정 — ${order.order_no}`}
        footer={null}
        onCancel={() => setOpen(false)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
        <Form<WorkOrderForm>
          form={form}
          preserve={false}
          layout="vertical"
          initialValues={{
            confirmed_at: order.work_order_confirmed_at ? dayjs(order.work_order_confirmed_at) : dayjs(),
          }}
          onFinish={(values) => save.mutate(values)}
        >
          <Form.Item
            label="작업지시 확정 시각"
            name="confirmed_at"
            rules={[{ required: true }]}
            extra="제조 리드타임의 시작 시각입니다. 수주 확정 시각보다 앞설 수 없습니다."
          >
            <DatePicker showTime format="YYYY-MM-DD HH:mm" />
          </Form.Item>
          {order.work_order_no === null ? (
            <Form.Item
              label="작업지시번호"
              name="work_order_no"
              extra="비워 두면 확정일 기준으로 자동 부여합니다."
              rules={[{ max: 50 }, { pattern: /^\S*$/, message: '공백 없이 입력하세요.' }]}
            >
              <Input autoComplete="off" placeholder="자동 부여" />
            </Form.Item>
          ) : (
            <Form.Item label="작업지시번호" extra="번호는 바꿀 수 없습니다.">
              <Input value={order.work_order_no} disabled />
            </Form.Item>
          )}
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            저장
          </Button>
        </Form>
      </Modal>
    </>
  )
}
