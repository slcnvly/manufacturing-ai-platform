// QTE-04 BOM자동생성, QTE-03 견적자동산출(규칙 원가).
// 도면(객체 인식 결과 관리에서 BOM 필수 Feature 확정) → 표준 BOM 템플릿 + 시스템용 산식 → BOM 수량·중량
// → 17 단가 기준으로 자재·임률·간접비 원가. 빠진 입력값은 0으로 계산하지 않고 줄마다 표시한다.
// 원가(단가·금액)는 관리자·생산·견적 역할만 볼 수 있다(서버도 403).
// 견적서: 규칙 원가 합계 × 수량. 불완전한 원가·확인 필요 메모는 견적서에도 그대로 표시한다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Descriptions, Flex, Form, Input, InputNumber, Select, Space, Table, Tabs, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import { useSearchParams } from 'react-router'
import { ApiError, apiFetch, errorMessage } from '../api/client'
import type { BomLine, CadFileSummary, GeneratedBom, Page, QuoteBreakdown, QuoteDocument, QuoteInputs, RuleQuote, RuleQuoteLine } from '../api/types'
import { useMe } from '../auth/context'
import { DataSourceTag } from '../components/DataSourceTag'
import { CAD_KEY, JOB_STATUS } from './CadAnalysisPage'
import { QteOptionPricesTab } from './QteOptionPricesTab'
import { QteWorkStandardsTab } from './QteWorkStandardsTab'
import { useOptionPrices, useWorkStandards } from './qteOptionPrices'

const BOM_KEY = ['qte', 'bom'] as const

const BOM_STATUS: Record<GeneratedBom['status'], { text: string; color: string }> = {
  complete: { text: '완료', color: 'green' },
  incomplete: { text: '빠진 입력값 있음', color: 'orange' },
  no_template: { text: '템플릿 없음', color: 'red' },
}
const QUANTITY_SOURCE: Record<BomLine['quantity_source'], string> = {
  formula: '시스템 산식',
  base: '기준 수량',
  missing: '계산 못 함',
}
const KIND: Record<RuleQuoteLine['kind'], string> = {
  material: '자재',
  labor: '임률',
  outsource: '외주',
  indirect: '간접비',
  purchase: '구매품',
  fabrication: '제작',
  control_panel: '제어반',
  transport: '운반·설치',
  admin: '관리비',
  profit: '이윤',
  option: '옵션',
}

function formatNumber(value: string | null, digits = 3): string {
  if (value === null) return '-'
  const n = Number(value)
  return Number.isFinite(n) ? n.toLocaleString('ko-KR', { maximumFractionDigits: digits }) : value
}

// 금액은 서버가 반올림한 Decimal 문자열을 그대로 쓴다(자릿수 구분만 넣는다).
function formatAmount(value: string | null): string {
  if (value === null) return '-'
  const [whole, fraction] = value.split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return fraction ? `${grouped}.${fraction}` : grouped
}

function MissingList({ items }: { items: string[] }) {
  if (items.length === 0) return null
  return (
    <Flex vertical gap={2}>
      {items.map((m) => (
        <Tag key={m} color="orange" style={{ whiteSpace: 'normal' }}>
          {m}
        </Tag>
      ))}
    </Flex>
  )
}

function useDrawingSelection() {
  const [params, setParams] = useSearchParams()
  const fileId = Number(params.get('file')) || null
  const files = useQuery({
    queryKey: [...CAD_KEY, 'list', 'select'],
    queryFn: () => apiFetch<Page<CadFileSummary>>('/qte/cad-files', { query: { page_size: 100 } }),
  })
  const select = (
    <Select
      showSearch
      placeholder="도면 선택"
      style={{ maxWidth: 560 }}
      value={fileId ?? undefined}
      optionFilterProp="label"
      onChange={(id: number) => setParams({ file: String(id) })}
      options={files.data?.items.map((item) => ({
        value: item.id,
        label: `#${item.id} ${item.file_name}${item.drawing_no ? ` · ${item.drawing_no}` : ''} (${JOB_STATUS[item.job_status].text})`,
      }))}
    />
  )
  return { fileId, select }
}

function useLatestBom(fileId: number | null) {
  return useQuery({
    queryKey: [...BOM_KEY, fileId],
    queryFn: async () => {
      try {
        return await apiFetch<GeneratedBom>(`/qte/cad-files/${fileId}/bom`)
      } catch (e) {
        if (e instanceof ApiError && e.status === 404) return null
        throw e
      }
    },
    enabled: fileId !== null,
  })
}

function BomHeader({ bom }: { bom: GeneratedBom }) {
  return (
    <Flex vertical gap={8}>
      {bom.data_source === 'synthetic' && (
        <Alert type="info" showIcon title="가상 데이터: 가상 도면·가상 템플릿·가상 산식으로 만든 결과입니다." />
      )}
      {bom.notes.map((n) => (
        <Alert key={n} type="warning" showIcon title={n} />
      ))}
      <Descriptions
        size="small"
        bordered
        column={{ xs: 1, md: 2, xl: 3 }}
        items={[
          { key: 'source', label: '출처 등급', children: <DataSourceTag source={bom.data_source} /> },
          { key: 'status', label: 'BOM 상태', children: <Tag color={BOM_STATUS[bom.status].color}>{BOM_STATUS[bom.status].text}</Tag> },
          { key: 'template', label: '표준 BOM', children: bom.template_code ? `${bom.template_code} v${bom.template_version}` : '템플릿 없음' },
          {
            key: 'vars',
            label: '산식 변수',
            children: Object.entries(bom.variables)
              .map(([k, v]) => `${k}=${v ?? '(없음)'}`)
              .join(', '),
          },
          { key: 'created', label: '생성', children: `${dayjs(bom.created_at).format('YYYY-MM-DD HH:mm')} · ${bom.created_by}` },
        ]}
      />
    </Flex>
  )
}

export function QteBomPage() {
  const me = useMe()
  const canWrite = me.permissions.QTE === 'write'
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const { fileId, select } = useDrawingSelection()
  const detail = useQuery({
    queryKey: [...CAD_KEY, fileId],
    queryFn: () => apiFetch<{ bom_ready: boolean; missing_for_bom: string[] }>(`/qte/cad-files/${fileId}`),
    enabled: fileId !== null,
  })
  const bom = useLatestBom(fileId)
  const generate = useMutation({
    mutationFn: () => apiFetch<GeneratedBom>(`/qte/cad-files/${fileId}/bom`, { method: 'POST' }),
    onSuccess: (body) => {
      queryClient.setQueryData([...BOM_KEY, fileId], body)
      void queryClient.invalidateQueries({ queryKey: ['qte', 'quote'] })
      message.success('BOM을 만들었습니다.')
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  const columns: TableColumnsType<BomLine> = [
    { title: '#', dataIndex: 'line_no', width: 48 },
    { title: '부위', dataIndex: 'part', width: 140 },
    { title: '자재', key: 'item', render: (_, l) => `${l.item_code} · ${l.item_name}${l.material_grade ? ` (${l.material_grade})` : ''}` },
    {
      title: '수량',
      key: 'qty',
      width: 150,
      render: (_, l) => (
        <Space orientation="vertical" size={0}>
          <span>
            {formatNumber(l.quantity)} {l.unit}
          </span>
          <Typography.Text type="secondary">{QUANTITY_SOURCE[l.quantity_source]}</Typography.Text>
        </Space>
      ),
    },
    {
      title: '산식',
      key: 'formula',
      render: (_, l) => (
        <Space orientation="vertical" size={0}>
          {l.system_quantity_formula ? <Typography.Text code>{l.system_quantity_formula}</Typography.Text> : null}
          {l.note && <Tag color="blue">{l.note}</Tag>}
          {l.reference_formula && <Typography.Text type="secondary">원문(참고): {l.reference_formula}</Typography.Text>}
        </Space>
      ),
    },
    {
      title: '중량(kg)',
      key: 'weight',
      width: 130,
      render: (_, l) => (
        <Space orientation="vertical" size={0}>
          <span>{formatNumber(l.weight_kg)}</span>
          {l.density_g_cm3 && <Typography.Text type="secondary">밀도 {l.density_g_cm3} g/cm³ [가정]</Typography.Text>}
        </Space>
      ),
    },
    { title: '주 공정', key: 'process', width: 120, render: (_, l) => l.process_name },
    { title: '빠진 입력값', key: 'missing', width: 240, render: (_, l) => <MissingList items={l.missing} /> },
  ]
  return (
    <>
      <Typography.Title level={4}>BOM자동생성</Typography.Title>
      <Flex vertical gap={16}>
        {select}
        {fileId === null && <Alert type="info" showIcon title="도면을 고르세요. 객체 인식 결과 관리(QTE-02)에서 BOM 필수 Feature를 확정해야 만들 수 있습니다." />}
        {detail.data && !detail.data.bom_ready && (
          <Alert type="warning" showIcon title={`BOM 생성 전에 확정할 Feature: ${detail.data.missing_for_bom.join(', ') || '도면 처리 완료'}`} />
        )}
        {fileId !== null && canWrite && (
          <Button type="primary" style={{ alignSelf: 'flex-start' }} disabled={!detail.data?.bom_ready} loading={generate.isPending} onClick={() => generate.mutate()}>
            {bom.data ? 'BOM 다시 만들기' : 'BOM 만들기'}
          </Button>
        )}
        {bom.isError && <Alert type="error" showIcon title={errorMessage(bom.error)} />}
        {bom.data === null && <Alert type="info" showIcon title="아직 만든 BOM이 없습니다." />}
        {bom.data && (
          <Card size="small" title={`BOM #${bom.data.id} · ${bom.data.file_name}`}>
            <Flex vertical gap={12}>
              <BomHeader bom={bom.data} />
              <Table<BomLine> rowKey="line_no" size="small" columns={columns} dataSource={bom.data.lines} pagination={false} scroll={{ x: 1100 }} locale={{ emptyText: '상세 줄이 없습니다.' }} />
            </Flex>
          </Card>
        )}
      </Flex>
    </>
  )
}

// 견적서의 금액 구성(견적 구조): 본체와 그 안의 항목, 운반·설치, 일반관리비, 기업이윤, 합계. 추가 옵션은 합계 밖.
function QuoteBreakdownTable({ breakdown }: { breakdown: QuoteBreakdown }) {
  const amount = (value: string | null | undefined) => (value === null || value === undefined ? '미확정' : formatAmount(value))
  const items = breakdown.items ?? []
  const rows: { key: string; label: string; amount: string; level: 0 | 1; strong?: boolean }[] = [
    { key: 'body', label: '본체', amount: amount(breakdown.body_amount), level: 0, strong: true },
    ...items.filter((i) => i.in_body).map((i) => ({ key: i.code, label: i.label, amount: amount(i.amount), level: 1 as const })),
    ...items.filter((i) => !i.in_body).map((i) => ({ key: i.code, label: i.label, amount: amount(i.amount), level: 0 as const })),
    { key: 'total', label: '합계(1대)', amount: amount(breakdown.total_amount), level: 0, strong: true },
    ...(breakdown.options ?? []).map((o, index) => ({ key: `option-${index}`, label: `${o.label} (합계 밖)`, amount: amount(o.amount), level: 0 as const })),
  ]
  return (
    <Table
      style={{ marginTop: 8, maxWidth: 520 }}
      size="small"
      rowKey="key"
      pagination={false}
      dataSource={rows}
      columns={[
        { title: '금액 구성(1대 기준)', key: 'label', render: (_, r) => <span style={{ paddingLeft: r.level * 16, fontWeight: r.strong ? 600 : 400 }}>{r.label}</span> },
        { title: '금액(원)', key: 'amount', align: 'right', width: 160, render: (_, r) => <span style={{ fontWeight: r.strong ? 600 : 400 }}>{r.amount}</span> },
      ]}
    />
  )
}

function QuoteDocuments({ bomId, canWrite, synthetic }: { bomId: number; canWrite: boolean; synthetic: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const [form] = Form.useForm<{ quantity: number; customer_name?: string; remarks?: string }>()
  const key = ['qte', 'quote-documents', bomId]
  const documents = useQuery({ queryKey: key, queryFn: () => apiFetch<QuoteDocument[]>(`/qte/boms/${bomId}/quote-documents`) })
  const create = useMutation({
    mutationFn: (body: { quantity: number; customer_name?: string; remarks?: string }) =>
      apiFetch<QuoteDocument>(`/qte/boms/${bomId}/quote-documents`, { method: 'POST', body }),
    onSuccess: (doc) => {
      void queryClient.invalidateQueries({ queryKey: key })
      message.success(`견적서 ${doc.quote_no}를 만들었습니다.`)
      form.resetFields()
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  return (
    <Card size="small" title="견적서">
      <Flex vertical gap={12}>
        {canWrite && (
          <Form form={form} layout="inline" initialValues={{ quantity: 1 }} onFinish={(v) => create.mutate(v)}>
            <Form.Item name="quantity" label="수량" rules={[{ required: true, type: 'integer', min: 1, max: 100000, message: '1~100,000' }]}>
              <InputNumber min={1} max={100000} precision={0} />
            </Form.Item>
            <Form.Item name="customer_name" label="고객" rules={[{ max: 200 }]}>
              <Input placeholder={synthetic ? '가상 고객사' : '고객명'} style={{ width: 200 }} />
            </Form.Item>
            <Form.Item name="remarks" label="비고" rules={[{ max: 500 }]}>
              <Input style={{ width: 240 }} />
            </Form.Item>
            <Button type="primary" htmlType="submit" loading={create.isPending}>
              견적서 만들기
            </Button>
          </Form>
        )}
        {documents.isError && <Alert type="error" showIcon title={errorMessage(documents.error)} />}
        {documents.data?.length === 0 && <Typography.Text type="secondary">이 BOM으로 만든 견적서가 없습니다.</Typography.Text>}
        {documents.data?.map((d) => (
          <Card key={d.id} size="small" type="inner" title={`${d.quote_no}${d.customer_name ? ` · ${d.customer_name}` : ''}`}
            extra={
              <Space>
                {d.data_source === 'synthetic' && <Tag>가상 데이터</Tag>}
                {d.cost_status === 'incomplete' ? <Tag color="orange">원가 불완전</Tag> : <Tag color="green">원가 완전</Tag>}
                {d.needs_review && <Tag color="gold">확인 필요</Tag>}
              </Space>
            }
          >
            <Descriptions
              size="small"
              column={{ xs: 1, md: 3 }}
              items={[
                { key: 'file', label: '도면', children: d.file_name },
                { key: 'qty', label: '수량', children: d.quantity.toLocaleString('ko-KR') },
                { key: 'unit', label: '단가(원)', children: d.unit_price === null ? '미확정(원가 불완전)' : formatAmount(d.unit_price) },
                { key: 'total', label: '금액(원)', children: d.total_amount === null ? '미확정(원가 불완전)' : formatAmount(d.total_amount) },
                { key: 'valid', label: '유효기한 [가정]', children: d.valid_until },
                { key: 'by', label: '작성', children: `${dayjs(d.created_at).format('YYYY-MM-DD HH:mm')} · ${d.created_by}` },
              ]}
            />
            {d.breakdown.items && d.breakdown.items.length > 0 && <QuoteBreakdownTable breakdown={d.breakdown} />}
            {d.notes.length > 0 && <Alert style={{ marginTop: 8 }} type={d.cost_status === 'incomplete' ? 'warning' : 'info'} showIcon title={d.notes[0]} description={d.notes.slice(1).join(' · ') || undefined} />}
            {d.remarks && <Typography.Paragraph style={{ marginTop: 8, marginBottom: 0 }}>비고: {d.remarks}</Typography.Paragraph>}
          </Card>
        ))}
      </Flex>
    </Card>
  )
}

// 견적 구조의 견적별 입력: 운반·설치 금액, 일반관리비·기업이윤(비율, 곱하는 바탕, 끝자리 처리).
// 저장하면 서버가 원가를 다시 계산해 새 계산으로 쌓는다(앞 계산은 남는다).
function QuoteInputsForm({ quote }: { quote: RuleQuote }) {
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
                    <Form.Item name={[field.name, 'quantity']} initialValue="1" style={{ marginBottom: 0 }} tooltip="수량 × 단가 방식에서만 쓰입니다">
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

export function QteCostPage() {
  const me = useMe()
  const { fileId, select } = useDrawingSelection()
  const bom = useLatestBom(fileId)
  // 열람 가능 여부는 서버 판단(can_view_prices)을 따른다. 서버도 권한 없는 역할에 403을 준다.
  const pricesVisible = bom.data?.prices_visible === true
  const bomId = bom.data?.id ?? null
  const quote = useQuery({
    queryKey: ['qte', 'quote', bomId],
    queryFn: () => apiFetch<RuleQuote>(`/qte/boms/${bomId}/quote`),
    enabled: bomId !== null && pricesVisible,
  })
  const columns: TableColumnsType<RuleQuoteLine> = [
    { title: '#', dataIndex: 'line_no', width: 48 },
    { title: '구분', key: 'kind', width: 70, render: (_, l) => KIND[l.kind] },
    { title: '항목', key: 'desc', render: (_, l) => `${l.description} (${l.target_code})` },
    { title: '기준 수량', key: 'basis', width: 150, render: (_, l) => (l.basis_quantity === null ? '-' : `${formatNumber(l.basis_quantity)} ${l.basis_unit ?? ''}`) },
    { title: '단가', key: 'price', width: 150, render: (_, l) => (l.unit_price === null ? '-' : `${formatAmount(l.unit_price)} ${l.price_unit ?? ''}`) },
    {
      title: '금액(원)',
      key: 'amount',
      width: 150,
      align: 'right',
      render: (_, l) => (
        <Space size={4}>
          {!l.in_total && <Tag>합계 밖</Tag>}
          {formatAmount(l.amount)}
        </Space>
      ),
    },
    {
      title: '빠진 입력값·확인',
      key: 'missing',
      width: 280,
      render: (_, l) => (
        <Flex vertical gap={2}>
          <MissingList items={l.missing} />
          {l.notes.map((n) => (
            <Typography.Text key={n} type="warning">
              {n}
            </Typography.Text>
          ))}
        </Flex>
      ),
    },
  ]
  const q = quote.data
  // 견적 구조인 환경에서만(서버가 알려 준다) 가격 기준 탭을 보여 준다. 금액 권한이 없으면 서버가 403을 준다.
  const optionPrices = useOptionPrices()
  const costTab = (
      <Flex vertical gap={16}>
        {select}
        {bom.data && !pricesVisible && <Alert type="warning" showIcon title="단가·원가는 관리자·생산·견적 역할만 볼 수 있습니다." />}
        {fileId === null && <Alert type="info" showIcon title="도면을 고르세요. BOM자동생성(QTE-04)에서 BOM을 먼저 만듭니다." />}
        {bom.data === null && <Alert type="info" showIcon title="이 도면으로 만든 BOM이 없습니다. BOM자동생성에서 먼저 만드세요." />}
        {bom.isError && <Alert type="error" showIcon title={errorMessage(bom.error)} />}
        {quote.isError && <Alert type="error" showIcon title={errorMessage(quote.error)} />}
        {bom.data && pricesVisible && q && (
          <Card size="small" title={`BOM #${q.bom_id} 규칙 원가 · 단가 기준일 ${q.price_date}`}>
            <Flex vertical gap={12}>
              {q.data_source === 'synthetic' && <Alert type="info" showIcon title="가상 데이터: 가상 단가·임률로 계산한 원가입니다. 실제 견적이 아닙니다." />}
              {q.needs_review && <Alert type="warning" showIcon title="확인 필요: 합계를 그대로 쓰기 전에 확인할 사항이 있습니다." description={q.review_notes.join(' ')} />}
              {bom.data.status === 'no_template' && <Alert type="warning" showIcon title="템플릿 없음: 표준 BOM이 없어 원가를 계산하지 못했습니다." />}
              <Descriptions
                size="small"
                bordered
                column={{ xs: 1, md: 3 }}
                items={[
                  {
                    key: 'status',
                    label: '합계 상태',
                    children: q.status === 'complete' ? <Tag color="green">완전</Tag> : <Tag color="orange">불완전(빠진 입력값 있음)</Tag>,
                  },
                  {
                    key: 'subtotal',
                    label: q.structure === 'quote_structure' ? '본체' : '소계(자재+임률+외주)',
                    children: q.subtotal_amount === null ? '불완전' : `${formatAmount(q.subtotal_amount)} 원`,
                  },
                  {
                    key: 'total',
                    label: '합계',
                    children: (
                      <Space>
                        {q.total_amount === null ? '불완전' : `${formatAmount(q.total_amount)} 원`}
                        {q.needs_review && <Tag color="gold">확인 필요</Tag>}
                      </Space>
                    ),
                  },
                  {
                    key: 'rules',
                    label: '계산 규칙 [가정]',
                    children: `반올림 ${q.settings_snapshot.amount_rounding} · 단위 ${q.settings_snapshot.amount_quantum}원 · 하루 공수 ${q.settings_snapshot.labor_hours_per_day}h`,
                  },
                ]}
              />
              {q.structure === 'quote_structure' && me.permissions.QTE === 'write' && bom.data.status !== 'no_template' && <QuoteInputsForm quote={q} />}
              <Table<RuleQuoteLine> rowKey="line_no" size="small" columns={columns} dataSource={q.lines} pagination={false} scroll={{ x: 1000 }} locale={{ emptyText: '계산한 줄이 없습니다.' }} />
            </Flex>
          </Card>
        )}
        {bom.data && pricesVisible && q && <QuoteDocuments bomId={q.bom_id} canWrite={me.permissions.QTE === 'write'} synthetic={q.data_source === 'synthetic'} />}
      </Flex>
  )
  return (
    <>
      <Typography.Title level={4}>견적자동산출(규칙 원가)</Typography.Title>
      {optionPrices.data?.enabled ? (
        <Tabs
          items={[
            { key: 'cost', label: '원가 계산', children: costTab },
            { key: 'options', label: '옵션·제어반 가격', children: <QteOptionPricesTab canWrite={me.permissions.QTE === 'write'} /> },
            { key: 'work', label: '작업량 기준', children: <QteWorkStandardsTab canWrite={me.permissions.QTE === 'write'} /> },
          ]}
        />
      ) : (
        costTab
      )}
    </>
  )
}
