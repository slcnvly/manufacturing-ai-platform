// MST-01 품질기준 관리: 검사 종류 × 제품 모델 × 검사 항목별 품질·검사 기준의 등록·수정·삭제·조회.
// 검사 종류 목록은 서버(회사 설정)에서 받는다. 이 기준으로 검사 결과를 자동 판정하지는 않는다.
import { DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Flex, Form, Input, Modal, Popconfirm, Select, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { QualityStandard, QualityStandardList } from '../api/types'
import { useMe } from '../auth/context'
import { word } from '../auth/companyWords'
import { DataSourceTag } from '../components/DataSourceTag'
import { SyntheticNote } from '../components/SyntheticNote'

const DECIMAL = /^-?\d+(\.\d{1,4})?$/

interface StandardForm {
  inspection_type: string
  model_code?: string
  item_name: string
  criterion: string
  method?: string
  lower_limit?: string
  upper_limit?: string
  unit?: string
}

function blankToNull(value: string | undefined): string | null {
  const trimmed = value?.trim() ?? ''
  return trimmed === '' ? null : trimmed
}

function payloadOf(values: StandardForm) {
  return {
    inspection_type: values.inspection_type,
    model_code: values.model_code?.trim() ?? '',
    item_name: values.item_name,
    criterion: values.criterion,
    method: blankToNull(values.method),
    lower_limit: blankToNull(values.lower_limit),
    upper_limit: blankToNull(values.upper_limit),
    unit: blankToNull(values.unit),
  }
}

function limitText(row: QualityStandard): string {
  const unit = row.unit ? ` ${row.unit}` : ''
  if (row.lower_limit !== null && row.upper_limit !== null) return `${row.lower_limit} ~ ${row.upper_limit}${unit}`
  if (row.lower_limit !== null) return `${row.lower_limit}${unit} 이상`
  if (row.upper_limit !== null) return `${row.upper_limit}${unit} 이하`
  return '-'
}

export function QualityStandardsPage() {
  const me = useMe()
  const canWrite = me.permissions.MST === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [type, setType] = useState<string | undefined>(undefined)
  const [model, setModel] = useState('')
  const [keyword, setKeyword] = useState('')
  // null = 닫힘, 'new' = 등록, 그 밖 = 수정할 기준
  const [editing, setEditing] = useState<QualityStandard | 'new' | null>(null)

  const list = useQuery({
    queryKey: ['mst', 'quality-standards', type, model, keyword],
    queryFn: () =>
      apiFetch<QualityStandardList>('/mst/quality-standards', {
        query: {
          ...(type ? { inspection_type: type } : {}),
          ...(model ? { model_code: model } : {}),
          ...(keyword ? { q: keyword } : {}),
        },
      }),
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['mst', 'quality-standards'] })
  const save = useMutation({
    mutationFn: (values: StandardForm) =>
      editing === 'new' || editing === null
        ? apiFetch<QualityStandard>('/mst/quality-standards', { method: 'POST', body: payloadOf(values) })
        : apiFetch<QualityStandard>(`/mst/quality-standards/${editing.id}`, { method: 'PATCH', body: payloadOf(values) }),
    onSuccess: (row) => {
      message.success(`저장했습니다. ${row.inspection_name} · ${row.item_name}`)
      setEditing(null)
      void refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (row: QualityStandard) => apiFetch<void>(`/mst/quality-standards/${row.id}`, { method: 'DELETE' }),
    onSuccess: (_, row) => {
      message.success(`삭제했습니다. ${row.inspection_name} · ${row.item_name}`)
      void refresh()
    },
    onError: (error) => message.error(errorMessage(error)),
  })

  const data = list.data
  const types = data?.inspection_types ?? []
  const columns: TableColumnsType<QualityStandard> = [
    {
      title: '검사 종류',
      render: (_, r) => (
        <Flex gap={4} align="center">
          {r.inspection_name}
          {r.target === 'material_lot' ? <Tag>원자재</Tag> : r.target === 'production_order' ? <Tag>{word('production_order')}</Tag> : <Tag color="red">없는 종류</Tag>}
        </Flex>
      ),
    },
    { title: word('product_model'), render: (_, r) => (r.model_code === '' ? <Tag color="blue">공통</Tag> : r.model_code) },
    { title: '검사 항목', dataIndex: 'item_name' },
    { title: '판정 기준', dataIndex: 'criterion' },
    { title: '허용 범위', render: (_, r) => limitText(r) },
    { title: '검사 방법', render: (_, r) => r.method ?? '-' },
    { title: '출처', render: (_, r) => <DataSourceTag source={r.data_source} /> },
    ...(canWrite
      ? [
          {
            title: '',
            render: (_: unknown, r: QualityStandard) => (
              <Flex gap={4}>
                <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
                  수정
                </Button>
                <Popconfirm
                  title="이 기준을 삭제할까요?"
                  description="삭제한 내용은 로그 관리에 남습니다."
                  okText="삭제"
                  cancelText="취소"
                  onConfirm={() => remove.mutate(r)}
                >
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
  const initial: Partial<StandardForm> =
    editing === null || editing === 'new'
      ? { inspection_type: type }
      : {
          inspection_type: editing.inspection_type,
          model_code: editing.model_code,
          item_name: editing.item_name,
          criterion: editing.criterion,
          method: editing.method ?? undefined,
          lower_limit: editing.lower_limit ?? undefined,
          upper_limit: editing.upper_limit ?? undefined,
          unit: editing.unit ?? undefined,
        }

  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        품질기준 관리
      </Typography.Title>
      {data?.data_kind === 'synthetic' && (
        <SyntheticNote text="이 환경의 품질기준은 가상 데이터이며 실제 검사 기준이 아닙니다." />
      )}
      <Typography.Text type="secondary">
        [가정] 기준 1줄 = 검사 종류 × {word('product_model')} × 검사 항목. {word('product_model')}을 비우면 모든 제품에 공통인 기준입니다. 이 기준으로 검사 결과를 자동
        판정하지는 않습니다(검사결과관리에서 사람이 합격·불합격을 넣습니다).
      </Typography.Text>
      <Flex gap={8} wrap align="center">
        <Select
          allowClear
          placeholder="검사 종류 전체"
          style={{ minWidth: 200 }}
          value={type}
          onChange={(value) => setType(value)}
          options={types.map((t) => ({ value: t.code, label: `${t.name} (${t.standard_count})` }))}
        />
        <Input.Search allowClear placeholder={`${word('product_model')}(그 모델과 공통 기준)`} style={{ width: 260 }} onSearch={(value) => setModel(value.trim())} />
        <Input.Search allowClear placeholder="검사 항목·기준 문구 검색" style={{ width: 260 }} onSearch={(value) => setKeyword(value.trim())} />
        {canWrite && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing('new')}>
            기준 등록
          </Button>
        )}
      </Flex>
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      <Table<QualityStandard>
        rowKey="id"
        size="small"
        loading={list.isFetching}
        dataSource={data?.items}
        columns={columns}
        scroll={{ x: 'max-content' }}
        pagination={{ pageSize: 20, showSizeChanger: false, showTotal: (total) => `총 ${total}건` }}
        locale={{ emptyText: '등록된 품질기준이 없습니다.' }}
      />
      {data?.truncated && (
        <Typography.Text type="secondary">조건에 맞는 {data.total}건 중 앞의 {data.items.length}건만 보여 줍니다. 조건을 좁혀 주세요.</Typography.Text>
      )}
      <Modal
        open={editing !== null}
        title={editing === 'new' ? '품질기준 등록' : '품질기준 수정'}
        footer={null}
        onCancel={() => setEditing(null)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
        <Form<StandardForm> layout="vertical" initialValues={initial} onFinish={(values) => save.mutate(values)}>
          <Form.Item label="검사 종류" name="inspection_type" rules={[{ required: true }]}>
            <Select options={types.map((t) => ({ value: t.code, label: t.name }))} />
          </Form.Item>
          <Form.Item label={word('product_model')} name="model_code" extra="비워 두면 모든 제품에 공통인 기준입니다." rules={[{ max: 50 }]}>
            <Input autoComplete="off" placeholder="공통" />
          </Form.Item>
          <Form.Item label="검사 항목" name="item_name" rules={[{ required: true, whitespace: true, max: 100 }]}>
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item label="판정 기준" name="criterion" rules={[{ required: true, whitespace: true, max: 500 }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Flex gap={8}>
            <Form.Item
              label="하한"
              name="lower_limit"
              style={{ flex: 1 }}
              rules={[{ pattern: DECIMAL, message: '숫자(소수 4자리까지)를 입력하세요.' }]}
            >
              <Input inputMode="decimal" />
            </Form.Item>
            <Form.Item
              label="상한"
              name="upper_limit"
              style={{ flex: 1 }}
              rules={[{ pattern: DECIMAL, message: '숫자(소수 4자리까지)를 입력하세요.' }]}
            >
              <Input inputMode="decimal" />
            </Form.Item>
            <Form.Item label="단위" name="unit" style={{ flex: 1 }} rules={[{ max: 20 }]}>
              <Input autoComplete="off" />
            </Form.Item>
          </Flex>
          <Form.Item label="검사 방법" name="method" rules={[{ max: 200 }]}>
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
