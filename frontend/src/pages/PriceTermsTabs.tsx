// 견적 기준정보(QTE-03 화면의 "기준정보" 탭): 등급 단가 / 거래처의 단가 방식 / 두께 바꾸기 / 운반비 기준표.
// 저장은 같은 줄(예: 등급·종류·타공·시작일)이 있으면 값만 바꾸고 없으면 더한다. 금액은 권한이 있는 역할만 본다(서버가 403).
import { SaveOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, DatePicker, Flex, Form, Input, InputNumber, Select, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Dayjs } from 'dayjs'
import type { ReactNode } from 'react'
import { ApiError, apiFetch, errorMessage } from '../api/client'

const SHAPE = { square_tube: '각관', c_channel: '형강' } as const
const METHOD = { grade: '등급 단가', own: '거래처 전용 단가', negotiate: '견적할 때마다 협의' } as const

interface GradeRate {
  id: number
  grade: string | null
  customer_code: string | null
  shape: keyof typeof SHAPE
  is_punched: boolean
  valid_from: string
  price_per_kg: string
}
interface PriceTerm {
  id: number
  customer_code: string
  valid_from: string
  method: keyof typeof METHOD
  grade: string | null
}
interface ThicknessRule {
  id: number
  customer_code: string | null
  drawing_thickness: string
  quote_thickness: string
  is_active: boolean
}
interface TransportRate {
  id: number
  vehicle: string
  region: string
  valid_from: string
  amount: string
  is_active: boolean
}
type Values = Record<string, string | number | boolean | Dayjs | null | undefined>

const required = [{ required: true, message: '값을 적어 주세요.' }]
const won = (value: string) => Number(value).toLocaleString('ko-KR')
const active = (value: boolean) => (value ? <Tag color="green">씀</Tag> : <Tag>안 씀</Tag>)
const options = (labels: Record<string, string>) => Object.entries(labels).map(([value, label]) => ({ value, label }))

// 표 하나와 그 위의 입력 줄. 입력 칸만 탭마다 다르다
function MasterTab<Row extends { id: number }>(props: {
  path: string
  hint: string
  canWrite: boolean
  columns: TableColumnsType<Row>
  initial: Values
  toBody: (values: Values) => Record<string, unknown>
  children: ReactNode
}) {
  const { message } = App.useApp()
  const client = useQueryClient()
  const [form] = Form.useForm<Values>()
  const key = ['qte', 'site-masters', props.path]
  const rows = useQuery({ queryKey: key, queryFn: () => apiFetch<{ items: Row[] }>(`/qte/${props.path}`), retry: false })
  const save = useMutation({
    mutationFn: (values: Values) => apiFetch<Row>(`/qte/${props.path}`, { method: 'POST', body: props.toBody(values) }),
    onSuccess: () => {
      message.success('저장했습니다.')
      form.resetFields()
      void client.invalidateQueries({ queryKey: key })
    },
  })
  if (rows.error instanceof ApiError && rows.error.status === 403) {
    return <Alert type="info" showIcon title="단가는 금액 권한이 있는 역할에만 보입니다." />
  }
  return (
    <Flex vertical gap={12}>
      <Typography.Text type="secondary">{props.hint}</Typography.Text>
      {props.canWrite && (
        <Form form={form} layout="inline" style={{ rowGap: 8 }} initialValues={props.initial} onFinish={(values) => save.mutate(values)}>
          {props.children}
          <Button type="primary" htmlType="submit" icon={<SaveOutlined />} loading={save.isPending}>
            저장
          </Button>
        </Form>
      )}
      {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} />}
      {rows.isError && <Alert type="error" showIcon title={errorMessage(rows.error)} />}
      <Table<Row> rowKey="id" size="small" columns={props.columns} dataSource={rows.data?.items} loading={rows.isLoading} pagination={{ pageSize: 30, hideOnSinglePage: true }} />
    </Flex>
  )
}

const code = (value: Values[string]) => (typeof value === 'string' && value.trim() ? value.trim() : null)
const day = (value: Values[string]) => (value as Dayjs).format('YYYY-MM-DD')

const validFrom = (
  <Form.Item name="valid_from" label="적용 시작일" rules={required}>
    <DatePicker />
  </Form.Item>
)
const useOrNot = (
  <Form.Item name="is_active" label="사용">
    <Select style={{ width: 90 }} options={[{ value: true, label: '씀' }, { value: false, label: '안 씀' }]} />
  </Form.Item>
)

export function GradeRatesTab({ canWrite }: { canWrite: boolean }) {
  return (
    <MasterTab<GradeRate>
      path="grade-rates"
      hint="등급이나 거래처 가운데 하나만 적습니다. 단가가 바뀌면 새 적용 시작일로 넣으세요. 지난 견적에는 그때의 단가가 남습니다."
      canWrite={canWrite}
      initial={{ shape: 'c_channel', is_punched: true }}
      toBody={(v) => ({ ...v, grade: code(v.grade), customer_code: code(v.customer_code), valid_from: day(v.valid_from), price_per_kg: String(v.price_per_kg) })}
      columns={[
        { title: '등급 · 거래처', key: 'owner', render: (_, r) => (r.grade ? <Tag color="blue">{r.grade} 등급</Tag> : <Tag color="purple">{r.customer_code} 전용</Tag>) },
        { title: '종류', dataIndex: 'shape', render: (v: GradeRate['shape']) => SHAPE[v] },
        { title: '타공', dataIndex: 'is_punched', render: (v: boolean) => (v ? '타공' : '무타공') },
        { title: '적용 시작일', dataIndex: 'valid_from' },
        { title: 'kg당 단가(원)', dataIndex: 'price_per_kg', align: 'right', render: won },
      ]}
    >
      <Form.Item name="grade" label="등급">
        <Input style={{ width: 80 }} maxLength={20} />
      </Form.Item>
      <Form.Item name="customer_code" label="또는 거래처 코드">
        <Input style={{ width: 120 }} />
      </Form.Item>
      <Form.Item name="shape" label="종류">
        <Select style={{ width: 90 }} options={options(SHAPE)} />
      </Form.Item>
      <Form.Item name="is_punched" label="타공">
        <Select style={{ width: 90 }} options={[{ value: true, label: '타공' }, { value: false, label: '무타공' }]} />
      </Form.Item>
      {validFrom}
      <Form.Item name="price_per_kg" label="kg당 단가" rules={required}>
        <InputNumber style={{ width: 110 }} min={0.01} />
      </Form.Item>
    </MasterTab>
  )
}

export function PriceTermsTab({ canWrite }: { canWrite: boolean }) {
  return (
    <MasterTab<PriceTerm>
      path="price-terms"
      hint="거래처의 kg 단가를 무엇으로 정하는지 적습니다. 견적할 때마다 협의하는 거래처는 추천하지 않고 사람이 단가를 넣습니다."
      canWrite={canWrite}
      initial={{ method: 'grade' }}
      toBody={(v) => ({ ...v, customer_code: code(v.customer_code), grade: v.method === 'grade' ? code(v.grade) : null, valid_from: day(v.valid_from) })}
      columns={[
        { title: '거래처 코드', dataIndex: 'customer_code' },
        { title: '단가를 정하는 방식', dataIndex: 'method', render: (v: PriceTerm['method']) => METHOD[v] },
        { title: '등급', dataIndex: 'grade', render: (v: string | null) => v ?? '-' },
        { title: '적용 시작일', dataIndex: 'valid_from' },
      ]}
    >
      <Form.Item name="customer_code" label="거래처 코드" rules={required}>
        <Input style={{ width: 120 }} />
      </Form.Item>
      <Form.Item name="method" label="방식">
        <Select style={{ width: 180 }} options={options(METHOD)} />
      </Form.Item>
      <Form.Item noStyle shouldUpdate={(a: Values, b: Values) => a.method !== b.method}>
        {({ getFieldValue }) =>
          getFieldValue('method') === 'grade' ? (
            <Form.Item name="grade" label="등급" rules={required}>
              <Input style={{ width: 80 }} maxLength={20} />
            </Form.Item>
          ) : null
        }
      </Form.Item>
      {validFrom}
    </MasterTab>
  )
}

export function ThicknessRulesTab({ canWrite }: { canWrite: boolean }) {
  return (
    <MasterTab<ThicknessRule>
      path="thickness-rules"
      hint="도면 두께를 견적 두께로 바꿉니다. 거래처 코드를 비우면 모든 거래처에 쓰고, 거래처의 줄이 있으면 그것이 먼저입니다. 도면 두께 그대로 쓰는 거래처는 두 칸에 같은 값을 적으세요."
      canWrite={canWrite}
      initial={{ is_active: true }}
      toBody={(v) => ({ ...v, customer_code: code(v.customer_code), drawing_thickness: String(v.drawing_thickness), quote_thickness: String(v.quote_thickness) })}
      columns={[
        { title: '거래처', dataIndex: 'customer_code', render: (v: string | null) => v ?? <Tag>모든 거래처</Tag> },
        { title: '도면 두께(mm)', dataIndex: 'drawing_thickness', render: Number },
        { title: '견적 두께(mm)', dataIndex: 'quote_thickness', render: Number },
        { title: '사용', dataIndex: 'is_active', render: active },
      ]}
    >
      <Form.Item name="customer_code" label="거래처 코드(비우면 모두)">
        <Input style={{ width: 120 }} />
      </Form.Item>
      <Form.Item name="drawing_thickness" label="도면 두께" rules={required}>
        <InputNumber style={{ width: 90 }} min={0.1} step={0.1} />
      </Form.Item>
      <Form.Item name="quote_thickness" label="견적 두께" rules={required}>
        <InputNumber style={{ width: 90 }} min={0.1} step={0.1} />
      </Form.Item>
      {useOrNot}
    </MasterTab>
  )
}

export function TransportRatesTab({ canWrite }: { canWrite: boolean }) {
  return (
    <MasterTab<TransportRate>
      path="transport-rates"
      hint="차종과 지역마다 한 번 가는 금액입니다. 견적 작성 화면의 운반 묶음에서 골라 넣습니다."
      canWrite={canWrite}
      initial={{ is_active: true }}
      toBody={(v) => ({ ...v, valid_from: day(v.valid_from), amount: String(v.amount) })}
      columns={[
        { title: '차종', dataIndex: 'vehicle' },
        { title: '지역', dataIndex: 'region' },
        { title: '적용 시작일', dataIndex: 'valid_from' },
        { title: '금액(원)', dataIndex: 'amount', align: 'right', render: won },
        { title: '사용', dataIndex: 'is_active', render: active },
      ]}
    >
      <Form.Item name="vehicle" label="차종" rules={required}>
        <Input style={{ width: 120 }} maxLength={50} />
      </Form.Item>
      <Form.Item name="region" label="지역" rules={required}>
        <Input style={{ width: 120 }} maxLength={50} />
      </Form.Item>
      {validFrom}
      <Form.Item name="amount" label="금액" rules={required}>
        <InputNumber style={{ width: 130 }} min={0} />
      </Form.Item>
      {useOrNot}
    </MasterTab>
  )
}
