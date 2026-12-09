// QTE-03 견적자동산출의 "옵션·제어반 가격" 탭: 제어반, 교반기·부속, 추가 옵션의 가격 기준.
// 금액을 다루므로 서버가 관리자·생산·견적 역할에만 보여 준다. 지우지 않고 "쓰지 않음"으로 둔다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Flex, Form, Input, InputNumber, Modal, Select, Switch, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../../api/client'
import type { QuoteOptionPrice } from '../../api/types'
import { OPTION_PRICES_KEY, useOptionPrices } from './qteOptionPrices'

type FormValues = Omit<QuoteOptionPrice, 'id' | 'data_source' | 'updated_at'>

function amountText(option: QuoteOptionPrice): string {
  const number = Number(option.amount).toLocaleString('ko-KR')
  if (option.pricing === 'percent_of_body') return `본체의 ${number}%`
  if (option.pricing === 'per_unit') return `${number}원/${option.unit ?? '개'}`
  return `${number}원`
}

export function QteOptionPricesTab({ canWrite }: { canWrite: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const list = useOptionPrices()
  const [editing, setEditing] = useState<QuoteOptionPrice | 'new' | null>(null)
  const [form] = Form.useForm<FormValues>()
  const pricing = Form.useWatch('pricing', form)
  const save = useMutation({
    mutationFn: (body: FormValues) => {
      const payload = { ...body, amount: String(body.amount), unit: body.unit || null, condition: body.condition || null }
      return editing !== null && editing !== 'new'
        ? apiFetch<QuoteOptionPrice>(`/qte/option-prices/${editing.id}`, { method: 'PUT', body: payload })
        : apiFetch<QuoteOptionPrice>('/qte/option-prices', { method: 'POST', body: payload })
    },
    onSuccess: (saved) => {
      void queryClient.invalidateQueries({ queryKey: OPTION_PRICES_KEY })
      message.success(`${saved.name}을(를) 저장했습니다.`)
      setEditing(null)
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  const labelOf = (choices: { code: string; label: string }[] | undefined, code: string) => choices?.find((c) => c.code === code)?.label ?? code
  const open = (target: QuoteOptionPrice | 'new') => {
    setEditing(target)
    form.resetFields()
    form.setFieldsValue(target === 'new' ? { category: 'option', pricing: 'fixed', is_active: true } : target)
  }
  const columns: TableColumnsType<QuoteOptionPrice> = [
    { title: '종류', key: 'category', width: 150, render: (_, o) => labelOf(list.data?.categories, o.category) },
    { title: '코드', dataIndex: 'code', width: 130 },
    { title: '이름', dataIndex: 'name' },
    { title: '가격', key: 'amount', width: 170, align: 'right', render: (_, o) => amountText(o) },
    { title: '정하는 기준', dataIndex: 'condition', render: (v: string | null) => v ?? '-' },
    { title: '상태', key: 'active', width: 90, render: (_, o) => (o.is_active ? <Tag color="green">사용</Tag> : <Tag>쓰지 않음</Tag>) },
    ...(canWrite
      ? [
          {
            title: '',
            key: 'edit',
            width: 70,
            render: (_: unknown, o: QuoteOptionPrice) => (
              <Button size="small" onClick={() => open(o)}>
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
        제어반과 교반기·부속은 본체에 더하고, 추가 옵션은 합계에 넣지 않고 따로 보여 줍니다. 원가 계산 탭의 "견적별 입력"에서 견적마다 고릅니다.
      </Typography.Text>
      {list.data?.items.some((o) => o.data_source === 'synthetic') && <Alert type="info" showIcon title="가상 데이터: 지어낸 가격 기준입니다." />}
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      {canWrite && (
        <Button type="primary" style={{ alignSelf: 'flex-start' }} onClick={() => open('new')}>
          가격 기준 추가
        </Button>
      )}
      <Table<QuoteOptionPrice> rowKey="id" size="small" columns={columns} dataSource={list.data?.items ?? []} loading={list.isLoading} pagination={false} scroll={{ x: 900 }} locale={{ emptyText: '등록한 가격 기준이 없습니다.' }} />
      <Modal
        title={editing === 'new' ? '가격 기준 추가' : '가격 기준 고치기'}
        open={editing !== null}
        onCancel={() => setEditing(null)}
        onOk={() => form.submit()}
        okText="저장"
        cancelText="취소"
        confirmLoading={save.isPending}
        destroyOnHidden
      >
        <Form form={form} layout="vertical" onFinish={(v) => save.mutate(v)}>
          <Form.Item name="code" label="코드" rules={[{ required: true, max: 50, pattern: /^[A-Za-z0-9가-힣_.-]+$/, message: '글자·숫자·_ . - 만 (빈칸 없이)' }]}>
            <Input disabled={editing !== 'new'} />
          </Form.Item>
          <Form.Item name="name" label="이름" rules={[{ required: true, whitespace: true, max: 200 }]}>
            <Input />
          </Form.Item>
          <Form.Item name="category" label="종류" rules={[{ required: true }]}>
            <Select options={list.data?.categories.map((c) => ({ value: c.code, label: c.label }))} />
          </Form.Item>
          <Form.Item name="pricing" label="가격 방식" rules={[{ required: true }]}>
            <Select options={list.data?.pricings.map((c) => ({ value: c.code, label: c.label }))} />
          </Form.Item>
          <Form.Item name="amount" label={pricing === 'percent_of_body' ? '비율(%)' : pricing === 'per_unit' ? '단가(원)' : '금액(원)'} rules={[{ required: true, message: '0 이상의 숫자' }]}>
            <InputNumber<string> stringMode min="0" style={{ width: 200 }} />
          </Form.Item>
          {pricing === 'per_unit' && (
            <Form.Item name="unit" label="단위" rules={[{ required: true, max: 20 }]}>
              <Input style={{ width: 120 }} placeholder="개" />
            </Form.Item>
          )}
          <Form.Item name="condition" label="정하는 기준(한 줄)" rules={[{ max: 500 }]}>
            <Input />
          </Form.Item>
          <Form.Item name="is_active" label="사용" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>
    </Flex>
  )
}
