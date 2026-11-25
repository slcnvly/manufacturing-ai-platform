// HUB-01 데이터통합관리(KD-1): 기초데이터 양식(여러 시트) 업로드 → 시트별 검증 미리보기 → 시트 단위 확정.
// 오류(확정 불가)와 경고(확정 가능)를 나눈다. 오류 행 제외 확정은 실제 데이터(real) 환경 업로드에만 쓸 수 있다.
// 단가·금액·원가 열은 열람 권한이 없으면 서버가 "(권한 없음)"으로 바꿔 보낸다.
import { UploadOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  Descriptions,
  Flex,
  Popconfirm,
  Segmented,
  Select,
  Table,
  Tag,
  Typography,
  Upload,
} from 'antd'
import type { TableColumnsType, UploadFile } from 'antd'
import dayjs from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type {
  BaselineBatch,
  BaselineBatchStatus,
  BaselineBatchSummary,
  BaselineRow,
  BaselineRowFilter,
  BaselineSheet,
  BaselineSheetStatus,
  Page,
} from '../api/types'
import { useMe } from '../auth/context'
import { DataSourceTag } from '../components/DataSourceTag'

// 같은 화면을 두 가지 양식이 쓴다: 기초데이터 양식과, 회사가 채워 돌려준 자료 요청 표.
interface Variant {
  key: readonly string[]
  path: string
  title: string
  intro: string
  historyTitle: string
  // 자료 요청 표: "보낸 표"를 함께 올려 미리 채운 칸이 바뀌었는지 대조한다
  sentFile: boolean
  // 오류 행을 빼고 확정할 수 있는가(기초데이터 양식은 실제 데이터 환경에서만 — 서버가 알려 준다)
  alwaysExclude: boolean
}

const BASELINE: Variant = {
  key: ['hub', 'baseline-imports'],
  path: '/hub/baseline-imports',
  title: '기초데이터 양식 업로드',
  intro:
    '양식(.xlsx)의 시트를 4행 헤더·7행부터 데이터로 읽습니다. 이번 범위: 코드목록, 03 거래처, 04 위치, 05 자재, 06 제품모델, 07-1·07-2 표준 BOM, 08 공정, 17 견적단가기준, 20 도면수주매핑, 21 견적이력. 일부 시트만 올려도 됩니다. 02 사용자 시트와 담당자 연락처·이메일은 저장하지 않습니다.',
  historyTitle: '양식 업로드 이력',
  sentFile: false,
  alwaysExclude: false,
}

const REQUEST: Variant = {
  key: ['hub', 'request-imports'],
  path: '/hub/request-imports',
  title: '자료 요청 표 가져오기',
  intro:
    '회사가 ✎ 칸을 채워 돌려준 자료 요청 표(.xlsx, 시트 6개)를 올립니다. ① 견적-도면 짝·⑤ 실제 원가 → 견적 이력, ② 구매 단가 → 단가 기준, ③ 제작 작업량 → 작업량 기준의 후보 줄(쓰지 않음 상태), ④ 옵션·제어반 → 가격 기준, ⑥ 도면 확인 → 도면 확인표 정답. ✎ 칸이 빈 줄은 답 없음으로 보고 아무것도 바꾸지 않습니다. 보낸 표를 함께 올리면 미리 채운 칸이 바뀐 줄에 경고를 답니다. 줄인 표(3장: ① 견적과 도면 짝 → 견적 이력, ② 제작 작업량 기준 → 작업량 기준과 임률, ③ 단가 없는 구매품·제어반 → 단가 기준)도 같은 곳에 올립니다.',
  historyTitle: '자료 요청 표 업로드 이력',
  sentFile: true,
  alwaysExclude: true,
}

const BATCH_STATUS: Record<BaselineBatchStatus, { text: string; color: string }> = {
  preview: { text: '미리보기', color: 'blue' },
  completed: { text: '완료', color: 'green' },
  cancelled: { text: '취소', color: 'default' },
}
const SHEET_STATUS: Record<BaselineSheetStatus, { text: string; color: string }> = {
  preview: { text: '미리보기', color: 'blue' },
  confirmed: { text: '확정', color: 'green' },
  cancelled: { text: '취소', color: 'default' },
}
const ACTION: Record<string, { text: string; color: string }> = {
  insert: { text: '신규', color: 'green' },
  update: { text: '변경', color: 'gold' },
  unchanged: { text: '동일', color: 'default' },
}
const FILTERS: { value: BaselineRowFilter; label: string }[] = [
  { value: 'all', label: '전체' },
  { value: 'errors', label: '오류' },
  { value: 'warnings', label: '경고' },
  { value: 'changed', label: '신규·변경' },
  { value: 'excluded', label: '제외' },
]

function formatTime(value: string | null): string {
  return value ? dayjs(value).format('YYYY-MM-DD HH:mm:ss') : '-'
}

function UploadCard({ variant, onUploaded }: { variant: Variant; onUploaded: (batch: BaselineBatch) => void }) {
  const me = useMe()
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  const [sentFile, setSentFile] = useState<File | null>(null)
  const [dataSource, setDataSource] = useState<string | undefined>(undefined)
  const [localError, setLocalError] = useState<string | null>(null)

  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData()
      form.append('file', file as File)
      if (sentFile) form.append('sent_file', sentFile)
      form.append('data_source', dataSource ?? '')
      return apiFetch<BaselineBatch>(variant.path, { method: 'POST', body: form })
    },
    onSuccess: (batch) => {
      message.success(`업로드했습니다. 시트별 검증 결과를 확인한 뒤 확정해 주세요(배치 #${batch.id}).`)
      setFile(null)
      setSentFile(null)
      onUploaded(batch)
    },
  })
  const fileList: UploadFile[] = file ? [{ uid: 'selected', name: file.name, status: 'done' }] : []
  const sentList: UploadFile[] = sentFile ? [{ uid: 'sent', name: sentFile.name, status: 'done' }] : []

  return (
    <Card size="small" title={variant.title}>
      <Flex vertical gap={8}>
        <Typography.Text type="secondary">{variant.intro}</Typography.Text>
        <Flex gap={8} wrap align="center">
          <Select
            placeholder="출처 등급 선택(필수)"
            style={{ width: 240 }}
            value={dataSource}
            onChange={setDataSource}
            options={[
              { value: 'synthetic', label: 'synthetic (가상 데이터)' },
              { value: 'real', label: 'real (실제 데이터)' },
            ]}
          />
          <Upload
            accept=".xlsx"
            maxCount={1}
            fileList={fileList}
            beforeUpload={(selected) => {
              if (!selected.name.toLowerCase().endsWith('.xlsx')) {
                setLocalError('xlsx 파일만 올릴 수 있습니다.')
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
            <Button icon={<UploadOutlined />}>{variant.sentFile ? '채운 표 선택' : '파일 선택'}</Button>
          </Upload>
          {variant.sentFile && (
            <Upload
              accept=".xlsx"
              maxCount={1}
              fileList={sentList}
              beforeUpload={(selected) => {
                setSentFile(selected.name.toLowerCase().endsWith('.xlsx') ? selected : null)
                upload.reset()
                return false
              }}
              onRemove={() => setSentFile(null)}
            >
              <Button icon={<UploadOutlined />}>보낸 표 선택(선택 사항)</Button>
            </Upload>
          )}
          <Button type="primary" disabled={!file || !dataSource} loading={upload.isPending} onClick={() => upload.mutate()}>
            업로드·검증
          </Button>
        </Flex>
        <Typography.Text type="secondary">현재 데이터 환경: {me.data_kind} (같은 출처 등급만 올릴 수 있습니다)</Typography.Text>
        {localError && <Alert type="error" showIcon title={localError} />}
        {upload.isError && <Alert type="error" showIcon title={errorMessage(upload.error)} />}
      </Flex>
    </Card>
  )
}

function IssueList({ items, type }: { items: { field: string | null; message: string }[]; type: 'danger' | 'warning' }) {
  return (
    <>
      {items.map((e, i) => (
        <Typography.Text key={i} type={type}>
          {e.field ? `[${e.field}] ` : ''}
          {e.message}
        </Typography.Text>
      ))}
    </>
  )
}

function SheetRows({ variant, batchId, sheet }: { variant: Variant; batchId: number; sheet: BaselineSheet }) {
  const [filter, setFilter] = useState<BaselineRowFilter>(sheet.error_rows > 0 ? 'errors' : 'all')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(50)
  const query = { sheet: sheet.sheet_name, filter, page, page_size: pageSize }
  const rows = useQuery({
    queryKey: [...variant.key, batchId, 'rows', query],
    queryFn: () => apiFetch<Page<BaselineRow>>(`${variant.path}/${batchId}/rows`, { query }),
    placeholderData: keepPreviousData,
  })

  const columns: TableColumnsType<BaselineRow> = [
    { title: sheet.sheet_name === '코드목록' ? '열' : '엑셀 행', dataIndex: 'row_number', width: 70, fixed: 'left' },
    {
      title: '결과',
      key: 'result',
      width: 300,
      fixed: 'left',
      render: (_, r) => (
        <Flex vertical gap={2}>
          <Flex gap={4}>
            {r.excluded && <Tag color="red">제외</Tag>}
            {!r.is_valid && !r.excluded && <Tag color="red">오류</Tag>}
            {r.action && <Tag color={ACTION[r.action].color}>{ACTION[r.action].text}</Tag>}
          </Flex>
          <IssueList items={r.errors} type="danger" />
          <IssueList items={r.warnings} type="warning" />
          {r.changes &&
            Object.entries(r.changes).map(([header, c]) => (
              <Typography.Text key={header} type="secondary">
                {header}: {c.before ?? '(빈 값)'} → {c.after ?? '(빈 값)'}
              </Typography.Text>
            ))}
        </Flex>
      ),
    },
    ...sheet.headers.map((header) => ({
      title: header,
      key: header,
      render: (_: unknown, r: BaselineRow) => {
        const value = r.raw_values[header] ?? ''
        return r.errors.some((e) => e.field === header) ? (
          <Typography.Text type="danger" strong>
            {value || '(빈 값)'}
          </Typography.Text>
        ) : (
          value
        )
      },
    })),
  ]

  return (
    <Flex vertical gap={8}>
      <Segmented<BaselineRowFilter>
        options={FILTERS}
        value={filter}
        onChange={(value) => {
          setFilter(value)
          setPage(1)
        }}
      />
      {rows.isError && <Alert type="error" showIcon title={errorMessage(rows.error)} />}
      <Table<BaselineRow>
        rowKey="row_number"
        size="small"
        columns={columns}
        dataSource={rows.data?.items}
        loading={rows.isFetching}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: '해당하는 행이 없습니다.' }}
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
  )
}

function BatchDetail({ variant, batchId, canWrite }: { variant: Variant; batchId: number; canWrite: boolean }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [selectedSheets, setSelectedSheets] = useState<string[]>([])
  const [excludeErrors, setExcludeErrors] = useState(false)
  const [viewSheet, setViewSheet] = useState<string | null>(null)

  const batch = useQuery({
    queryKey: [...variant.key, batchId],
    queryFn: () => apiFetch<BaselineBatch>(`${variant.path}/${batchId}`),
  })
  // 자료 요청 표를 확정하면 견적 이력·단가·기준이 바뀌므로 그 화면들의 조회도 새로 읽게 한다
  const refresh = () => void queryClient.invalidateQueries({ queryKey: variant.sentFile ? undefined : variant.key })
  const confirm = useMutation({
    mutationFn: () =>
      apiFetch<BaselineBatch>(`${variant.path}/${batchId}/confirm`, {
        method: 'POST',
        body: { sheets: selectedSheets, exclude_error_rows: excludeErrors },
      }),
    onSuccess: () => {
      message.success('선택한 시트를 확정했습니다.')
      setSelectedSheets([])
    },
    onSettled: refresh,
  })
  const cancel = useMutation({
    mutationFn: () => apiFetch<BaselineBatch>(`${variant.path}/${batchId}/cancel`, { method: 'POST' }),
    onSuccess: () => message.success('확정하지 않은 시트를 취소했습니다.'),
    onSettled: refresh,
  })

  if (batch.isPending) {
    return <Card loading size="small" />
  }
  if (batch.isError) {
    return <Alert type="error" showIcon title={errorMessage(batch.error)} />
  }
  const b = batch.data
  const canExclude = b.can_exclude_error_rows || variant.alwaysExclude
  const isPreview = b.status === 'preview'
  const shownSheet = b.sheets.find((s) => s.sheet_name === viewSheet) ?? b.sheets[0]
  const blocked = b.sheets.filter((s) => selectedSheets.includes(s.sheet_name) && s.error_rows > 0)

  const sheetColumns: TableColumnsType<BaselineSheet> = [
    { title: '시트', dataIndex: 'sheet_name' },
    {
      title: '상태',
      dataIndex: 'status',
      render: (_, s) => <Tag color={SHEET_STATUS[s.status].color}>{SHEET_STATUS[s.status].text}</Tag>,
    },
    { title: '전체', dataIndex: 'total_rows' },
    {
      title: '오류',
      dataIndex: 'error_rows',
      render: (v: number) => (v > 0 ? <Typography.Text type="danger">{v}</Typography.Text> : v),
    },
    {
      title: '경고',
      dataIndex: 'warning_rows',
      render: (v: number) => (v > 0 ? <Typography.Text type="warning">{v}</Typography.Text> : v),
    },
    { title: '신규', dataIndex: 'insert_rows' },
    { title: '변경', dataIndex: 'update_rows' },
    { title: '동일', dataIndex: 'unchanged_rows' },
    { title: '제외', dataIndex: 'excluded_rows' },
    { title: '확정', key: 'confirmed', render: (_, s) => (s.confirmed_at ? `${s.confirmed_by_login_id ?? '-'} · ${formatTime(s.confirmed_at)}` : '-') },
  ]

  return (
    <Card
      size="small"
      title={`배치 #${b.id} 검증 결과`}
      extra={
        canWrite &&
        isPreview && (
          <Flex gap={8} align="center" wrap>
            {canExclude && (
              <Checkbox checked={excludeErrors} onChange={(e) => setExcludeErrors(e.target.checked)}>
                오류 행 제외하고 확정
              </Checkbox>
            )}
            <Popconfirm
              title={`선택한 시트 ${selectedSheets.length}개를 확정할까요?`}
              description="확정 전에 서버가 다시 검증합니다. 확정 순서는 서버가 참조 순서대로 정합니다."
              onConfirm={() => confirm.mutate()}
              disabled={selectedSheets.length === 0 || (blocked.length > 0 && !excludeErrors)}
            >
              <Button
                type="primary"
                disabled={selectedSheets.length === 0 || (blocked.length > 0 && !excludeErrors)}
                loading={confirm.isPending}
              >
                선택 시트 확정
              </Button>
            </Popconfirm>
            <Popconfirm title="확정하지 않은 시트를 모두 취소할까요?" onConfirm={() => cancel.mutate()}>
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
            { key: 'source', label: '출처 등급', children: <DataSourceTag source={b.data_source} /> },
            {
              key: 'status',
              label: '상태',
              children: <Tag color={BATCH_STATUS[b.status].color}>{BATCH_STATUS[b.status].text}</Tag>,
            },
            { key: 'uploaded', label: '업로드', children: `${b.uploaded_by_login_id ?? '-'} · ${formatTime(b.uploaded_at)}` },
            { key: 'sha', label: 'SHA-256', children: <Typography.Text code>{b.file_sha256.slice(0, 16)}…</Typography.Text> },
            {
              key: 'skipped',
              label: '가져오지 않은 시트',
              children: b.skipped_sheets.length ? b.skipped_sheets.map((s) => `${s.sheet} (${s.reason})`).join(', ') : '-',
            },
            ...(variant.sentFile
              ? [
                  {
                    key: 'sent',
                    label: '보낸 표와 대조',
                    children: b.sent_file_compared
                      ? '대조함 — 미리 채운 칸이 바뀐 줄은 "경고"에 나옵니다'
                      : '대조하지 않음(보낸 표를 함께 올리지 않았습니다)',
                  },
                ]
              : []),
          ]}
        />
        {!b.prices_visible && (
          <Alert type="info" showIcon title="단가·견적 금액·원가 열은 열람 권한이 없어 가려져 있습니다." />
        )}
        {blocked.length > 0 && !excludeErrors && (
          <Alert
            type="warning"
            showIcon
            title={`오류 행이 있는 시트(${blocked.map((s) => s.sheet_name).join(', ')})는 확정할 수 없습니다.${
              canExclude ? ' "오류 행 제외하고 확정"을 선택하면 오류 행을 빼고 확정합니다.' : ''
            }`}
          />
        )}
        {confirm.isError && <Alert type="error" showIcon title={errorMessage(confirm.error)} />}
        {cancel.isError && <Alert type="error" showIcon title={errorMessage(cancel.error)} />}
        <Table<BaselineSheet>
          rowKey="sheet_name"
          size="small"
          columns={sheetColumns}
          dataSource={b.sheets}
          pagination={false}
          rowSelection={
            canWrite && isPreview
              ? {
                  selectedRowKeys: selectedSheets,
                  onChange: (keys) => setSelectedSheets(keys.map(String)),
                  getCheckboxProps: (s) => ({ disabled: s.status !== 'preview' }),
                }
              : undefined
          }
          onRow={(s) => ({ onClick: () => setViewSheet(s.sheet_name), style: { cursor: 'pointer' } })}
          rowClassName={(s) => (s.sheet_name === shownSheet?.sheet_name ? 'ant-table-row-selected' : '')}
        />
        {shownSheet && (
          <>
            <Typography.Title level={5}>{shownSheet.sheet_name} 행 (시트 행을 눌러 바꿉니다)</Typography.Title>
            <SheetRows key={`${shownSheet.sheet_name}-${shownSheet.status}`} variant={variant} batchId={b.id} sheet={shownSheet} />
          </>
        )}
      </Flex>
    </Card>
  )
}

export function BaselineImportPage() {
  return <ImportPage variant={BASELINE} />
}

export function RequestImportPage() {
  return <ImportPage variant={REQUEST} />
}

function ImportPage({ variant }: { variant: Variant }) {
  const me = useMe()
  const canWrite = me.permissions.HUB === 'write'
  const queryClient = useQueryClient()
  const [selected, setSelected] = useState<number | null>(null)
  const [page, setPage] = useState(1)
  const history = useQuery({
    queryKey: [...variant.key, 'list', page],
    queryFn: () => apiFetch<Page<BaselineBatchSummary>>(variant.path, { query: { page, page_size: 10 } }),
    placeholderData: keepPreviousData,
  })
  const columns: TableColumnsType<BaselineBatchSummary> = [
    { title: '배치', dataIndex: 'id', width: 70, render: (id: number) => `#${id}` },
    { title: '파일', dataIndex: 'file_name' },
    { title: '출처', dataIndex: 'data_source', render: (_, b) => <DataSourceTag source={b.data_source} /> },
    {
      title: '상태',
      dataIndex: 'status',
      render: (_, b) => <Tag color={BATCH_STATUS[b.status].color}>{BATCH_STATUS[b.status].text}</Tag>,
    },
    { title: '시트', dataIndex: 'sheet_count' },
    { title: '전체 행', dataIndex: 'total_rows' },
    {
      title: '오류 행',
      dataIndex: 'error_rows',
      render: (v: number) => (v > 0 ? <Typography.Text type="danger">{v}</Typography.Text> : v),
    },
    { title: '업로더', dataIndex: 'uploaded_by_login_id' },
    { title: '업로드 시각', dataIndex: 'uploaded_at', render: (v: string) => formatTime(v) },
  ]

  return (
    <Flex vertical gap={16}>
      {canWrite ? (
        <UploadCard
          variant={variant}
          onUploaded={(batch) => {
            setSelected(batch.id)
            setPage(1)
            void queryClient.invalidateQueries({ queryKey: variant.key })
          }}
        />
      ) : (
        <Alert type="info" showIcon title="업로드·확정·취소는 관리자만 할 수 있습니다. 이력과 검증 결과는 조회할 수 있습니다." />
      )}
      {selected !== null && <BatchDetail key={selected} variant={variant} batchId={selected} canWrite={canWrite} />}
      <Card size="small" title={variant.historyTitle}>
        {history.isError && <Alert type="error" showIcon title={errorMessage(history.error)} />}
        <Table<BaselineBatchSummary>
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
  )
}
