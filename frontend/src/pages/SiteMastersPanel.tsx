// 현장 단위 견적의 기준정보(QTE-03 화면의 "기준정보" 탭): 규격·단중 / kg 단가(일반·거래처) / 개수 단가 / 거래처별 대응표.
// 단가는 서버가 금액 권한이 있는 역할에만 준다(없으면 403 → 안내만 보인다). kg 단가는 엑셀로도 올린다(미리보기 → 확정).
import { PlusOutlined, UploadOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, DatePicker, Flex, Form, Input, InputNumber, Select, Table, Tabs, Tag, Typography, Upload } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { ApiError, apiFetch, errorMessage } from '../api/client'
import type { MemberSpec, RateImportResult, SpecMapping, UnitPrice, WeightRate } from '../api/types'
import { GradeRatesTab, PriceTermsTab, ThicknessRulesTab, TransportRatesTab } from './PriceTermsTabs'

const KEY = ['qte', 'site-masters'] as const
const SPEC_KEY = ['qte', 'member-specs'] as const
// 단면 종류의 표시 이름(회사 고유의 제품 이름이 아니라 단면 모양을 가리키는 말만 쓴다)
const SHAPE: Record<MemberSpec['shape'], string> = { square_tube: '각관', c_channel: '형강' }
const RATE_HEADERS = ['규격 코드', '거래처 코드', '적용 시작일', '적용 종료일', 'kg당 자재원가', 'kg당 가공비', 'kg당 조정']

function num(value: string | null | undefined): string {
  if (value === null || value === undefined) return '-'
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed.toLocaleString('ko-KR') : value
}

function day(value: Dayjs | null | undefined): string | null {
  return value ? value.format('YYYY-MM-DD') : null
}

function text(value: number | null | undefined): string | null {
  return value === null || value === undefined ? null : String(value)
}

function forbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403
}

const PRICE_HIDDEN = '단가는 금액 권한이 있는 역할에만 보입니다.'

function useSpecs() {
  return useQuery({ queryKey: SPEC_KEY, queryFn: () => apiFetch<{ items: MemberSpec[] }>('/qte/member-specs') })
}

function SpecSelect(props: { value?: string; onChange?: (v: string) => void; label: string }) {
  const specs = useSpecs()
  return (
    <Select
      style={{ width: 220 }}
      showSearch
      aria-label={props.label}
      value={props.value}
      onChange={props.onChange}
      options={specs.data?.items.map((s) => ({ value: s.spec_code, label: s.spec_code }))}
    />
  )
}

// ---------------------------------------------------------------- 규격·단중

interface SpecForm {
  spec_code: string
  shape: MemberSpec['shape']
  height: number
  width: number
  thickness: number
  unit_weight_kg_per_m: number | null
}

function SpecsTab({ canWrite }: { canWrite: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const specs = useSpecs()
  const [form] = Form.useForm<SpecForm>()
  const [weights, setWeights] = useState<Record<number, number | null>>({})
  const refresh = () => void queryClient.invalidateQueries({ queryKey: SPEC_KEY })
  const create = useMutation({
    mutationFn: (v: SpecForm) =>
      apiFetch<MemberSpec>('/qte/member-specs', {
        method: 'POST',
        body: { ...v, height: String(v.height), width: String(v.width), thickness: String(v.thickness), unit_weight_kg_per_m: text(v.unit_weight_kg_per_m) },
      }),
    onSuccess: () => {
      message.success('규격을 등록했습니다.')
      form.resetFields()
      refresh()
    },
  })
  const saveWeight = useMutation({
    mutationFn: (spec: MemberSpec) =>
      apiFetch<MemberSpec>(`/qte/member-specs/${spec.id}`, {
        method: 'PUT',
        body: { ...spec, unit_weight_kg_per_m: text(weights[spec.id]) },
      }),
    onSuccess: (saved) => {
      message.success(`${saved.spec_code}의 단중을 저장했습니다.`)
      refresh()
    },
  })
  const columns: TableColumnsType<MemberSpec> = [
    { title: '규격 코드', dataIndex: 'spec_code' },
    { title: '종류', dataIndex: 'shape', render: (s: MemberSpec['shape']) => SHAPE[s] },
    { title: '높이', dataIndex: 'height', render: num },
    { title: '폭', dataIndex: 'width', render: num },
    { title: '두께', dataIndex: 'thickness', render: num },
    {
      title: '단중(kg/m)',
      key: 'weight',
      render: (_, s) =>
        canWrite ? (
          <Flex gap={4}>
            <InputNumber
              size="small"
              min={0.001}
              aria-label={`${s.spec_code} 단중`}
              value={s.id in weights ? weights[s.id] : s.unit_weight_kg_per_m === null ? null : Number(s.unit_weight_kg_per_m)}
              onChange={(v) => setWeights({ ...weights, [s.id]: v })}
            />
            <Button size="small" disabled={!(s.id in weights)} loading={saveWeight.isPending} onClick={() => saveWeight.mutate(s)}>
              저장
            </Button>
          </Flex>
        ) : (
          num(s.unit_weight_kg_per_m)
        ),
    },
    { title: '', key: 'missing', render: (_, s) => (s.unit_weight_kg_per_m === null ? <Tag color="red">단중 없음</Tag> : null) },
  ]
  return (
    <Flex vertical gap={12}>
      <Typography.Text type="secondary">
        단중이 없는 규격은 견적에서 "빠진 입력값"으로 나옵니다. 도면에서 읽은 규격이 여기에 없으면 단중 없이 자동으로 더해집니다.
      </Typography.Text>
      {canWrite && (
        <Form form={form} layout="inline" onFinish={(v) => create.mutate(v)} initialValues={{ shape: 'c_channel' }}>
          <Form.Item name="spec_code" label="규격 코드" rules={[{ required: true, message: '규격 코드를 적어 주세요.' }]}>
            <Input style={{ width: 180 }} maxLength={50} />
          </Form.Item>
          <Form.Item name="shape" label="종류">
            <Select style={{ width: 100 }} options={[{ value: 'c_channel', label: SHAPE.c_channel }, { value: 'square_tube', label: SHAPE.square_tube }]} />
          </Form.Item>
          {(['height', 'width', 'thickness'] as const).map((name) => (
            <Form.Item key={name} name={name} label={{ height: '높이', width: '폭', thickness: '두께' }[name]} rules={[{ required: true, message: '값을 적어 주세요.' }]}>
              <InputNumber style={{ width: 90 }} min={0.1} />
            </Form.Item>
          ))}
          <Form.Item name="unit_weight_kg_per_m" label="단중(kg/m)">
            <InputNumber style={{ width: 110 }} min={0.001} />
          </Form.Item>
          <Button type="primary" htmlType="submit" icon={<PlusOutlined />} loading={create.isPending}>
            규격 등록
          </Button>
        </Form>
      )}
      {create.isError && <Alert type="error" showIcon title={errorMessage(create.error)} />}
      {saveWeight.isError && <Alert type="error" showIcon title={errorMessage(saveWeight.error)} />}
      {specs.isError && <Alert type="error" showIcon title={errorMessage(specs.error)} />}
      <Table<MemberSpec> rowKey="id" size="small" columns={columns} dataSource={specs.data?.items} loading={specs.isLoading} pagination={false} />
    </Flex>
  )
}

// ---------------------------------------------------------------- kg 단가

interface RateForm {
  spec_code: string
  customer_code?: string
  valid_from: Dayjs
  valid_to?: Dayjs | null
  material_cost_per_kg: number
  processing_cost_per_kg: number
  adjustment_per_kg?: number | null
}

function RateImport({ onSaved }: { onSaved: () => void }) {
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  const send = (mode: 'preview' | 'confirm') => {
    const form = new FormData()
    form.append('file', file as File)
    form.append('mode', mode)
    return apiFetch<RateImportResult>('/qte/weight-rates/import', { method: 'POST', body: form })
  }
  const preview = useMutation({ mutationFn: () => send('preview') })
  const confirm = useMutation({
    mutationFn: () => send('confirm'),
    onSuccess: (done) => {
      message.success(`단가 ${done.saved_count}줄을 넣었습니다.`)
      setFile(null)
      preview.reset()
      onSaved()
    },
  })
  const result = preview.data
  const columns: TableColumnsType<RateImportResult['rows'][number]> = [
    { title: '엑셀 줄', dataIndex: 'row_no', width: 70 },
    ...RATE_HEADERS.map((h) => ({ title: h, key: h, render: (_: unknown, r: RateImportResult['rows'][number]) => r.values[h] || '-' })),
    {
      title: '확인',
      key: 'errors',
      render: (_, r) => (r.errors.length === 0 ? <Tag color="green">넣을 수 있음</Tag> : <Typography.Text type="danger">{r.errors.join(' / ')}</Typography.Text>),
    },
  ]
  return (
    <Flex vertical gap={8}>
      <Typography.Text strong>엑셀로 올리기 (미리보기 → 확정)</Typography.Text>
      <Typography.Text type="secondary">
        xlsx 첫 시트, 첫 줄 머리글: {RATE_HEADERS.join(' · ')}. 거래처 코드가 비면 일반 단가입니다. 오류가 한 줄이라도 있으면 아무것도 넣지
        않습니다.
      </Typography.Text>
      <Flex gap={8} wrap>
        <Upload
          accept=".xlsx"
          maxCount={1}
          fileList={file ? [{ uid: 'selected', name: file.name, status: 'done' }] : []}
          beforeUpload={(selected) => {
            setFile(selected)
            preview.reset()
            confirm.reset()
            return false
          }}
          onRemove={() => {
            setFile(null)
            preview.reset()
          }}
        >
          <Button icon={<UploadOutlined />}>단가표 파일 선택</Button>
        </Upload>
        <Button disabled={!file} loading={preview.isPending} onClick={() => preview.mutate()}>
          미리보기
        </Button>
        <Button
          type="primary"
          disabled={!result || result.error_row_count > 0}
          loading={confirm.isPending}
          onClick={() => confirm.mutate()}
        >
          확정해서 넣기
        </Button>
      </Flex>
      {preview.isError && <Alert type="error" showIcon title={errorMessage(preview.error)} />}
      {confirm.isError && <Alert type="error" showIcon title={errorMessage(confirm.error)} />}
      {result && (
        <>
          <Alert
            type={result.error_row_count > 0 ? 'warning' : 'success'}
            showIcon
            title={`읽은 줄 ${result.row_count}개, 오류가 있는 줄 ${result.error_row_count}개`}
          />
          <Table rowKey="row_no" size="small" columns={columns} dataSource={result.rows} pagination={{ pageSize: 20 }} scroll={{ x: 1000 }} />
        </>
      )}
    </Flex>
  )
}

function RatesTab({ canWrite }: { canWrite: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const [form] = Form.useForm<RateForm>()
  const rates = useQuery({
    queryKey: [...KEY, 'weight-rates'],
    queryFn: () => apiFetch<{ items: WeightRate[] }>('/qte/weight-rates'),
    retry: false,
  })
  const refresh = () => void queryClient.invalidateQueries({ queryKey: KEY })
  const create = useMutation({
    mutationFn: (v: RateForm) =>
      apiFetch<WeightRate>('/qte/weight-rates', {
        method: 'POST',
        body: {
          spec_code: v.spec_code,
          customer_code: v.customer_code?.trim() || null,
          valid_from: day(v.valid_from),
          valid_to: day(v.valid_to),
          material_cost_per_kg: String(v.material_cost_per_kg),
          processing_cost_per_kg: String(v.processing_cost_per_kg),
          adjustment_per_kg: String(v.adjustment_per_kg ?? 0),
        },
      }),
    onSuccess: () => {
      message.success('단가를 등록했습니다.')
      form.resetFields()
      refresh()
    },
  })
  if (forbidden(rates.error)) return <Alert type="info" showIcon title={PRICE_HIDDEN} />
  const columns: TableColumnsType<WeightRate> = [
    { title: '규격 코드', dataIndex: 'spec_code' },
    {
      title: '구분',
      key: 'owner',
      render: (_, r) => (r.customer_code ? <Tag color="blue">협의 단가 · {r.customer_code}</Tag> : <Tag>일반 단가</Tag>),
    },
    { title: '적용 시작일', dataIndex: 'valid_from' },
    { title: '적용 종료일', dataIndex: 'valid_to', render: (v: string | null) => v ?? '-' },
    { title: 'kg당 자재원가', dataIndex: 'material_cost_per_kg', render: num },
    { title: 'kg당 가공비', dataIndex: 'processing_cost_per_kg', render: num },
    { title: 'kg당 조정', dataIndex: 'adjustment_per_kg', render: num },
  ]
  return (
    <Flex vertical gap={12}>
      <Typography.Text type="secondary">
        견적일자에 맞는 거래처의 협의 단가를 먼저 찾고, 없으면 일반 단가를 씁니다("협의 단가 없음"으로 표시).
      </Typography.Text>
      {canWrite && (
        <Form form={form} layout="inline" onFinish={(v) => create.mutate(v)}>
          <Form.Item name="spec_code" label="규격" rules={[{ required: true, message: '규격을 고르세요.' }]}>
            <SpecSelect label="단가의 규격" />
          </Form.Item>
          <Form.Item name="customer_code" label="거래처 코드(비우면 일반)">
            <Input style={{ width: 120 }} />
          </Form.Item>
          <Form.Item name="valid_from" label="적용 시작일" rules={[{ required: true, message: '날짜를 고르세요.' }]}>
            <DatePicker />
          </Form.Item>
          <Form.Item name="valid_to" label="종료일">
            <DatePicker />
          </Form.Item>
          <Form.Item name="material_cost_per_kg" label="자재원가" rules={[{ required: true, message: '값을 적어 주세요.' }]}>
            <InputNumber style={{ width: 110 }} min={0} />
          </Form.Item>
          <Form.Item name="processing_cost_per_kg" label="가공비" rules={[{ required: true, message: '값을 적어 주세요.' }]}>
            <InputNumber style={{ width: 110 }} min={0} />
          </Form.Item>
          <Form.Item name="adjustment_per_kg" label="조정">
            <InputNumber style={{ width: 100 }} />
          </Form.Item>
          <Button type="primary" htmlType="submit" icon={<PlusOutlined />} loading={create.isPending}>
            단가 등록
          </Button>
        </Form>
      )}
      {create.isError && <Alert type="error" showIcon title={errorMessage(create.error)} />}
      {canWrite && <RateImport onSaved={refresh} />}
      {rates.isError && <Alert type="error" showIcon title={errorMessage(rates.error)} />}
      <Table<WeightRate> rowKey="id" size="small" columns={columns} dataSource={rates.data?.items} loading={rates.isLoading} pagination={{ pageSize: 30 }} />
    </Flex>
  )
}

// ---------------------------------------------------------------- 개수 단가

interface UnitForm {
  item_code: string
  item_name: string
  valid_from: Dayjs
  material_cost_each: number
  processing_cost_each: number
}

function UnitPricesTab({ canWrite }: { canWrite: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const [form] = Form.useForm<UnitForm>()
  const prices = useQuery({
    queryKey: [...KEY, 'unit-prices'],
    queryFn: () => apiFetch<{ items: UnitPrice[] }>('/qte/unit-prices'),
    retry: false,
  })
  const create = useMutation({
    mutationFn: (v: UnitForm) =>
      apiFetch<UnitPrice>('/qte/unit-prices', {
        method: 'POST',
        body: {
          item_code: v.item_code,
          item_name: v.item_name,
          valid_from: day(v.valid_from),
          material_cost_each: String(v.material_cost_each),
          processing_cost_each: String(v.processing_cost_each),
        },
      }),
    onSuccess: () => {
      message.success('개수 단가를 등록했습니다.')
      form.resetFields()
      void queryClient.invalidateQueries({ queryKey: KEY })
    },
  })
  if (forbidden(prices.error)) return <Alert type="info" showIcon title={PRICE_HIDDEN} />
  const columns: TableColumnsType<UnitPrice> = [
    { title: '품목 코드', dataIndex: 'item_code' },
    { title: '품목 이름', dataIndex: 'item_name' },
    { title: '적용 시작일', dataIndex: 'valid_from' },
    { title: '개당 자재원가', dataIndex: 'material_cost_each', render: num },
    { title: '개당 가공비', dataIndex: 'processing_cost_each', render: num },
    { title: '개당 조정', dataIndex: 'adjustment_each', render: num },
  ]
  return (
    <Flex vertical gap={12}>
      <Typography.Text type="secondary">볼트 세트·부속처럼 개수로 세는 줄의 단가입니다.</Typography.Text>
      {canWrite && (
        <Form form={form} layout="inline" onFinish={(v) => create.mutate(v)}>
          <Form.Item name="item_code" label="품목 코드" rules={[{ required: true, message: '품목 코드를 적어 주세요.' }]}>
            <Input style={{ width: 140 }} maxLength={50} />
          </Form.Item>
          <Form.Item name="item_name" label="품목 이름" rules={[{ required: true, message: '품목 이름을 적어 주세요.' }]}>
            <Input style={{ width: 180 }} maxLength={100} />
          </Form.Item>
          <Form.Item name="valid_from" label="적용 시작일" rules={[{ required: true, message: '날짜를 고르세요.' }]}>
            <DatePicker />
          </Form.Item>
          <Form.Item name="material_cost_each" label="자재원가" rules={[{ required: true, message: '값을 적어 주세요.' }]}>
            <InputNumber style={{ width: 110 }} min={0} />
          </Form.Item>
          <Form.Item name="processing_cost_each" label="가공비" rules={[{ required: true, message: '값을 적어 주세요.' }]}>
            <InputNumber style={{ width: 110 }} min={0} />
          </Form.Item>
          <Button type="primary" htmlType="submit" icon={<PlusOutlined />} loading={create.isPending}>
            개수 단가 등록
          </Button>
        </Form>
      )}
      {create.isError && <Alert type="error" showIcon title={errorMessage(create.error)} />}
      {prices.isError && <Alert type="error" showIcon title={errorMessage(prices.error)} />}
      <Table<UnitPrice> rowKey="id" size="small" columns={columns} dataSource={prices.data?.items} loading={prices.isLoading} pagination={false} />
    </Flex>
  )
}

// ---------------------------------------------------------------- 거래처별 대응표

interface MappingForm {
  customer_code: string
  drawing_spec_code: string
  quote_spec_code: string
  note?: string
}

function MappingsTab({ canWrite }: { canWrite: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const [form] = Form.useForm<MappingForm>()
  const mappings = useQuery({
    queryKey: [...KEY, 'spec-mappings'],
    queryFn: () => apiFetch<{ items: SpecMapping[] }>('/qte/spec-mappings'),
  })
  const create = useMutation({
    mutationFn: (v: MappingForm) => apiFetch<SpecMapping>('/qte/spec-mappings', { method: 'POST', body: { ...v, note: v.note || null } }),
    onSuccess: () => {
      message.success('대응표 줄을 등록했습니다.')
      form.resetFields()
      void queryClient.invalidateQueries({ queryKey: ['qte'] })
    },
  })
  const columns: TableColumnsType<SpecMapping> = [
    { title: '거래처 코드', dataIndex: 'customer_code', render: (v: string | null) => v ?? <Tag color="red">거래처 없음(쓰지 않음)</Tag> },
    { title: '도면 규격', dataIndex: 'drawing_spec_code' },
    { title: '견적 규격', dataIndex: 'quote_spec_code' },
    { title: '근거', dataIndex: 'is_assumed', render: (v: boolean) => (v ? <Tag color="orange">가정</Tag> : <Tag color="green">확인됨</Tag>) },
    { title: '메모', dataIndex: 'note', render: (v: string | null) => v ?? '-' },
  ]
  return (
    <Flex vertical gap={12}>
      <Typography.Text type="secondary">
        도면에 적힌 규격과 견적에 쓰는 규격이 다른 거래처만 넣습니다. 대응표는 그 거래처의 현장에만 적용됩니다(다른 거래처에는 쓰지
        않습니다).
      </Typography.Text>
      {canWrite && (
        <Form form={form} layout="inline" onFinish={(v) => create.mutate(v)}>
          <Form.Item name="customer_code" label="거래처 코드" rules={[{ required: true, message: '거래처 코드를 적어 주세요.' }]}>
            <Input style={{ width: 120 }} />
          </Form.Item>
          <Form.Item name="drawing_spec_code" label="도면 규격" rules={[{ required: true, message: '규격을 고르세요.' }]}>
            <SpecSelect label="도면 규격" />
          </Form.Item>
          <Form.Item name="quote_spec_code" label="견적 규격" rules={[{ required: true, message: '규격을 고르세요.' }]}>
            <SpecSelect label="견적 규격" />
          </Form.Item>
          <Form.Item name="note" label="메모">
            <Input style={{ width: 200 }} maxLength={200} />
          </Form.Item>
          <Button type="primary" htmlType="submit" icon={<PlusOutlined />} loading={create.isPending}>
            대응표 줄 등록
          </Button>
        </Form>
      )}
      {create.isError && <Alert type="error" showIcon title={errorMessage(create.error)} />}
      {mappings.isError && <Alert type="error" showIcon title={errorMessage(mappings.error)} />}
      <Table<SpecMapping> rowKey="id" size="small" columns={columns} dataSource={mappings.data?.items} loading={mappings.isLoading} pagination={false} />
    </Flex>
  )
}

export function SiteMastersPanel({ canWrite }: { canWrite: boolean }) {
  return (
    <Tabs
      items={[
        { key: 'specs', label: '규격 · 단중', children: <SpecsTab canWrite={canWrite} /> },
        { key: 'rates', label: 'kg 단가(일반 · 거래처)', children: <RatesTab canWrite={canWrite} /> },
        { key: 'units', label: '개수 단가', children: <UnitPricesTab canWrite={canWrite} /> },
        { key: 'mappings', label: '거래처별 대응표', children: <MappingsTab canWrite={canWrite} /> },
        { key: 'terms', label: '거래처 단가 방식', children: <PriceTermsTab canWrite={canWrite} /> },
        { key: 'grades', label: '등급 단가', children: <GradeRatesTab canWrite={canWrite} /> },
        { key: 'thickness', label: '두께 바꾸기', children: <ThicknessRulesTab canWrite={canWrite} /> },
        { key: 'transport', label: '운반비 기준표', children: <TransportRatesTab canWrite={canWrite} /> },
      ]}
    />
  )
}
