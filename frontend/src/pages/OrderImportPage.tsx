// HUB-01 데이터통합관리(V0.5): 수주 엑셀(.xlsx) 업로드 → 행별 검증 미리보기 → 확정 또는 취소, 업로드 이력.
// 오류 행이 1건이라도 있으면 확정할 수 없다. 확정 시 서버가 다시 검증한다(다른 배치 확정·기준정보 변경 대비).
import { UploadOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Flex,
  Popconfirm,
  Switch,
  Table,
  Tag,
  Typography,
  Upload,
} from 'antd'
import type { TableColumnsType, UploadFile } from 'antd'
import dayjs from 'dayjs'
import { useState } from 'react'
import { accountName } from '../api/account'
import { apiFetch, errorMessage } from '../api/client'
import type { ImportBatch, ImportRow, ImportRowPage, ImportStatus, Page } from '../api/types'
import { useMe } from '../auth/context'
import { numberText } from '../components/chartFormat'

// 수주 엑셀의 필수 열(backend/app/order_excel.py REQUIRED_HEADERS) [가정]. 표의 열은 서버가 양식을 보고 보낸다
const REQUIRED = ['수주번호', '행번호', '수주일자', '거래처코드', '품목코드', '수량']

const STATUS: Record<ImportStatus, { text: string; color: string }> = {
  validating: { text: '검증 중', color: 'processing' },
  preview: { text: '미리보기', color: 'blue' },
  confirmed: { text: '확정', color: 'green' },
  cancelled: { text: '취소', color: 'default' },
}

const HISTORY_KEY = ['hub', 'order-imports'] as const
const XLSX_ONLY = 'xlsx로 저장해서 올려 주세요.'

function formatTime(value: string | null): string {
  return value ? dayjs(value).format('YYYY-MM-DD HH:mm:ss') : '-'
}

function UploadCard({ onUploaded }: { onUploaded: (batch: ImportBatch) => void }) {
  const me = useMe()
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  // 출처 등급 선택 칸은 없다(2026-12-23 PM 결정). 서버는 환경과 같은 값만 받으므로 환경의 값을 그대로 보낸다
  // (내부 표식은 유지: 행의 data_source).
  const dataSource = me.data_kind
  const [localError, setLocalError] = useState<string | null>(null)

  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData()
      form.append('file', file as File)
      form.append('data_source', dataSource)
      return apiFetch<ImportBatch>('/hub/order-imports', { method: 'POST', body: form })
    },
    onSuccess: (batch) => {
      message.success(`업로드했습니다. 검증 결과를 확인한 뒤 확정해 주세요(배치 #${batch.id}).`)
      setFile(null)
      onUploaded(batch)
    },
  })

  const fileList: UploadFile[] = file ? [{ uid: 'selected', name: file.name, status: 'done' }] : []

  return (
    <Card size="small" title="수주 엑셀 업로드">
      <Flex vertical gap={8}>
        <Typography.Text type="secondary">
          .xlsx만 올릴 수 있습니다. 필수 컬럼: {REQUIRED.join(', ')}. 코드 열은 텍스트 형식, 날짜는 엑셀 날짜
          또는 YYYY-MM-DD.
        </Typography.Text>
        {me.delivery_form_headers.length > 0 && (
          <Typography.Text type="secondary">
            납기·출하일 엑셀도 여기에 그대로 올리면 됩니다(머리글: {me.delivery_form_headers.join(', ')}).
          </Typography.Text>
        )}
        <Flex gap={8} wrap align="center">
          <Upload
            accept=".xlsx"
            maxCount={1}
            fileList={fileList}
            beforeUpload={(selected) => {
              const lower = selected.name.toLowerCase()
              if (!lower.endsWith('.xlsx')) {
                setLocalError(lower.endsWith('.xls') || lower.endsWith('.xlsm') ? XLSX_ONLY : 'xlsx 파일만 올릴 수 있습니다.')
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
          <Button
            type="primary"
            disabled={!file}
            loading={upload.isPending}
            onClick={() => upload.mutate()}
          >
            업로드·검증
          </Button>
        </Flex>
        {localError && <Alert type="error" showIcon title={localError} />}
        {upload.isError && <Alert type="error" showIcon title={errorMessage(upload.error)} />}
      </Flex>
    </Card>
  )
}

function BatchDetail({ batchId, canWrite }: { batchId: number; canWrite: boolean }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [errorsOnly, setErrorsOnly] = useState(false)
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)

  const batch = useQuery({
    queryKey: [...HISTORY_KEY, batchId],
    queryFn: () => apiFetch<ImportBatch>(`/hub/order-imports/${batchId}`),
  })
  const rowQuery = { errors_only: errorsOnly ? 'true' : undefined, page, page_size: pageSize }
  const rows = useQuery({
    queryKey: [...HISTORY_KEY, batchId, 'rows', rowQuery],
    queryFn: () => apiFetch<ImportRowPage>(`/hub/order-imports/${batchId}/rows`, { query: rowQuery }),
    placeholderData: keepPreviousData,
  })
  const refresh = () => void queryClient.invalidateQueries({ queryKey: HISTORY_KEY })

  const confirm = useMutation({
    mutationFn: () => apiFetch<ImportBatch>(`/hub/order-imports/${batchId}/confirm`, { method: 'POST' }),
    onSuccess: () => {
      message.success('확정했습니다. 수주 조회 화면에서 볼 수 있습니다.')
      void queryClient.invalidateQueries({ queryKey: ['hub', 'sales-orders'] })
      // 납기·출하일을 확정하면 출하현황과 KPI도 달라진다
      void queryClient.invalidateQueries({ queryKey: ['dsh'] })
      void queryClient.invalidateQueries({ queryKey: ['kpi'] })
    },
    // 재검증 실패(409)여도 서버가 오류 행을 기록했으므로 목록을 다시 읽는다.
    onSettled: () => {
      setErrorsOnly(true)
      setPage(1)
      refresh()
    },
  })
  const cancel = useMutation({
    mutationFn: () => apiFetch<ImportBatch>(`/hub/order-imports/${batchId}/cancel`, { method: 'POST' }),
    onSuccess: () => message.success('업로드를 취소했습니다. 같은 파일을 다시 올릴 수 있습니다.'),
    onSettled: refresh,
  })

  if (batch.isPending) {
    return <Card loading size="small" />
  }
  if (batch.isError) {
    return <Alert type="error" showIcon title={errorMessage(batch.error)} />
  }
  const b = batch.data
  const isPreview = b.status === 'preview'

  const columns: TableColumnsType<ImportRow> = [
    { title: '엑셀 행', dataIndex: 'row_number', width: 80, fixed: 'left' },
    {
      title: '결과',
      key: 'result',
      width: 260,
      fixed: 'left',
      render: (_, r) =>
        r.is_valid ? (
          <Flex gap={4} wrap>
            <Tag color="green">정상</Tag>
            {r.notices.map((notice) => (
              <Tag key={notice} color="orange">
                {notice}
              </Tag>
            ))}
          </Flex>
        ) : (
          <Flex vertical gap={2}>
            {r.errors.map((e, i) => (
              <Typography.Text key={i} type="danger">
                {e.field ? `[${e.field}] ` : ''}
                {e.message}
              </Typography.Text>
            ))}
          </Flex>
        ),
    },
    ...(rows.data?.columns ?? []).map((header) => ({
      title: header,
      key: header,
      render: (_: unknown, r: ImportRow) => {
        const value = r.raw_values[header] ?? ''
        const hasError = r.errors.some((e) => e.field === header)
        return hasError ? <Typography.Text type="danger" strong>{value || '(빈 값)'}</Typography.Text> : value
      },
    })),
  ]

  return (
    <Card
      size="small"
      title={`배치 #${b.id} 검증 결과`}
      extra={
        canWrite &&
        isPreview && (
          <Flex gap={8}>
            <Popconfirm
              title="수주를 확정할까요?"
              description="확정 전에 서버가 다시 검증합니다. 확정한 수주는 취소할 수 없습니다."
              okText="수주 확정"
              onConfirm={() => confirm.mutate()}
              disabled={b.error_rows > 0}
            >
              <Button type="primary" disabled={b.error_rows > 0} loading={confirm.isPending}>
                확정
              </Button>
            </Popconfirm>
            <Popconfirm title="이 업로드를 취소할까요?" onConfirm={() => cancel.mutate()}>
              <Button danger loading={cancel.isPending}>
                취소
              </Button>
            </Popconfirm>
          </Flex>
        )
      }
    >
      <Flex vertical gap={12}>
        <Descriptions
          size="small"
          bordered
          column={{ xs: 1, md: 2, xl: 3 }}
          items={[
            { key: 'file', label: '파일', children: b.file_name },
            { key: 'sheet', label: '읽은 시트', children: b.sheet_name },
            { key: 'status', label: '상태', children: <Tag color={STATUS[b.status].color}>{STATUS[b.status].text}</Tag> },
            {
              key: 'rows',
              label: '행 수',
              children: `전체 ${b.total_rows} / 정상 ${b.valid_rows} / 오류 ${b.error_rows}`,
            },
            ...(rows.data && rows.data.total_weight_kg !== null
              ? [{ key: 'weight', label: '중량 합계', children: `${numberText(rows.data.total_weight_kg)}kg` }]
              : []),
            { key: 'sha', label: 'SHA-256', children: <Typography.Text code>{b.file_sha256.slice(0, 16)}…</Typography.Text> },
            { key: 'uploaded', label: '업로드', children: `${accountName(b.uploaded_by_login_id ?? '-')} · ${formatTime(b.uploaded_at)}` },
            {
              key: 'confirmed',
              label: '확정',
              children: b.confirmed_at ? `${accountName(b.confirmed_by_login_id ?? '-')} · ${formatTime(b.confirmed_at)}` : '-',
            },
            {
              key: 'cancelled',
              label: '취소',
              children: b.cancelled_at ? `${accountName(b.cancelled_by_login_id ?? '-')} · ${formatTime(b.cancelled_at)}` : '-',
            },
          ]}
        />
        {isPreview && b.error_rows > 0 && (
          <Alert
            type="warning"
            showIcon
            title={`오류 행 ${b.error_rows}건이 있어 확정할 수 없습니다. 엑셀을 고친 뒤 이 업로드를 취소하고 다시 올려 주세요.`}
          />
        )}
        {rows.data !== undefined && rows.data.date_check_count > 0 && (
          <Alert
            type="warning"
            showIcon
            title={`날짜 확인 필요 ${rows.data.date_check_count}건: 수주일이 납기나 출하일보다 뒤입니다. 값은 그대로 저장하고, 수주부터 출하까지 걸린 날 계산에서는 뺍니다.`}
          />
        )}
        {confirm.isError && <Alert type="error" showIcon title={errorMessage(confirm.error)} />}
        {cancel.isError && <Alert type="error" showIcon title={errorMessage(cancel.error)} />}
        <Flex gap={8} align="center">
          <Switch
            checked={errorsOnly}
            onChange={(checked) => {
              setErrorsOnly(checked)
              setPage(1)
            }}
          />
          <Typography.Text>오류 행만 보기</Typography.Text>
        </Flex>
        {rows.isError && <Alert type="error" showIcon title={errorMessage(rows.error)} />}
        <Table<ImportRow>
          rowKey="row_number"
          size="small"
          columns={columns}
          dataSource={rows.data?.items}
          loading={rows.isFetching}
          scroll={{ x: 'max-content' }}
          locale={{ emptyText: errorsOnly ? '오류 행이 없습니다.' : '행이 없습니다.' }}
          pagination={{
            current: page,
            pageSize,
            total: rows.data?.total ?? 0,
            showSizeChanger: true,
            pageSizeOptions: [50, 100, 200],
            showTotal: (total) => `총 ${total}행`,
            onChange: (nextPage, nextSize) => {
              setPage(nextSize === pageSize ? nextPage : 1)
              setPageSize(nextSize)
            },
          }}
        />
      </Flex>
    </Card>
  )
}

export function OrderImportPage() {
  const me = useMe()
  // 수주 엑셀 올리기는 동작 권한으로 본다(관리자와 견적 담당)
  const canWrite = me.actions.includes('order_import.write')
  const queryClient = useQueryClient()
  const [selected, setSelected] = useState<number | null>(null)
  const [page, setPage] = useState(1)

  const history = useQuery({
    queryKey: [...HISTORY_KEY, 'list', page],
    queryFn: () => apiFetch<Page<ImportBatch>>('/hub/order-imports', { query: { page, page_size: 10 } }),
    placeholderData: keepPreviousData,
  })

  const columns: TableColumnsType<ImportBatch> = [
    { title: '배치', dataIndex: 'id', width: 70, render: (id: number) => `#${id}` },
    { title: '파일', dataIndex: 'file_name' },
    {
      title: '상태',
      dataIndex: 'status',
      render: (_, b) => <Tag color={STATUS[b.status].color}>{STATUS[b.status].text}</Tag>,
    },
    { title: '전체', dataIndex: 'total_rows' },
    { title: '정상', dataIndex: 'valid_rows' },
    {
      title: '오류',
      dataIndex: 'error_rows',
      render: (value: number) => (value > 0 ? <Typography.Text type="danger">{value}</Typography.Text> : value),
    },
    { title: '업로더', dataIndex: 'uploaded_by_login_id', render: (id: string | null) => accountName(id ?? '-') },
    { title: '업로드 시각', dataIndex: 'uploaded_at', render: (value: string) => formatTime(value) },
  ]

  return (
    <>
      <Flex vertical gap={16}>
        {canWrite ? (
          <UploadCard
            onUploaded={(batch) => {
              setSelected(batch.id)
              setPage(1)
              void queryClient.invalidateQueries({ queryKey: HISTORY_KEY })
            }}
          />
        ) : (
          <Alert type="info" showIcon title="업로드·확정·취소는 관리자만 할 수 있습니다. 이력과 검증 결과는 조회할 수 있습니다." />
        )}
        {selected !== null && <BatchDetail key={selected} batchId={selected} canWrite={canWrite} />}
        <Card size="small" title="업로드 이력">
          {history.isError && <Alert type="error" showIcon title={errorMessage(history.error)} />}
          <Table<ImportBatch>
            rowKey="id"
            size="small"
            columns={columns}
            dataSource={history.data?.items}
            loading={history.isFetching}
            locale={{ emptyText: '업로드 이력이 없습니다.' }}
            onRow={(b) => ({ onClick: () => setSelected(b.id), style: { cursor: 'pointer' } })}
            rowClassName={(b) => (b.id === selected ? 'ant-table-row-selected' : '')}
            pagination={{
              current: page,
              pageSize: 10,
              total: history.data?.total ?? 0,
              showTotal: (total) => `총 ${total}건`,
              onChange: setPage,
            }}
          />
        </Card>
      </Flex>
    </>
  )
}
