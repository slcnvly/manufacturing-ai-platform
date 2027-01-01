// PRC-01 작업지시서 새 판: 견적이 바뀐 현장에서만 나온다. 작업지시마다 어떻게 되는지 먼저 보고 바꾼다.
// 이미 만들기 시작한 작업지시는 바꾸지 않는다(서버가 판단). 앞 판은 기록으로 남는다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Flex, Modal, Table, Tag } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { RevisionPlan, RevisionStep, SiteWorkOrders, WorkOrderHistory } from '../api/types'
import { useMe } from '../auth/context'

const KINDS: Record<RevisionStep['kind'], { label: string; color?: string }> = {
  changed: { label: '새 판으로 바꿈', color: 'blue' },
  new: { label: '새로 만듦', color: 'green' },
  extra: { label: '늘어난 만큼 새로 만듦', color: 'green' },
  dropped: { label: '작업지시에서 뺌', color: 'orange' },
  same: { label: '그대로' },
  started: { label: '이미 시작함, 그대로' },
  short: { label: '이미 시작함, 새 견적보다 많음', color: 'red' },
}
const quantity = (value: string | null) => (value === null ? '-' : Number(value).toLocaleString('ko-KR'))

export function WorkOrderRevisionAlert({ siteId }: { siteId: number }) {
  const me = useMe()
  const { message } = App.useApp()
  const client = useQueryClient()
  const [open, setOpen] = useState(false)
  const key = ['work-order-revision', siteId]
  const plan = useQuery({
    queryKey: key,
    queryFn: () => apiFetch<RevisionPlan>(`/prc/sites/${siteId}/work-orders/revision`),
    enabled: me.permissions.PRC !== undefined,
  })
  const apply = useMutation({
    mutationFn: (final: string) =>
      apiFetch<SiteWorkOrders>(`/prc/sites/${siteId}/work-orders/revision`, { method: 'POST', body: { final } }),
    onSuccess: () => {
      message.success('작업지시를 마지막 견적에 맞췄습니다.')
      setOpen(false)
      // 작업지시는 견적·진행 띠·공정 실적 여러 화면에 나온다
      void client.invalidateQueries()
    },
    // 그 사이에 바뀌었으면 새로 셈한 것을 보여 준다
    onError: () => void client.invalidateQueries({ queryKey: key }),
  })
  const data = plan.data
  if (!data?.needed) return null
  const canMake = me.permissions.PRC === 'write'
  const columns: TableColumnsType<RevisionStep> = [
    { title: '작업지시', key: 'no', render: (_, r) => (r.work_order_no ? `${r.work_order_no} (${r.revision}판)` : '새 번호') },
    { title: '구역 · 규격', key: 'what', render: (_, r) => `${r.zone ?? '구역 없음'} · ${r.spec_code ?? '-'}` },
    { title: '지금 수량', key: 'before', align: 'right', render: (_, r) => quantity(r.before_quantity) },
    { title: '새 견적 수량', key: 'after', align: 'right', render: (_, r) => quantity(r.after_quantity) },
    { title: '처리', key: 'kind', render: (_, r) => <Tag color={KINDS[r.kind].color}>{KINDS[r.kind].label}</Tag> },
  ]
  return (
    <>
      <Alert
        type="warning"
        showIcon
        title="견적이 바뀌었습니다. 작업지시는 아직 앞 견적의 것입니다."
        description={data.blocked ?? `지금 작업지시: 견적 ${data.made_from ?? '-'} → 마지막 견적: ${data.final}`}
        action={
          canMake &&
          !data.blocked && (
            <Button type="primary" onClick={() => setOpen(true)}>
              작업지시 새 판 만들기
            </Button>
          )
        }
      />
      <Modal
        open={open}
        width={860}
        title="작업지시 새 판 — 이렇게 바뀝니다"
        okText="이대로 바꾸기"
        cancelText="취소"
        confirmLoading={apply.isPending}
        onOk={() => data.final && apply.mutate(data.final)}
        onCancel={() => setOpen(false)}
        afterClose={() => apply.reset()}
        destroyOnHidden
      >
        <Flex vertical gap={8}>
          {data.warnings.map((text) => (
            <Alert key={text} type="warning" showIcon title={text} />
          ))}
          {data.steps.some((step) => step.kind === 'short') && (
            <Alert type="warning" showIcon title="이미 만들기 시작한 작업지시가 새 견적보다 많습니다. 현장에 줄일 수량을 직접 알려 주세요." />
          )}
          {apply.isError && <Alert type="error" showIcon title={errorMessage(apply.error)} />}
          <Table<RevisionStep>
            size="small"
            rowKey={(r) => `${r.work_order_no ?? '새'}-${r.zone ?? ''}-${r.spec_code ?? ''}-${r.kind}`}
            columns={columns}
            dataSource={data.steps}
            pagination={false}
          />
        </Flex>
      </Modal>
    </>
  )
}

// 바뀌기 전의 작업지시서. 한 번도 바뀌지 않았으면 아무것도 그리지 않는다
export function WorkOrderHistoryList({ siteId }: { siteId: number }) {
  const history = useQuery({
    queryKey: ['work-order-revision', siteId, 'history'],
    queryFn: () => apiFetch<{ items: WorkOrderHistory[] }>(`/prc/sites/${siteId}/work-orders/history`),
  })
  const items = history.data?.items ?? []
  if (items.length === 0) return null
  const columns: TableColumnsType<WorkOrderHistory> = [
    { title: '작업지시', key: 'no', render: (_, r) => `${r.work_order_no ?? '-'} (${r.revision}판)` },
    { title: '내용', dataIndex: 'product_name' },
    { title: '줄', key: 'lines', render: (_, r) => `${r.line_count}줄` },
    { title: '수량', key: 'quantity', align: 'right', render: (_, r) => quantity(r.planned_quantity) },
    { title: '견적', key: 'quote', render: (_, r) => r.quote_no ?? '-' },
    { title: '어떻게', key: 'status', render: (_, r) => (r.status === 'dropped' ? <Tag color="orange">새 판에서 빠짐</Tag> : <Tag>다음 판으로 바뀜</Tag>) },
    { title: '바뀐 때', key: 'at', render: (_, r) => dayjs(r.replaced_at).format('YYYY-MM-DD HH:mm') },
  ]
  return (
    <Table<WorkOrderHistory>
      size="small"
      title={() => '바뀌기 전의 작업지시서'}
      rowKey={(r) => `${r.work_order_no}-${r.revision}`}
      columns={columns}
      dataSource={items}
      pagination={{ pageSize: 10, hideOnSinglePage: true }}
    />
  )
}
