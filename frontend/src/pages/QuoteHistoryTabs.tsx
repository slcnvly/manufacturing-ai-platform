// QTE-05 ML분석의 두 탭: "견적 이력"(도면 연결·최종 판·수주 여부·실제 원가를 보고 고친다)과
// "시스템 계산 vs 최종 견적"(최종 판·수주 표시가 있는 건만 정확도를 집계한다).
// 금액은 서버가 금액 열람 권한 역할에게만 보낸다. 오차율은 금액이 아니라 모두 본다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Flex, Form, Input, InputNumber, Modal, Select, Statistic, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { QuoteAccuracy, QuoteAccuracyRow, QuoteHistoryItem, QuoteHistoryPage } from '../api/types'

const HISTORY_KEY = ['qte', 'quote-history']
const ACCURACY_KEY = ['qte', 'quote-accuracy']
const PAGE_SIZE = 20
const COMPARE_LABELS: Record<string, string> = {
  no_drawing: '이어진 도면이 시스템에 없음',
  no_calculation: '도면의 원가 계산이 없거나 불완전함',
  multiple: '원가 계산이 있는 도면이 여러 개',
  zero_amount: '견적 금액이 0',
}

type Flag = 'yes' | 'no' | 'unknown'

interface FormValues {
  is_final: Flag
  is_ordered: Flag
  drawings: string
  actual_material_cost: string | null
  actual_outsourcing_cost: string | null
  actual_labor_cost: string | null
  actual_cost: string | null
}

function won(value: string | null): string {
  return value === null ? '-' : `${Number(value).toLocaleString('ko-KR')}원`
}

function toFlag(value: boolean | null): Flag {
  return value === null ? 'unknown' : value ? 'yes' : 'no'
}

function fromFlag(value: Flag): boolean | null {
  return value === 'unknown' ? null : value === 'yes'
}

function flagTag(value: boolean | null, yes: string) {
  if (value === null) return <Tag>모름</Tag>
  return value ? <Tag color="green">{yes}</Tag> : <Tag color="default">아님</Tag>
}

const FLAG_OPTIONS = [
  { value: 'yes', label: '예' },
  { value: 'no', label: '아니요' },
  { value: 'unknown', label: '모름' },
]

export function QuoteHistoryTab() {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const [page, setPage] = useState(1)
  const [scope, setScope] = useState<'all' | 'answers'>('all')
  const [editing, setEditing] = useState<QuoteHistoryItem | null>(null)
  const [form] = Form.useForm<FormValues>()
  const list = useQuery({
    queryKey: [...HISTORY_KEY, scope, page],
    queryFn: () => apiFetch<QuoteHistoryPage>(`/qte/quote-history?scope=${scope}&page=${page}&page_size=${PAGE_SIZE}`),
  })
  const visible = list.data?.prices_visible === true
  const canEdit = list.data?.can_edit === true
  const save = useMutation({
    mutationFn: (v: FormValues) => {
      const text = (value: string | number | null | undefined) => (value === null || value === undefined || value === '' ? null : String(value))
      const names = v.drawings
        .split('\n')
        .map((line) => line.trim())
        .filter(Boolean)
      // 금액 칸은 금액 열람 권한이 있을 때만 보낸다(없으면 서버가 금액을 그대로 둔다).
      // 세 칸을 모두 적었으면 합계는 서버가 더한다: 합계 칸에 남아 있던 값은 보내지 않는다
      const parts = [text(v.actual_material_cost), text(v.actual_outsourcing_cost), text(v.actual_labor_cost)]
      const costs = visible
        ? {
            actual_material_cost: parts[0],
            actual_outsourcing_cost: parts[1],
            actual_labor_cost: parts[2],
            actual_cost: parts.every((p) => p !== null) ? null : text(v.actual_cost),
          }
        : {}
      return apiFetch<QuoteHistoryItem>(`/qte/quote-history/${editing?.id}`, {
        method: 'PUT',
        body: { is_final: fromFlag(v.is_final), is_ordered: fromFlag(v.is_ordered), drawing_file_names: names, ...costs },
      })
    },
    onSuccess: (saved) => {
      void queryClient.invalidateQueries({ queryKey: HISTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: ACCURACY_KEY })
      message.success(`${saved.quote_no} 견적 이력을 저장했습니다.`)
      setEditing(null)
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  const open = (row: QuoteHistoryItem) => {
    setEditing(row)
    form.resetFields()
    const parts = [row.actual_material_cost, row.actual_outsourcing_cost, row.actual_labor_cost]
    form.setFieldsValue({
      is_final: toFlag(row.is_final),
      is_ordered: toFlag(row.is_ordered),
      drawings: row.drawings.map((d) => d.file_name).join('\n'),
      actual_material_cost: row.actual_material_cost,
      actual_outsourcing_cost: row.actual_outsourcing_cost,
      actual_labor_cost: row.actual_labor_cost,
      // 내역이 다 있으면 합계는 서버가 더한다(칸을 비워 둔다)
      actual_cost: parts.every((p) => p !== null) ? null : row.actual_cost,
    })
  }
  const columns: TableColumnsType<QuoteHistoryItem> = [
    { title: '견적일', dataIndex: 'quote_date', width: 110 },
    { title: '견적 번호', dataIndex: 'quote_no', width: 170 },
    { title: '고객', dataIndex: 'customer_name', width: 140, render: (v: string | null) => v ?? '-' },
    { title: '제품', dataIndex: 'model_name', width: 160, render: (v: string | null) => v ?? '-' },
    { title: '최종 판', key: 'final', width: 80, render: (_, r) => flagTag(r.is_final, '최종') },
    { title: '수주', key: 'ordered', width: 80, render: (_, r) => flagTag(r.is_ordered, '수주') },
    {
      title: '이어진 도면',
      key: 'drawings',
      render: (_, r) =>
        r.drawings.length === 0 ? (
          <Typography.Text type="secondary">없음</Typography.Text>
        ) : (
          <Flex vertical gap={2}>
            {r.drawings.map((d) => (
              <span key={d.file_name}>
                {d.file_name} {d.cad_file_id === null ? <Tag>이름만</Tag> : <Tag color="blue">시스템에 있음</Tag>}
              </span>
            ))}
          </Flex>
        ),
    },
    ...(visible
      ? [
          { title: '견적 금액', key: 'amount', width: 130, align: 'right' as const, render: (_: unknown, r: QuoteHistoryItem) => won(r.quote_amount) },
          { title: '자재비', key: 'material', width: 120, align: 'right' as const, render: (_: unknown, r: QuoteHistoryItem) => won(r.actual_material_cost) },
          { title: '외주비', key: 'outsourcing', width: 120, align: 'right' as const, render: (_: unknown, r: QuoteHistoryItem) => won(r.actual_outsourcing_cost) },
          { title: '인건비', key: 'labor', width: 120, align: 'right' as const, render: (_: unknown, r: QuoteHistoryItem) => won(r.actual_labor_cost) },
          { title: '실제 원가 합계', key: 'actual', width: 130, align: 'right' as const, render: (_: unknown, r: QuoteHistoryItem) => won(r.actual_cost) },
        ]
      : [{ title: '실제 원가', key: 'has', width: 100, render: (_: unknown, r: QuoteHistoryItem) => (r.has_actual_cost ? '있음' : '없음') }]),
    ...(canEdit
      ? [
          {
            title: '',
            key: 'edit',
            width: 70,
            render: (_: unknown, r: QuoteHistoryItem) => (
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
        과거 견적마다 이어진 도면 파일, 최종 판·수주 여부, 실제 원가(자재비·외주비·인건비)를 적습니다. 최종 판 또는 수주 표시가 있는 견적의 금액이 견적 금액 예측의
        정답입니다. 견적 번호·견적일·견적 금액은 데이터통합관리의 양식 업로드로 넣습니다.
      </Typography.Text>
      {list.data?.items.some((r) => r.data_source === 'synthetic') && <Alert type="info" showIcon title="가상 데이터: 지어낸 견적 이력입니다." />}
      {list.data && !visible && <Alert type="info" showIcon title="금액은 권한이 있는 역할에만 보입니다." />}
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      <Select
        style={{ width: 260 }}
        value={scope}
        onChange={(value) => {
          setScope(value)
          setPage(1)
        }}
        options={[
          { value: 'all', label: '모든 견적' },
          { value: 'answers', label: '최종 판 또는 수주 표시가 있는 견적만' },
        ]}
        aria-label="견적 이력 범위"
      />
      <Table<QuoteHistoryItem>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={list.data?.items ?? []}
        loading={list.isLoading}
        pagination={{ current: page, pageSize: PAGE_SIZE, total: list.data?.total ?? 0, showSizeChanger: false, onChange: setPage }}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: '견적 이력이 없습니다.' }}
      />
      <Modal
        title={editing ? `견적 이력 고치기 — ${editing.quote_no}` : ''}
        open={editing !== null}
        onCancel={() => setEditing(null)}
        onOk={() => form.submit()}
        okText="저장"
        cancelText="취소"
        confirmLoading={save.isPending}
        destroyOnHidden
      >
        <Form form={form} layout="vertical" onFinish={(v) => save.mutate(v)}>
          <Flex gap={12}>
            <Form.Item name="is_final" label="최종 견적입니까" style={{ flex: 1 }}>
              <Select options={FLAG_OPTIONS} />
            </Form.Item>
            <Form.Item name="is_ordered" label="수주했습니까" style={{ flex: 1 }}>
              <Select options={FLAG_OPTIONS} />
            </Form.Item>
          </Flex>
          <Form.Item name="drawings" label="이어진 도면 파일 이름(한 줄에 하나)" extra="같은 이름의 도면이 시스템에 올라와 있으면 그 도면에 이어집니다.">
            <Input.TextArea rows={4} placeholder="예: VD-0001-조립도.dwg" />
          </Form.Item>
          {visible ? (
            <>
              <Flex gap={12}>
                <Form.Item name="actual_material_cost" label="자재비(원)">
                  <InputNumber<string> stringMode min="0" style={{ width: 140 }} />
                </Form.Item>
                <Form.Item name="actual_outsourcing_cost" label="외주비(원)">
                  <InputNumber<string> stringMode min="0" style={{ width: 140 }} />
                </Form.Item>
                <Form.Item name="actual_labor_cost" label="인건비(원)">
                  <InputNumber<string> stringMode min="0" style={{ width: 140 }} />
                </Form.Item>
              </Flex>
              <Form.Item name="actual_cost" label="합계만 알 때의 합계(원)" extra="세 칸을 모두 적으면 합계는 그 합으로 저장됩니다(이 칸의 값은 쓰지 않습니다).">
                <InputNumber<string> stringMode min="0" style={{ width: 200 }} />
              </Form.Item>
            </>
          ) : (
            <Alert type="info" showIcon title="실제 원가는 금액 열람 권한이 있는 역할만 고칩니다." />
          )}
        </Form>
      </Modal>
    </Flex>
  )
}

export function QuoteAccuracyTab() {
  const accuracy = useQuery({ queryKey: ACCURACY_KEY, queryFn: () => apiFetch<QuoteAccuracy>('/qte/quote-accuracy') })
  const data = accuracy.data
  const visible = data?.prices_visible === true
  const rate = (value: string | null) => (value === null ? '값 없음' : `${value}%`)
  const columns: TableColumnsType<QuoteAccuracyRow> = [
    { title: '견적일', dataIndex: 'quote_date', width: 110 },
    { title: '견적 번호', dataIndex: 'quote_no', width: 170 },
    {
      title: '표시',
      key: 'mark',
      width: 130,
      render: (_, r) => (
        <>
          {r.is_final && <Tag color="green">최종</Tag>}
          {r.is_ordered && <Tag color="green">수주</Tag>}
        </>
      ),
    },
    { title: '계산에 쓴 도면', dataIndex: 'drawing_file_name', render: (v: string | null) => v ?? '-' },
    ...(visible
      ? [
          { title: '시스템 계산', key: 'system', width: 140, align: 'right' as const, render: (_: unknown, r: QuoteAccuracyRow) => won(r.system_amount) },
          { title: '최종 견적', key: 'quote', width: 140, align: 'right' as const, render: (_: unknown, r: QuoteAccuracyRow) => won(r.quote_amount) },
        ]
      : []),
    {
      title: '오차율',
      key: 'error',
      width: 100,
      align: 'right',
      render: (_, r) => (r.error_percent === null ? '-' : `${r.error_percent.startsWith('-') ? '' : '+'}${r.error_percent}%`),
    },
    { title: '상태', key: 'status', width: 240, render: (_, r) => (r.status === 'compared' ? <Tag color="blue">비교함</Tag> : <Tag color="orange">{r.status_label}</Tag>) },
  ]
  return (
    <Flex vertical gap={12}>
      <Typography.Text type="secondary">
        최종 판 또는 수주 표시가 있는 견적만 집계합니다. 시스템 계산 = 이어진 도면의 가장 최근 원가 계산 합계(완전한 계산만). 오차율 = (시스템 계산 − 최종 견적) ÷ 최종
        견적. 비교하지 못한 건은 0으로 치지 않고 사유별로 셉니다.
      </Typography.Text>
      {data?.data_kind === 'synthetic' && <Alert type="warning" showIcon title="가상 데이터 — 실제 정확도 아님" description="지어낸 견적 이력과 가상 도면의 계산을 견준 값입니다." />}
      {data && !visible && <Alert type="info" showIcon title="금액은 권한이 있는 역할에만 보입니다." description="오차율은 금액이 아니므로 표시합니다." />}
      {accuracy.isError && <Alert type="error" showIcon title={errorMessage(accuracy.error)} />}
      {data && (
        <Card size="small" title="정확도(최종 판·수주 표시 건)">
          <Flex gap={32} wrap>
            <Statistic title="평균 오차율" value={rate(data.summary.mean_abs_error_percent)} />
            <Statistic title="±5% 안에 든 비율" value={rate(data.summary.within_5_percent)} />
            <Statistic title="±10% 안에 든 비율" value={rate(data.summary.within_10_percent)} />
            <Statistic title="비교한 건" value={data.summary.compared_count} suffix={`/ ${data.summary.answer_count}건`} />
            <Statistic title="표시가 없어 뺀 견적" value={data.summary.unmarked_count} suffix="건" />
          </Flex>
          {Object.keys(data.summary.excluded).length > 0 && (
            <Typography.Paragraph type="secondary" style={{ margin: '8px 0 0' }}>
              비교하지 못한 건:{' '}
              {Object.entries(data.summary.excluded)
                .map(([code, count]) => `${COMPARE_LABELS[code] ?? code} ${count}건`)
                .join(', ')}
            </Typography.Paragraph>
          )}
        </Card>
      )}
      <Table<QuoteAccuracyRow>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={data?.items ?? []}
        loading={accuracy.isLoading}
        pagination={{ pageSize: PAGE_SIZE, showSizeChanger: false }}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: '최종 판 또는 수주 표시가 있는 견적이 없습니다.' }}
      />
    </Flex>
  )
}
