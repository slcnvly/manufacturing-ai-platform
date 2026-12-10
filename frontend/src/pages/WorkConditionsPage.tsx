// PRC-03 작업조건관리: 공정별 표준 작업 조건의 등록·수정·삭제와 실제 값(공정 실적, 설비 수집) 비교.
// 공정 목록과 "실제 값 출처" 목록은 서버에서 받는다. 차이 기준 비율은 시스템 설정의 값이다.
import { DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Flex, Form, Input, Modal, Popconfirm, Select, Statistic, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { WorkCondition, WorkConditionList, WorkConditionOutlier } from '../api/types'
import { useMe } from '../auth/context'
import { word } from '../auth/companyWords'
import { DataSourceTag } from '../components/DataSourceTag'
import { SyntheticNote } from '../components/SyntheticNote'

const DECIMAL = /^\d+(\.\d{1,4})?$/
const NEEDS_EQUIPMENT = ['job_seconds', 'job_count']

interface ConditionForm {
  process_code: string
  model_code?: string
  item_name: string
  basis: string
  equipment_code?: string
  standard_value: string
  unit?: string
  note?: string
}

function blankToNull(value: string | undefined): string | null {
  const trimmed = value?.trim() ?? ''
  return trimmed === '' ? null : trimmed
}

function payloadOf(values: ConditionForm) {
  return {
    process_code: values.process_code,
    model_code: values.model_code?.trim() ?? '',
    item_name: values.item_name,
    basis: values.basis,
    equipment_code: NEEDS_EQUIPMENT.includes(values.basis) ? blankToNull(values.equipment_code) : null,
    standard_value: values.standard_value,
    unit: values.basis === 'none' ? blankToNull(values.unit) : null,
    note: blankToNull(values.note),
  }
}

function signed(value: string): string {
  return value.startsWith('-') ? `${value}%` : `+${value}%`
}

function ActualCell({ row }: { row: WorkCondition }) {
  const c = row.comparison
  if (c === null) return <Typography.Text type="secondary">견주지 않음(표준만)</Typography.Text>
  if (c.count === 0 || c.average === null || c.deviation_percent === null) {
    return <Typography.Text type="secondary">실제 값 없음{c.excluded_count > 0 ? ` (견주지 못한 건 ${c.excluded_count})` : ''}</Typography.Text>
  }
  return (
    <Flex gap={6} align="center" wrap>
      <span>{`평균 ${c.average} ${row.unit ?? ''}`}</span>
      <Tag color={c.over_threshold ? 'red' : 'green'}>{signed(c.deviation_percent)}</Tag>
      <Typography.Text type="secondary">{`${c.count}건`}</Typography.Text>
    </Flex>
  )
}

const OUTLIER_COLUMNS: TableColumnsType<WorkConditionOutlier> = [
  { title: '수주번호 / 설비 작업 번호', dataIndex: 'reference' },
  { title: '실제 값', dataIndex: 'actual', align: 'right' },
  { title: '표준 대비', align: 'right', render: (_, r) => signed(r.deviation_percent) },
  { title: '끝난 시각', render: (_, r) => (r.ended_at === null ? '-' : new Date(r.ended_at).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })) },
]

export function WorkConditionsPage() {
  const me = useMe()
  const canWrite = me.permissions.PRC === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [process, setProcess] = useState<string | undefined>(undefined)
  // null = 닫힘, 'new' = 등록, 그 밖 = 수정할 조건
  const [editing, setEditing] = useState<WorkCondition | 'new' | null>(null)
  const [form] = Form.useForm<ConditionForm>()
  const basis = Form.useWatch('basis', form)

  const list = useQuery({
    queryKey: ['prc', 'work-conditions', process],
    queryFn: () => apiFetch<WorkConditionList>('/prc/work-conditions', { query: process ? { process_code: process } : {} }),
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['prc', 'work-conditions'] })
  const save = useMutation({
    mutationFn: (values: ConditionForm) =>
      editing === 'new' || editing === null
        ? apiFetch<WorkCondition>('/prc/work-conditions', { method: 'POST', body: payloadOf(values) })
        : apiFetch<WorkCondition>(`/prc/work-conditions/${editing.id}`, { method: 'PATCH', body: payloadOf(values) }),
    onSuccess: (row) => {
      message.success(`저장했습니다. ${row.process_name} · ${row.item_name}`)
      setEditing(null)
      void refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (row: WorkCondition) => apiFetch<void>(`/prc/work-conditions/${row.id}`, { method: 'DELETE' }),
    onSuccess: (_, row) => {
      message.success(`삭제했습니다. ${row.process_name} · ${row.item_name}`)
      void refresh()
    },
    onError: (error) => message.error(errorMessage(error)),
  })

  const data = list.data
  const columns: TableColumnsType<WorkCondition> = [
    { title: '공정', render: (_, r) => (r.process_known ? r.process_name : <Tag color="red">{r.process_name}</Tag>) },
    { title: word('product_model'), render: (_, r) => (r.model_code === '' ? <Tag color="blue">공통</Tag> : r.model_code) },
    { title: '조건', dataIndex: 'item_name' },
    { title: '표준', align: 'right', render: (_, r) => `${r.standard_value} ${r.unit ?? ''}` },
    { title: '실제 값 출처', render: (_, r) => `${r.basis_label}${r.equipment_code ? ` (${r.equipment_code})` : ''}` },
    { title: '실제 값과 차이', render: (_, r) => <ActualCell row={r} /> },
    {
      title: '차이 큰 건',
      align: 'right',
      render: (_, r) =>
        r.comparison === null || r.comparison.count === 0 ? '-' : r.comparison.outlier_count > 0 ? <Tag color="orange">{r.comparison.outlier_count}건</Tag> : '없음',
    },
    { title: '출처', render: (_, r) => <DataSourceTag source={r.data_source} /> },
    ...(canWrite
      ? [
          {
            title: '',
            render: (_: unknown, r: WorkCondition) => (
              <Flex gap={4}>
                <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
                  수정
                </Button>
                <Popconfirm title="이 조건을 삭제할까요?" okText="삭제" cancelText="취소" onConfirm={() => remove.mutate(r)}>
                  <Button size="small" danger icon={<DeleteOutlined />}>
                    삭제
                  </Button>
                </Popconfirm>
              </Flex>
            ),
          },
        ]
      : []),
  ]
  const initial: Partial<ConditionForm> =
    editing === null || editing === 'new'
      ? { process_code: process, basis: 'process_hours' }
      : {
          process_code: editing.process_code,
          model_code: editing.model_code,
          item_name: editing.item_name,
          basis: editing.basis,
          equipment_code: editing.equipment_code ?? undefined,
          standard_value: editing.standard_value,
          unit: editing.basis === 'none' ? (editing.unit ?? undefined) : undefined,
          note: editing.note ?? undefined,
        }

  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        작업조건관리
      </Typography.Title>
      {data?.data_kind === 'synthetic' && (
        <SyntheticNote text="이 환경의 작업 조건과 실제 값은 가상 데이터입니다." />
      )}
      <Typography.Text type="secondary">
        [가정] 조건마다 표준값과 "실제 값을 어디서 가져올지"를 정합니다. 차이(%) = (실제 − 표준) ÷ 표준. 차이가 기준 비율
        {data ? ` ${data.threshold_percent}%` : ''}를 넘으면 빨간색으로 표시합니다(기준은 시스템 설정에서 바꿉니다). 시각이 빠진 공정 실적과 끝나지
        않은 설비 작업은 평균에 넣지 않습니다. 출력·속도 같은 가공 조건은 표준만 적어 둡니다(수집하지 않는 값).
      </Typography.Text>
      <Flex gap={16} wrap align="center">
        {data && (
          <Card size="small">
            <Flex gap={32}>
              <Statistic title="등록된 조건" value={data.items.length} suffix="개" />
              <Statistic title="평균이 기준을 넘는 조건" value={data.over_threshold_count} suffix="개" />
              <Statistic title="차이 기준" value={`${data.threshold_percent}%`} />
            </Flex>
          </Card>
        )}
        <Select
          allowClear
          placeholder="공정 전체"
          style={{ minWidth: 200 }}
          value={process}
          onChange={(value) => setProcess(value)}
          options={(data?.processes ?? []).map((p) => ({ value: p.code, label: `${p.name} (${p.condition_count})` }))}
        />
        {canWrite && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing('new')}>
            조건 등록
          </Button>
        )}
      </Flex>
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      <Table<WorkCondition>
        rowKey="id"
        size="small"
        loading={list.isFetching}
        dataSource={data?.items}
        columns={columns}
        scroll={{ x: 'max-content' }}
        pagination={false}
        locale={{ emptyText: '등록된 작업 조건이 없습니다.' }}
        expandable={{
          rowExpandable: (r) => (r.comparison?.outlier_count ?? 0) > 0,
          expandedRowRender: (r) => (
            <Table<WorkConditionOutlier>
              rowKey="reference"
              size="small"
              pagination={false}
              dataSource={r.comparison?.outliers ?? []}
              columns={OUTLIER_COLUMNS}
              title={() => `표준과 차이가 큰 건(차이 큰 순, 최대 10건) — 표준 ${r.standard_value} ${r.unit ?? ''}`}
            />
          ),
        }}
      />
      <Modal
        open={editing !== null}
        title={editing === 'new' ? '작업 조건 등록' : '작업 조건 수정'}
        footer={null}
        onCancel={() => setEditing(null)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
        <Form<ConditionForm> form={form} preserve={false} layout="vertical" initialValues={initial} onFinish={(values) => save.mutate(values)}>
          <Form.Item label="공정" name="process_code" rules={[{ required: true }]}>
            <Select options={(data?.processes ?? []).map((p) => ({ value: p.code, label: p.name }))} />
          </Form.Item>
          <Form.Item label={word('product_model')} name="model_code" extra="비워 두면 모든 제품에 공통인 조건입니다." rules={[{ max: 50 }]}>
            <Input autoComplete="off" placeholder="공통" />
          </Form.Item>
          <Form.Item label="조건 이름" name="item_name" rules={[{ required: true, whitespace: true, max: 100 }]}>
            <Input autoComplete="off" placeholder="예: 표준 소요 시간" />
          </Form.Item>
          <Form.Item label="실제 값 출처" name="basis" rules={[{ required: true }]}>
            <Select options={(data?.basis_options ?? []).map((o) => ({ value: o.value, label: o.label }))} />
          </Form.Item>
          {NEEDS_EQUIPMENT.includes(basis) && (
            <Form.Item label="설비 코드" name="equipment_code" rules={[{ required: true, whitespace: true, max: 64 }]}>
              <Input autoComplete="off" />
            </Form.Item>
          )}
          <Form.Item
            label="표준값"
            name="standard_value"
            extra={basis === 'process_hours' ? '단위: 시간' : basis === 'job_seconds' ? '단위: 초' : basis === 'job_count' ? '단위: 개' : undefined}
            rules={[{ required: true }, { pattern: DECIMAL, message: '0보다 큰 숫자(소수 4자리까지)를 입력하세요.' }]}
          >
            <Input inputMode="decimal" autoComplete="off" />
          </Form.Item>
          {basis === 'none' && (
            <Form.Item label="단위" name="unit" rules={[{ max: 20 }]}>
              <Input autoComplete="off" placeholder="예: kW, mm/min" />
            </Form.Item>
          )}
          <Form.Item label="메모" name="note" rules={[{ max: 200 }]}>
            <Input autoComplete="off" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            저장
          </Button>
        </Form>
      </Modal>
    </Flex>
  )
}
