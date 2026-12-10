// HUB-01 데이터통합관리 > Agent 문서: 기준서·표준서 같은 글 문서를 올리면 본문을 나눠 저장하고,
// 입고·출하 AI Agent가 질문과 가까운 부분을 찾아 답의 근거(문서번호·개정·절)로 쓴다.
// 같은 문서번호로 새 개정을 올리면 가장 최근 개정만 검색된다. 문서를 지우는 기능은 없다.
import { UploadOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Drawer, Flex, Form, Input, Select, Table, Tag, Typography, Upload } from 'antd'
import type { TableColumnsType, UploadFile } from 'antd'
import dayjs from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { AgentDocument, AgentDocumentChunk, AgentDocumentDetail, AgentDocumentList } from '../api/types'
import { useMe } from '../auth/context'
import { DataSourceTag } from '../components/DataSourceTag'

const EMBEDDING_REASONS: Record<string, string> = {
  disabled: 'Agent 기능이 꺼져 있습니다(AGENT_ENABLED).',
  no_key: 'OpenAI API 키가 설정되지 않았습니다.',
  no_model: '문서 색인에 쓸 모델이 설정되지 않았습니다.',
  environment: '현재 데이터 환경에서는 Agent를 사용할 수 없습니다.',
  daily_limit: '오늘의 문서 색인·검색 한도에 도달했습니다.',
}

interface DocumentForm {
  doc_no: string
  doc_type: string
  title: string
  revision: string
}

function indexTag(row: AgentDocument) {
  if (row.chunk_count > 0 && row.indexed_chunk_count === row.chunk_count) {
    return <Tag color="green">색인 완료</Tag>
  }
  return <Tag color="orange">색인 대기 {row.indexed_chunk_count}/{row.chunk_count}</Tag>
}

function UploadCard({ data, onDone }: { data: AgentDocumentList; onDone: () => void }) {
  const { message } = App.useApp()
  const [form] = Form.useForm<DocumentForm>()
  const [file, setFile] = useState<File | null>(null)
  const [localError, setLocalError] = useState<string | null>(null)
  const upload = useMutation({
    mutationFn: (values: DocumentForm) => {
      const body = new FormData()
      body.append('file', file as File)
      body.append('doc_no', values.doc_no)
      body.append('doc_type', values.doc_type)
      body.append('title', values.title)
      body.append('revision', values.revision)
      return apiFetch<AgentDocument>('/hub/documents', { method: 'POST', body })
    },
    onSuccess: (row) => {
      const state = row.indexed_chunk_count === row.chunk_count ? '색인까지 끝났습니다' : '색인은 대기 중입니다'
      message.success(`등록했습니다. ${row.doc_no} 개정 ${row.revision} · ${row.chunk_count}개 부분, ${state}.`)
      form.resetFields()
      setFile(null)
      onDone()
    },
  })
  const fileList: UploadFile[] = file ? [{ uid: 'selected', name: file.name, status: 'done' }] : []
  const limitKb = Math.floor(data.max_file_bytes / 1024)

  return (
    <Card size="small" title="문서 등록">
      <Flex vertical gap={8}>
        <Typography.Text type="secondary">
          글 문서(.txt, .md, UTF-8)만 올릴 수 있습니다. 최대 {limitKb}KB. 제목 줄(#, ##)이 있으면 그 단위로 나눠
          저장하고, 답의 근거에 그 제목을 함께 보여 줍니다. 같은 문서번호로 새 개정 번호를 올리면 최근 개정만 검색됩니다.
        </Typography.Text>
        {!data.embedding.available && (
          <Alert
            type="warning"
            showIcon
            title="지금은 색인을 만들 수 없습니다"
            description={`${EMBEDDING_REASONS[data.embedding.reason ?? ''] ?? ''} 문서는 저장되고 "색인 대기"로 남습니다. 색인 전에는 Agent가 이 문서를 찾지 못합니다.`}
          />
        )}
        <Form form={form} layout="inline" onFinish={(values) => upload.mutate(values)} style={{ rowGap: 8 }}>
          <Form.Item name="doc_no" label="문서번호" rules={[{ required: true, whitespace: true, max: 50 }]}>
            <Input style={{ width: 150 }} placeholder="예: QS-001" />
          </Form.Item>
          <Form.Item name="doc_type" label="문서 종류" rules={[{ required: true }]}>
            <Select
              style={{ width: 170 }}
              placeholder="선택"
              options={data.doc_types.map((t) => ({ value: t.code, label: t.name }))}
            />
          </Form.Item>
          <Form.Item name="title" label="제목" rules={[{ required: true, whitespace: true, max: 200 }]}>
            <Input style={{ width: 260 }} />
          </Form.Item>
          <Form.Item name="revision" label="개정 번호" rules={[{ required: true, whitespace: true, max: 20 }]}>
            <Input style={{ width: 90 }} placeholder="예: 1" />
          </Form.Item>
          <Form.Item>
            <Upload
              accept=".txt,.md"
              maxCount={1}
              fileList={fileList}
              beforeUpload={(selected) => {
                const lower = selected.name.toLowerCase()
                if (!lower.endsWith('.txt') && !lower.endsWith('.md')) {
                  setLocalError('.txt 또는 .md 파일만 올릴 수 있습니다.')
                  setFile(null)
                } else if (selected.size > data.max_file_bytes) {
                  setLocalError(`파일이 너무 큽니다(최대 ${limitKb}KB).`)
                  setFile(null)
                } else {
                  setLocalError(null)
                  setFile(selected)
                }
                upload.reset()
                return false // 자동 업로드하지 않는다.
              }}
              onRemove={() => setFile(null)}
            >
              <Button icon={<UploadOutlined />}>파일 선택</Button>
            </Upload>
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" disabled={!file} loading={upload.isPending}>
              등록
            </Button>
          </Form.Item>
        </Form>
        {localError && <Alert type="error" showIcon title={localError} />}
        {upload.isError && <Alert type="error" showIcon title={errorMessage(upload.error)} />}
      </Flex>
    </Card>
  )
}

const CHUNK_COLUMNS: TableColumnsType<AgentDocumentChunk> = [
  { title: '순서', dataIndex: 'seq', width: 56 },
  { title: '절(제목)', dataIndex: 'section', width: 200 },
  {
    title: '내용',
    dataIndex: 'text',
    render: (text: string) => <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}>{text}</Typography.Paragraph>,
  },
  { title: '색인', dataIndex: 'indexed', width: 72, render: (indexed: boolean) => (indexed ? '완료' : '대기') },
]

export function AgentDocumentsPage() {
  const me = useMe()
  const canWrite = me.permissions.HUB === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [openId, setOpenId] = useState<number | null>(null)

  const list = useQuery({
    queryKey: ['hub', 'documents'],
    queryFn: () => apiFetch<AgentDocumentList>('/hub/documents'),
  })
  const detail = useQuery({
    queryKey: ['hub', 'documents', openId],
    queryFn: () => apiFetch<AgentDocumentDetail>(`/hub/documents/${openId}`),
    enabled: openId !== null,
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['hub', 'documents'] })
  const reindex = useMutation({
    mutationFn: (row: AgentDocument) => apiFetch<AgentDocument>(`/hub/documents/${row.id}/index`, { method: 'POST' }),
    onSuccess: (row) => {
      message.success(`색인했습니다. ${row.doc_no} 개정 ${row.revision} · ${row.indexed_chunk_count}/${row.chunk_count}`)
      void refresh()
    },
    onError: (error) => message.error(errorMessage(error)),
  })

  const data = list.data
  const columns: TableColumnsType<AgentDocument> = [
    { title: '문서번호', dataIndex: 'doc_no' },
    { title: '종류', dataIndex: 'doc_type_name' },
    { title: '제목', dataIndex: 'title' },
    {
      title: '개정',
      dataIndex: 'revision',
      render: (revision: string, row) => (
        <Flex gap={4} align="center">
          {revision}
          {row.is_current ? <Tag color="blue">최근 개정</Tag> : <Tag>이전 개정(검색 안 됨)</Tag>}
        </Flex>
      ),
    },
    { title: '부분 수', dataIndex: 'chunk_count', align: 'right' },
    { title: '색인', key: 'index', render: (_, row) => indexTag(row) },
    { title: '출처', dataIndex: 'data_source', render: (_, row) => <DataSourceTag source={row.data_source} /> },
    { title: '등록', key: 'created', render: (_, row) => `${dayjs(row.created_at).format('YYYY-MM-DD HH:mm')} · ${row.uploaded_by_name}` },
    {
      title: '',
      key: 'actions',
      render: (_, row) => (
        <Flex gap={4}>
          <Button size="small" onClick={() => setOpenId(row.id)}>
            내용 보기
          </Button>
          {canWrite && row.indexed_chunk_count < row.chunk_count && (
            <Button
              size="small"
              disabled={!data?.embedding.available}
              loading={reindex.isPending && reindex.variables?.id === row.id}
              onClick={() => reindex.mutate(row)}
            >
              색인하기
            </Button>
          )}
        </Flex>
      ),
    },
  ]

  return (
    <Flex vertical gap={12}>
      <Flex gap={8} align="center" wrap>
        <Typography.Title level={5} style={{ margin: 0 }}>
          Agent 문서
        </Typography.Title>
        {data && <DataSourceTag source={data.data_kind} />}
      </Flex>
      <Typography.Text type="secondary">
        입고·출하 AI Agent가 기준을 묻는 질문에 답할 때 찾아보는 문서입니다. 답에는 문서번호·개정·절이 근거로 붙습니다.
        문서에 없는 내용은 "문서에 없음"이라고 답합니다.
      </Typography.Text>
      {data?.data_kind === 'synthetic' && (
        <Alert type="info" showIcon title="가상 데이터 환경입니다. 여기의 문서는 설명을 위해 만든 가상 문서이며 실제 기준이 아닙니다." />
      )}
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      {data && canWrite && <UploadCard data={data} onDone={() => void refresh()} />}
      <Table<AgentDocument>
        rowKey="id"
        size="small"
        loading={list.isLoading}
        columns={columns}
        dataSource={data?.items ?? []}
        pagination={false}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: '등록된 문서가 없습니다.' }}
      />
      <Drawer
        open={openId !== null}
        onClose={() => setOpenId(null)}
        size="large"
        title={detail.data ? `${detail.data.doc_no} 개정 ${detail.data.revision} · ${detail.data.title}` : '문서'}
      >
        {detail.isError && <Alert type="error" showIcon title={errorMessage(detail.error)} />}
        <Table<AgentDocumentChunk>
          rowKey="seq"
          size="small"
          loading={detail.isLoading}
          columns={CHUNK_COLUMNS}
          dataSource={detail.data?.chunks ?? []}
          pagination={false}
        />
      </Drawer>
    </Flex>
  )
}
