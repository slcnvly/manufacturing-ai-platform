// QTE-01 CAD도면분석: 도면(.dwg/.dxf/.pdf) 업로드 → cad-worker가 변환·추출 → 처리 상태·Feature 요약.
// 검토·수정은 QTE-02(객체 인식 결과 관리) 화면에서 한다.
import { UploadOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Flex, Select, Table, Tag, Typography, Upload } from 'antd'
import type { TableColumnsType, UploadFile } from 'antd'
import dayjs from 'dayjs'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import type { CadFileDetail, CadFileSummary, CadJobStatus, Page } from '../api/types'
import { useMe } from '../auth/context'
import { DataSourceTag } from '../components/DataSourceTag'
import { PageTitle } from '../components/PageTitle'

export const CAD_KEY = ['qte', 'cad-files'] as const

export const JOB_STATUS: Record<CadJobStatus, { text: string; color: string }> = {
  queued: { text: '대기', color: 'default' },
  running: { text: '처리 중', color: 'processing' },
  succeeded: { text: '완료', color: 'green' },
  failed: { text: '실패', color: 'red' },
}

function UploadCard({ onUploaded }: { onUploaded: () => void }) {
  const me = useMe()
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  const [dataSource, setDataSource] = useState<string | undefined>(me.data_kind)
  const [localError, setLocalError] = useState<string | null>(null)
  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData()
      form.append('file', file as File)
      form.append('data_source', dataSource ?? '')
      return apiFetch<CadFileDetail>('/qte/cad-files', { method: 'POST', body: form })
    },
    onSuccess: (body) => {
      message.success(`업로드했습니다(도면 #${body.id}). 도면을 다 읽으면 상태가 바뀝니다.`)
      setFile(null)
      onUploaded()
    },
  })
  const fileList: UploadFile[] = file ? [{ uid: 'selected', name: file.name, status: 'done' }] : []
  return (
    <Card size="small" title="도면 업로드">
      <Flex vertical gap={8}>
        <Typography.Text type="secondary">
          도면 파일(.dwg, .dxf, .pdf)을 올립니다. 20MB 이하, PDF는 10쪽 이하입니다. 올리면 시스템이 도면에서 값을 읽고,
          다 읽으면 아래 목록의 상태가 바뀝니다(보통 몇 분 안). PDF는 글자를 읽고 그림도 함께 봅니다.
        </Typography.Text>
        <Flex gap={8} wrap align="center">
          {/* 2026-12-23 PM 결정: 실제 환경이 아니면 출처 선택 칸을 내지 않고 환경의 값을 그대로 보낸다(내부 표식은 유지) */}
          {me.data_kind === 'real' && (
            <Select
              style={{ width: 240 }}
              value={dataSource}
              onChange={setDataSource}
              options={[
                { value: 'synthetic', label: '시험용 자료' },
                { value: 'real', label: 'real (실제 데이터)' },
              ]}
            />
          )}
          <Upload
            accept=".dwg,.dxf,.pdf"
            maxCount={1}
            fileList={fileList}
            beforeUpload={(selected) => {
              const lower = selected.name.toLowerCase()
              if (!lower.endsWith('.dwg') && !lower.endsWith('.dxf') && !lower.endsWith('.pdf')) {
                setLocalError('.dwg, .dxf 또는 .pdf 파일만 올릴 수 있습니다.')
                setFile(null)
              } else {
                setLocalError(null)
                setFile(selected)
              }
              upload.reset()
              return false
            }}
            onRemove={() => setFile(null)}
          >
            <Button icon={<UploadOutlined />}>파일 선택</Button>
          </Upload>
          <Button type="primary" disabled={!file || !dataSource} loading={upload.isPending} onClick={() => upload.mutate()}>
            업로드
          </Button>
        </Flex>
        {localError && <Alert type="error" showIcon title={localError} />}
        {upload.isError && <Alert type="error" showIcon title={errorMessage(upload.error)} />}
      </Flex>
    </Card>
  )
}

export function CadAnalysisPage() {
  const me = useMe()
  const canWrite = me.permissions.QTE === 'write'
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [page, setPage] = useState(1)
  const list = useQuery({
    queryKey: [...CAD_KEY, 'list', page],
    queryFn: () => apiFetch<Page<CadFileSummary>>('/qte/cad-files', { query: { page, page_size: 20 } }),
    placeholderData: keepPreviousData,
    // 대기·처리 중인 도면이 있으면 3초마다 다시 읽는다.
    refetchInterval: (query) =>
      query.state.data?.items.some((f) => f.job_status === 'queued' || f.job_status === 'running') ? 3000 : false,
  })
  const columns: TableColumnsType<CadFileSummary> = [
    { title: '도면', dataIndex: 'id', width: 70, render: (id: number) => `#${id}` },
    { title: '파일', dataIndex: 'file_name' },
    { title: '형식', key: 'format', render: (_, f) => `${f.file_format.toUpperCase()}${f.dwg_version ? ` (${f.dwg_version})` : ''}` },
    { title: '출처', key: 'source', render: (_, f) => <DataSourceTag source={f.data_source} /> },
    {
      title: '처리',
      key: 'status',
      render: (_, f) => (
        <Flex vertical>
          <Tag color={JOB_STATUS[f.job_status].color}>{JOB_STATUS[f.job_status].text}</Tag>
          {f.error_message && <Typography.Text type="danger">{f.error_message}</Typography.Text>}
        </Flex>
      ),
    },
    { title: '도면번호(추출)', dataIndex: 'drawing_no', render: (v: string | null) => v ?? '-' },
    { title: '모델 코드', dataIndex: 'model_code', render: (v: string | null) => v ?? '-' },
    { title: '확정 Feature', dataIndex: 'confirmed_features' },
    { title: '업로드', key: 'uploaded', render: (_, f) => `${f.uploaded_by_login_id ?? '-'} · ${dayjs(f.uploaded_at).format('MM-DD HH:mm')}` },
  ]
  return (
    <>
      <PageTitle spaced />
      <Flex vertical gap={16}>
        {canWrite ? (
          <UploadCard onUploaded={() => void queryClient.invalidateQueries({ queryKey: CAD_KEY })} />
        ) : (
          <Alert type="info" showIcon title="도면 업로드는 관리자·영업·견적 역할만 할 수 있습니다." />
        )}
        <Card size="small" title="도면 목록 (행을 누르면 검토 화면으로 이동)">
          {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
          <Table<CadFileSummary>
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={list.data?.items}
            loading={list.isFetching && !list.data}
            locale={{ emptyText: '업로드한 도면이 없습니다.' }}
            onRow={(f) => ({ onClick: () => void navigate(`/qte-02?file=${f.id}`), style: { cursor: 'pointer' } })}
            pagination={{
              current: page,
              pageSize: 20,
              total: list.data?.total ?? 0,
              showTotal: (total) => `총 ${total}건`,
              onChange: setPage,
            }}
          />
        </Card>
      </Flex>
    </>
  )
}
