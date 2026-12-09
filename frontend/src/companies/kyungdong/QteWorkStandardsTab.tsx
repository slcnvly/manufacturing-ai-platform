// QTE-03 견적자동산출의 "작업량 기준" 탭: 작업 종류 × 제품 종류 × 크기 구간 → 인원·일수(제안값).
// 제작비 = 작업 종류별 인원 × 일수 × 1인 1일 단가(단가 기준의 임률). 견적마다 원가 계산 탭에서 고친다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Flex, Form, Input, InputNumber, Modal, Switch, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../../api/client'
import type { QuoteWorkStandard } from '../../api/types'
import { WORK_STANDARDS_KEY, useWorkStandards } from './qteOptionPrices'

type FormValues = Omit<QuoteWorkStandard, 'id' | 'data_source' | 'updated_at'>

function sizeText(row: QuoteWorkStandard): string {
  if (row.size_min === null && row.size_max === null) return '모든 크기(용량을 모를 때 포함)'
  const from = row.size_min === null ? '' : `${Number(row.size_min).toLocaleString('ko-KR')}L 이상`
  const to = row.size_max === null ? '' : `${Number(row.size_max).toLocaleString('ko-KR')}L 미만`
  return [from, to].filter(Boolean).join(' ')
}

export function QteWorkStandardsTab({ canWrite }: { canWrite: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const list = useWorkStandards()
  const [editing, setEditing] = useState<QuoteWorkStandard | 'new' | null>(null)
  const [form] = Form.useForm<FormValues>()
  const save = useMutation({
    mutationFn: (v: FormValues) => {
      const text = (value: string | number | null | undefined) => (value === null || value === undefined || value === '' ? null : String(value))
      const payload = { ...v, product_family: v.product_family || null, size_min: text(v.size_min), size_max: text(v.size_max), persons: String(v.persons), days: String(v.days), sort_order: v.sort_order ?? 0 }
      return editing !== null && editing !== 'new'
        ? apiFetch<QuoteWorkStandard>(`/qte/work-standards/${editing.id}`, { method: 'PUT', body: payload })
        : apiFetch<QuoteWorkStandard>('/qte/work-standards', { method: 'POST', body: payload })
    },
    onSuccess: (saved) => {
      void queryClient.invalidateQueries({ queryKey: WORK_STANDARDS_KEY })
      message.success(`${saved.work_type_name} 기준을 저장했습니다.`)
      setEditing(null)
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  const open = (target: QuoteWorkStandard | 'new') => {
    setEditing(target)
    form.resetFields()
    form.setFieldsValue(target === 'new' ? { is_active: true, sort_order: 0 } : target)
  }
  const columns: TableColumnsType<QuoteWorkStandard> = [
    { title: '작업 종류', key: 'type', render: (_, r) => `${r.work_type_name} (${r.work_type_code})` },
    { title: '제품 종류', dataIndex: 'product_family', width: 130, render: (v: string | null) => v ?? '모든 제품' },
    { title: '크기 구간', key: 'size', width: 230, render: (_, r) => sizeText(r) },
    { title: '인원', dataIndex: 'persons', width: 70, align: 'right' },
    { title: '일수', dataIndex: 'days', width: 70, align: 'right' },
    { title: '1인 1일 단가의 코드', dataIndex: 'rate_code', width: 160 },
    { title: '상태', key: 'active', width: 90, render: (_, r) => (r.is_active ? <Tag color="green">사용</Tag> : <Tag>쓰지 않음</Tag>) },
    ...(canWrite
      ? [
          {
            title: '',
            key: 'edit',
            width: 70,
            render: (_: unknown, r: QuoteWorkStandard) => (
              <Button size="small" onClick={() => open(r)}>
                고치기
              </Button>
            ),
          },
        ]
      : []),
  ]
  return (
    <Flex vertical gap={12}>
      <Typography.Text type="secondary">
        제작비 = 작업 종류별 인원 × 일수 × 1인 1일 단가. 여기 값은 제안값이고, 견적마다 원가 계산 탭의 "견적별 입력"에서 고칩니다. 제품 종류와 크기 구간이 적힌 줄이 먼저 쓰입니다.
      </Typography.Text>
      {list.data?.items.some((r) => r.data_source === 'synthetic') && <Alert type="info" showIcon title="가상 데이터: 지어낸 작업량 기준입니다." />}
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      {canWrite && (
        <Button type="primary" style={{ alignSelf: 'flex-start' }} onClick={() => open('new')}>
          작업량 기준 추가
        </Button>
      )}
      <Table<QuoteWorkStandard> rowKey="id" size="small" columns={columns} dataSource={list.data?.items ?? []} loading={list.isLoading} pagination={false} scroll={{ x: 900 }} locale={{ emptyText: '등록한 작업량 기준이 없습니다.' }} />
      <Modal
        title={editing === 'new' ? '작업량 기준 추가' : '작업량 기준 고치기'}
        open={editing !== null}
        onCancel={() => setEditing(null)}
        onOk={() => form.submit()}
        okText="저장"
        cancelText="취소"
        confirmLoading={save.isPending}
        destroyOnHidden
      >
        <Form form={form} layout="vertical" onFinish={(v) => save.mutate(v)}>
          <Form.Item name="work_type_code" label="작업 종류 코드" rules={[{ required: true, max: 50, pattern: /^[A-Za-z0-9가-힣_.-]+$/, message: '글자·숫자·_ . - 만 (빈칸 없이)' }]}>
            <Input />
          </Form.Item>
          <Form.Item name="work_type_name" label="작업 종류 이름" rules={[{ required: true, whitespace: true, max: 100 }]}>
            <Input placeholder="예: 용접" />
          </Form.Item>
          <Form.Item name="product_family" label="제품 종류(비우면 모든 제품)" rules={[{ max: 50 }]}>
            <Input />
          </Form.Item>
          <Flex gap={12}>
            <Form.Item name="size_min" label="용량(L) 이상">
              <InputNumber<string> stringMode min="0" style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="size_max" label="용량(L) 미만">
              <InputNumber<string> stringMode min="0" style={{ width: 140 }} />
            </Form.Item>
          </Flex>
          <Flex gap={12}>
            <Form.Item name="persons" label="인원" rules={[{ required: true, message: '0 이상' }]}>
              <InputNumber<string> stringMode min="0" style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="days" label="일수" rules={[{ required: true, message: '0 이상' }]}>
              <InputNumber<string> stringMode min="0" style={{ width: 140 }} />
            </Form.Item>
          </Flex>
          <Form.Item name="rate_code" label="1인 1일 단가의 코드(단가 기준의 임률 대상 코드)" rules={[{ required: true, whitespace: true, max: 100 }]}>
            <Input />
          </Form.Item>
          <Flex gap={12}>
            <Form.Item name="sort_order" label="순서">
              <InputNumber min={0} max={9999} precision={0} style={{ width: 140 }} />
            </Form.Item>
            <Form.Item name="is_active" label="사용" valuePropName="checked">
              <Switch />
            </Form.Item>
          </Flex>
        </Form>
      </Modal>
    </Flex>
  )
}
