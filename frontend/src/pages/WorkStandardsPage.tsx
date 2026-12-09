// MST-02 작업표준관리: 공정 × 제품 모델 × 순서(단계)별 작업 절차의 등록·수정·삭제·조회.
// 공정 목록은 서버(회사 설정)에서 받는다. 숫자로 관리하는 작업 조건은 작업조건관리(PRC-03)의 몫이다.
import { DeleteOutlined, EditOutlined, PlusOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Flex, Form, Input, InputNumber, Modal, Popconfirm, Select, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { WorkStandard, WorkStandardList } from '../api/types'
import { useMe } from '../auth/context'
import { word } from '../auth/companyWords'
import { DataSourceTag } from '../components/DataSourceTag'
import { SyntheticNote } from '../components/SyntheticNote'

interface StandardForm {
  process_code: string
  model_code?: string
  step_no: number
  title: string
  procedure: string
  caution?: string
}

function payloadOf(values: StandardForm) {
  const caution = values.caution?.trim() ?? ''
  return {
    process_code: values.process_code,
    model_code: values.model_code?.trim() ?? '',
    step_no: values.step_no,
    title: values.title,
    procedure: values.procedure,
    caution: caution === '' ? null : caution,
  }
}

export function WorkStandardsPage() {
  const me = useMe()
  const canWrite = me.permissions.MST === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [process, setProcess] = useState<string | undefined>(undefined)
  const [model, setModel] = useState('')
  const [keyword, setKeyword] = useState('')
  // null = 닫힘, 'new' = 등록, 그 밖 = 수정할 단계
  const [editing, setEditing] = useState<WorkStandard | 'new' | null>(null)

  const list = useQuery({
    queryKey: ['mst', 'work-standards', process, model, keyword],
    queryFn: () =>
      apiFetch<WorkStandardList>('/mst/work-standards', {
        query: {
          ...(process ? { process_code: process } : {}),
          ...(model ? { model_code: model } : {}),
          ...(keyword ? { q: keyword } : {}),
        },
      }),
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['mst', 'work-standards'] })
  const save = useMutation({
    mutationFn: (values: StandardForm) =>
      editing === 'new' || editing === null
        ? apiFetch<WorkStandard>('/mst/work-standards', { method: 'POST', body: payloadOf(values) })
        : apiFetch<WorkStandard>(`/mst/work-standards/${editing.id}`, { method: 'PATCH', body: payloadOf(values) }),
    onSuccess: (row) => {
      message.success(`저장했습니다. ${row.process_name} ${row.step_no}단계 · ${row.title}`)
      setEditing(null)
      void refresh()
    },
  })
  const remove = useMutation({
    mutationFn: (row: WorkStandard) => apiFetch<void>(`/mst/work-standards/${row.id}`, { method: 'DELETE' }),
    onSuccess: (_, row) => {
      message.success(`삭제했습니다. ${row.process_name} ${row.step_no}단계 · ${row.title}`)
      void refresh()
    },
    onError: (error) => message.error(errorMessage(error)),
  })

  const data = list.data
  const processes = data?.processes ?? []
  const columns: TableColumnsType<WorkStandard> = [
    {
      title: '공정',
      render: (_, r) => (
        <Flex gap={4} align="center">
          {r.process_name}
          {r.is_outsourced && <Tag>외주</Tag>}
          {!r.process_known && <Tag color="red">없는 공정</Tag>}
        </Flex>
      ),
    },
    { title: word('product_model'), render: (_, r) => (r.model_code === '' ? <Tag color="blue">공통</Tag> : r.model_code) },
    { title: '순서', dataIndex: 'step_no', align: 'right' },
    { title: '작업', dataIndex: 'title' },
    { title: '절차', dataIndex: 'procedure', render: (value: string) => <span style={{ whiteSpace: 'pre-wrap' }}>{value}</span> },
    { title: '주의 사항', render: (_, r) => r.caution ?? '-' },
    { title: '출처', render: (_, r) => <DataSourceTag source={r.data_source} /> },
    ...(canWrite
      ? [
          {
            title: '',
            render: (_: unknown, r: WorkStandard) => (
              <Flex gap={4}>
                <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
                  수정
                </Button>
                <Popconfirm
                  title="이 단계를 삭제할까요?"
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
      ? { process_code: process }
      : {
          process_code: editing.process_code,
          model_code: editing.model_code,
          step_no: editing.step_no,
          title: editing.title,
          procedure: editing.procedure,
          caution: editing.caution ?? undefined,
        }

  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        작업표준관리
      </Typography.Title>
      {data?.data_kind === 'synthetic' && (
        <SyntheticNote text="이 환경의 작업 표준은 가상 데이터이며 실제 작업표준서가 아닙니다." />
      )}
      <Typography.Text type="secondary">
        [가정] 작업 표준 1줄 = 공정 × {word('product_model')} × 순서(단계). {word('product_model')}을 비우면 모든 제품에 공통인 절차입니다. 온도·압력처럼 숫자로 관리하는
        작업 조건은 이 화면에 두지 않습니다(작업조건관리에서 다룰 예정).
      </Typography.Text>
      <Flex gap={8} wrap align="center">
        <Select
          allowClear
          placeholder="공정 전체"
          style={{ minWidth: 200 }}
          value={process}
          onChange={(value) => setProcess(value)}
          options={processes.map((p) => ({ value: p.code, label: `${p.name} (${p.step_count})` }))}
        />
        <Input.Search allowClear placeholder={`${word('product_model')}(그 모델과 공통 절차)`} style={{ width: 260 }} onSearch={(value) => setModel(value.trim())} />
        <Input.Search allowClear placeholder="작업·절차·주의 사항 검색" style={{ width: 260 }} onSearch={(value) => setKeyword(value.trim())} />
        {canWrite && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing('new')}>
            단계 등록
          </Button>
        )}
      </Flex>
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      <Table<WorkStandard>
        rowKey="id"
        size="small"
        loading={list.isFetching}
        dataSource={data?.items}
        columns={columns}
        scroll={{ x: 'max-content' }}
        pagination={{ pageSize: 20, showSizeChanger: false, showTotal: (total) => `총 ${total}건` }}
        locale={{ emptyText: '등록된 작업 표준이 없습니다.' }}
      />
      {data?.truncated && (
        <Typography.Text type="secondary">조건에 맞는 {data.total}건 중 앞의 {data.items.length}건만 보여 줍니다. 조건을 좁혀 주세요.</Typography.Text>
      )}
      <Modal
        open={editing !== null}
        title={editing === 'new' ? '작업 표준 단계 등록' : '작업 표준 단계 수정'}
        footer={null}
        onCancel={() => setEditing(null)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
        <Form<StandardForm> layout="vertical" initialValues={initial} onFinish={(values) => save.mutate(values)}>
          <Form.Item label="공정" name="process_code" rules={[{ required: true }]}>
            <Select options={processes.map((p) => ({ value: p.code, label: p.name }))} />
          </Form.Item>
          <Form.Item label={word('product_model')} name="model_code" extra="비워 두면 모든 제품에 공통인 절차입니다." rules={[{ max: 50 }]}>
            <Input autoComplete="off" placeholder="공통" />
          </Form.Item>
          <Form.Item label="순서" name="step_no" rules={[{ required: true }]}>
            <InputNumber<number> min={1} max={999} precision={0} />
          </Form.Item>
          <Form.Item label="작업" name="title" rules={[{ required: true, whitespace: true, max: 100 }]}>
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item label="절차" name="procedure" rules={[{ required: true, whitespace: true, max: 1000 }]}>
            <Input.TextArea rows={4} />
          </Form.Item>
          <Form.Item label="주의 사항" name="caution" rules={[{ max: 500 }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            저장
          </Button>
        </Form>
      </Modal>
    </Flex>
  )
}
