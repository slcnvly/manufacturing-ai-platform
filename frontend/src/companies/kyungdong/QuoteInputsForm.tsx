// QTE-03 견적 구조의 견적별 입력: 운반·설치 금액, 일반관리비·기업이윤(비율, 곱하는 바탕, 끝자리 처리).
// 저장하면 서버가 원가를 다시 계산해 새 계산으로 쌓는다(앞 계산은 남는다).
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { App, Button, Card, Flex, Form, InputNumber, Select, Space, Typography } from 'antd'
import { apiFetch, errorMessage } from '../../api/client'
import type { QuoteInputs, RuleQuote } from '../../api/types'
import { useOptionPrices, useWorkStandards } from './qteOptionPrices'

export function QuoteInputsForm({ quote }: { quote: RuleQuote }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const [form] = Form.useForm<QuoteInputs>()
  const optionPrices = useOptionPrices()
  // 쓰는 가격 기준만 고를 수 있다(이미 고른 것은 쓰지 않음으로 바뀌었어도 이름이 보이게 남긴다)
  const chosen = new Set((quote.inputs.selections ?? []).map((s) => s.option_id))
  const optionChoices = (optionPrices.data?.items ?? [])
    .filter((o) => o.is_active || chosen.has(o.id))
    .map((o) => ({ value: o.id, label: `${optionPrices.data?.categories.find((c) => c.code === o.category)?.label ?? ''} · ${o.name}`, disabled: !o.is_active }))
  const workStandards = useWorkStandards()
  const workChoices = [...new Map((workStandards.data?.items ?? []).map((s) => [s.work_type_code, s.work_type_name])).entries()].map(([value, label]) => ({ value, label }))
  const save = useMutation({
    mutationFn: (body: QuoteInputs) => apiFetch<RuleQuote>(`/qte/boms/${quote.bom_id}/quote`, { method: 'PUT', body }),
    onSuccess: (body) => {
      queryClient.setQueryData(['qte', 'quote', quote.bom_id], body)
      message.success('원가를 다시 계산했습니다.')
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  // 작업량을 고치지 않았고 지금 값이 기준 제안값이면 작업량을 보내지 않는다(서버가 다시 제안값으로 계산).
  const submit = (v: QuoteInputs, useSuggestion: boolean) =>
    save.mutate({
      transport_amount: v.transport_amount === null || v.transport_amount === undefined ? null : String(v.transport_amount),
      admin_percent: String(v.admin_percent),
      profit_percent: String(v.profit_percent),
      overhead_base: v.overhead_base,
      overhead_rounding: v.overhead_rounding,
      selections: (v.selections ?? []).filter((s) => s && s.option_id).map((s) => ({ option_id: s.option_id, quantity: String(s.quantity ?? 1) })),
      work:
        useSuggestion || (quote.inputs.work_source === 'suggested' && !form.isFieldTouched('work'))
          ? null
          : (v.work ?? []).map((w) => ({ work_type_code: w.work_type_code, persons: String(w.persons), days: String(w.days) })),
    })
  return (
    <Card size="small" type="inner" title="견적별 입력">
      <Form
        form={form}
        layout="inline"
        key={quote.quote_id}
        initialValues={quote.inputs}
        onFinish={(v) => submit(v, false)}
        style={{ rowGap: 8 }}
      >
        <Form.Item name="transport_amount" label="운반·설치(원)" tooltip="없으면 0을 넣습니다. 비워 두면 합계를 계산하지 않습니다.">
          <InputNumber<string> stringMode min="0" precision={0} style={{ width: 150 }} placeholder="없으면 0" />
        </Form.Item>
        <Form.Item name="admin_percent" label="일반관리비(%)" rules={[{ required: true, message: '0~100' }]}>
          <InputNumber<string> stringMode min="0" max="100" style={{ width: 90 }} />
        </Form.Item>
        <Form.Item name="profit_percent" label="기업이윤(%)" rules={[{ required: true, message: '0~100' }]}>
          <InputNumber<string> stringMode min="0" max="100" style={{ width: 90 }} />
        </Form.Item>
        <Form.Item name="overhead_base" label="곱하는 바탕" rules={[{ required: true }]}>
          <Select style={{ width: 170 }} options={quote.overhead_bases.map((c) => ({ value: c.code, label: c.label }))} />
        </Form.Item>
        <Form.Item name="overhead_rounding" label="끝자리" rules={[{ required: true }]}>
          <Select style={{ width: 150 }} options={quote.overhead_roundings.map((c) => ({ value: c.code, label: c.label }))} />
        </Form.Item>
        <div style={{ flexBasis: '100%' }}>
          <Typography.Text type="secondary">
            제작 작업량(인원 × 일수){quote.inputs.work_source === 'suggested' ? ' — 지금 값은 작업량 기준의 제안값입니다. 고치면 넣은 값으로 계산합니다.' : ' — 넣은 값으로 계산했습니다.'}
          </Typography.Text>
          <Form.List name="work">
            {(fields, { add, remove }) => (
              <Flex vertical gap={6} style={{ marginTop: 6 }}>
                {fields.map((field) => (
                  <Space key={field.key} align="baseline">
                    <Form.Item name={[field.name, 'work_type_code']} rules={[{ required: true, message: '고르세요' }]} style={{ marginBottom: 0 }}>
                      <Select aria-label="작업 종류" placeholder="작업 종류" style={{ width: 220 }} options={workChoices} />
                    </Form.Item>
                    <Form.Item name={[field.name, 'persons']} rules={[{ required: true, message: '인원' }]} style={{ marginBottom: 0 }}>
                      <InputNumber<string> stringMode min="0" aria-label="인원" suffix="명" style={{ width: 100 }} />
                    </Form.Item>
                    <Form.Item name={[field.name, 'days']} rules={[{ required: true, message: '일수' }]} style={{ marginBottom: 0 }}>
                      <InputNumber<string> stringMode min="0" aria-label="일수" suffix="일" style={{ width: 100 }} />
                    </Form.Item>
                    <Button size="small" onClick={() => remove(field.name)}>
                      빼기
                    </Button>
                  </Space>
                ))}
                <Space>
                  <Button onClick={() => add({ persons: '1', days: '1' })} disabled={workChoices.length === 0}>
                    작업 추가
                  </Button>
                  {quote.inputs.work_source === 'entered' && (
                    <Button onClick={() => submit(form.getFieldsValue(true) as QuoteInputs, true)} loading={save.isPending}>
                      기준 제안값으로 되돌려 계산
                    </Button>
                  )}
                </Space>
              </Flex>
            )}
          </Form.List>
        </div>
        <div style={{ flexBasis: '100%' }}>
          <Form.List name="selections">
            {(fields, { add, remove }) => (
              <Flex vertical gap={6}>
                {fields.map((field) => (
                  <Space key={field.key} align="baseline">
                    <Form.Item name={[field.name, 'option_id']} rules={[{ required: true, message: '고르세요' }]} style={{ marginBottom: 0 }}>
                      <Select aria-label="옵션·제어반" placeholder="옵션·제어반·부속" style={{ width: 320 }} options={optionChoices} />
                    </Form.Item>
                    <Form.Item name={[field.name, 'quantity']} style={{ marginBottom: 0 }} tooltip="수량 × 단가 방식에서만 쓰입니다">
                      <InputNumber<string> stringMode min="0.001" aria-label="수량" style={{ width: 90 }} />
                    </Form.Item>
                    <Button size="small" onClick={() => remove(field.name)}>
                      빼기
                    </Button>
                  </Space>
                ))}
                <Button style={{ alignSelf: 'flex-start' }} onClick={() => add({ quantity: '1' })} disabled={optionChoices.length === 0}>
                  옵션·제어반 추가
                </Button>
              </Flex>
            )}
          </Form.List>
        </div>
        <Button type="primary" htmlType="submit" loading={save.isPending}>
          다시 계산
        </Button>
      </Form>
    </Card>
  )
}
