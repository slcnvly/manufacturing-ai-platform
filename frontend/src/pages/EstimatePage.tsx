// 견적 작성 화면 (QTE-03): 추정값으로 견적이 끝까지 나오고, 사람이 확인·수정한 뒤 확정한다.
// - 묶음·칸·말은 서버의 회사 견적 도구(/qte/estimate-kit)가 준다. 이 화면에는 회사별 값이 없다.
// - 값의 상태: 확실(표시 없음) / 추정(노랑 + "추정") / 없음(빨강 + "없음", 0으로 계산).
// - 칸을 고치면 바로 저장하고(자동 임시 저장) 합계를 다시 받는다. 확정은 따로 한다.
// - 왼쪽 견적서 본문, 오른쪽 근거·도면 미리보기, 아래 확인 필요 사항.
import { DownloadOutlined, PlusOutlined, PrinterOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  App,
  Button,
  Card,
  Col,
  Descriptions,
  Empty,
  Flex,
  Image,
  Input,
  InputNumber,
  Popconfirm,
  Row,
  Select,
  Space,
  Steps,
  Table,
  Tag,
  Timeline,
  Typography,
} from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { ApiError, apiFetch, apiFetchBlob, errorMessage } from '../api/client'
import type { DataKind } from '../api/types'
import { DataSourceTag } from '../components/DataSourceTag'

type State = 'sure' | 'estimated' | 'missing'

interface KitColumn {
  field: string
  label: string
  kind: 'number' | 'money' | 'text' | 'choice'
  unit: string
  derived: boolean
  readonly: boolean
  choices: Record<string, string>
}
interface KitSection {
  key: string
  label: string
  hint: string
  addable: boolean
  columns: KitColumn[]
}
interface Kit {
  source_types: Record<string, string>
  sections: KitSection[]
  state_labels: Record<string, string>
  origin_labels: Record<string, string>
  document_title: string
  summary_first: boolean
  history_days: number
  min_basis_count: number
}
interface SourceOption {
  source_id: number
  label: string
  detail: string
}
interface Basis {
  method_label?: string
  count?: number
  min?: string
  max?: string
  sources?: string[]
  weak?: boolean
}
interface Cell {
  id: number
  field: string
  kind: string
  value: string | null
  text_value: string | null
  state: State
  origin: string
  reason: string | null
  basis: Basis | null
  accepted: boolean
}
interface Line {
  line_key: string
  cells: Cell[]
  derived: Record<string, string>
  amount: string | null
}
interface CheckItem {
  no: number
  value_id: number
  what: string
  state: State
  why: string
  current: string
  basis: string
  accepted: boolean
}
interface Estimate {
  id: number
  estimate_no: string
  revision: number
  source_label: string | null
  title: string
  customer_name: string | null
  quote_date: string
  status: 'draft' | 'confirmed'
  is_final: boolean
  total_amount: string
  estimated_count: number
  missing_count: number
  open_count: number
  summary_text: string
  notes: string[]
  data_source: DataKind
  updated_at: string
  sections: { key: string; lines: Line[] }[] | null
  summary: { key: string; label: string; amount: string; strong: boolean }[] | null
  checklist: CheckItem[] | null
  blockers: string[] | null
  drawings: SourceOption[] | null
}
interface EditRow {
  id: number
  line_key: string
  field: string
  action: string
  old_value: string | null
  new_value: string | null
  old_text: string | null
  new_text: string | null
  user_name: string
  created_at: string
}

const LIST_KEY = ['qte', 'estimates'] as const
const STATE_COLOR: Record<State, { background: string; tag: string }> = {
  sure: { background: 'transparent', tag: 'default' },
  estimated: { background: '#fffbe6', tag: 'gold' },
  missing: { background: '#fff1f0', tag: 'red' },
}
const ACTION: Record<string, string> = {
  edit: '고침',
  zero_ok: '0이 맞음',
  accept: '추천값 그대로 씀',
  add_line: '줄 더함',
  remove_line: '줄 뺌',
}
// 인쇄(PDF로 저장)할 때는 견적서 본문만 남긴다
const PRINT_STYLE = `
.estimate-number input { text-align: right; }
@media print {
  .ant-layout-sider, .ant-layout-header, .estimate-no-print { display: none !important; }
  .estimate-print { width: 100% !important; max-width: 100% !important; flex: 0 0 100% !important; }
  .estimate-cell { background: transparent !important; }
}`

function money(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '-'
  return Math.round(Number(value)).toLocaleString('ko-KR')
}

function numberText(value: string | null | undefined): string {
  if (value === null || value === undefined) return '-'
  return Number(value).toLocaleString('ko-KR', { maximumFractionDigits: 3 })
}

function saveFile(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function StateTag({ cell }: { cell: Cell }) {
  if (cell.state === 'sure') return null
  const label = cell.state === 'missing' ? '없음' : cell.accepted ? '추정·확인' : '추정'
  return (
    <Tag color={STATE_COLOR[cell.state].tag} style={{ marginInlineEnd: 0 }}>
      {label}
      {cell.basis?.weak ? ' · 근거 적음' : ''}
    </Tag>
  )
}

interface CellProps {
  cell: Cell
  column: KitColumn
  locked: boolean
  busy: boolean
  onSave: (cell: Cell, body: { value?: string; text_value?: string }) => void
  onZero: (cell: Cell) => void
  onFocus: (cell: Cell) => void
}

// 칸 하나. 누르면 바로 고칠 수 있고, 칸을 벗어나거나 Enter를 누르면 저장한다.
function ValueCell({ cell, column, locked, busy, onSave, onZero, onFocus }: CellProps) {
  const fixed = locked || column.readonly
  const numeric = column.kind === 'number' || column.kind === 'money'
  const commitNumber = (raw: string) => {
    const text = raw.replace(/,/g, '').trim()
    if (text === '' || Number.isNaN(Number(text))) return
    // 값이 그대로면 저장하지 않는다(칸에 들어갔다 나오기만 해도 "사람이 넣음"이 되면 안 된다)
    if (cell.value !== null && Number(text) === Number(cell.value)) return
    onSave(cell, { value: text })
  }
  const commitText = (raw: string) => {
    const text = raw.trim()
    if (text && text !== cell.text_value) onSave(cell, { text_value: text })
  }
  let body
  if (fixed) {
    const text = numeric
      ? column.kind === 'money'
        ? money(cell.value)
        : numberText(cell.value)
      : (column.choices[cell.text_value ?? ''] ?? cell.text_value ?? '-')
    body = <span>{text}</span>
  } else if (column.kind === 'choice') {
    body = (
      <Select
        size="small"
        variant="borderless"
        value={cell.text_value ?? undefined}
        disabled={busy}
        style={{ minWidth: 140 }}
        options={Object.entries(column.choices).map(([value, label]) => ({ value, label }))}
        onFocus={() => onFocus(cell)}
        onChange={(value) => onSave(cell, { text_value: value })}
        aria-label={column.label}
      />
    )
  } else if (column.kind === 'text') {
    body = (
      <Input
        key={`${cell.id}:${cell.text_value}`}
        size="small"
        variant="borderless"
        defaultValue={cell.text_value ?? ''}
        onFocus={() => onFocus(cell)}
        onBlur={(e) => commitText(e.target.value)}
        onPressEnter={(e) => commitText((e.target as HTMLInputElement).value)}
        aria-label={column.label}
      />
    )
  } else {
    body = (
      <InputNumber<string>
        key={`${cell.id}:${cell.value}:${cell.state}`}
        size="small"
        variant="borderless"
        controls={false}
        stringMode
        min="0"
        defaultValue={cell.value === null ? undefined : String(Number(cell.value))}
        placeholder={cell.state === 'missing' ? '값 넣기' : undefined}
        formatter={(v) => (v === undefined || v === '' ? '' : Number(v).toLocaleString('ko-KR', { maximumFractionDigits: 4 }))}
        parser={(v) => (v ?? '').replace(/,/g, '')}
        style={{ width: '100%' }}
        className="estimate-number"
        onFocus={() => onFocus(cell)}
        onBlur={(e) => commitNumber(e.target.value)}
        onPressEnter={(e) => commitNumber((e.target as HTMLInputElement).value)}
        aria-label={column.label}
      />
    )
  }
  return (
    <Flex
      id={`estimate-cell-${cell.id}`}
      className="estimate-cell"
      align="center"
      justify={numeric ? 'flex-end' : 'flex-start'}
      gap={4}
      style={{ background: STATE_COLOR[cell.state].background, padding: '2px 4px', borderRadius: 4, textAlign: numeric ? 'right' : 'left' }}
      onClick={() => onFocus(cell)}
      data-state={cell.state}
    >
      <div style={{ flex: 1, minWidth: 0 }}>{body}</div>
      <StateTag cell={cell} />
      {cell.state === 'missing' && numeric && !fixed && (
        <Button size="small" type="link" disabled={busy} onClick={() => onZero(cell)} className="estimate-no-print">
          0이 맞음
        </Button>
      )}
    </Flex>
  )
}

function DrawingPreview({ file }: { file: SourceOption }) {
  const [url, setUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let alive = true
    let made: string | null = null
    apiFetchBlob(`/qte/cad-files/${file.source_id}/preview`)
      .then((blob) => {
        made = URL.createObjectURL(blob)
        if (alive) setUrl(made)
      })
      .catch(() => alive && setFailed(true))
    return () => {
      alive = false
      if (made) URL.revokeObjectURL(made)
    }
  }, [file.source_id])
  return (
    <Flex vertical gap={4}>
      <Typography.Text type="secondary">{file.label}</Typography.Text>
      {/* 작은 그림은 선이 가늘어 잘 안 보인다. 누르면 크게 본다 */}
      {url && <Image src={url} alt={`도면 미리보기 ${file.label}`} width="100%" style={{ border: '1px solid #f0f0f0', background: '#fff' }} />}
      {url && <Typography.Text type="secondary">그림을 누르면 크게 봅니다.</Typography.Text>}
      {failed && <Typography.Text type="secondary">미리보기를 만들 수 없는 도면입니다.</Typography.Text>}
    </Flex>
  )
}

function NewEstimate({ kit, onCreated }: { kit: Kit; onCreated: (estimate: Estimate) => void }) {
  const { message } = App.useApp()
  const types = Object.keys(kit.source_types)
  const [sourceType, setSourceType] = useState(types[0])
  const [sourceId, setSourceId] = useState<number | null>(null)
  const sources = useQuery({
    queryKey: ['qte', 'estimate-sources', sourceType],
    queryFn: () => apiFetch<{ items: SourceOption[] }>('/qte/estimate-sources', { query: { source_type: sourceType } }),
  })
  const create = useMutation({
    mutationFn: () => apiFetch<Estimate>('/qte/estimates', { method: 'POST', body: { source_type: sourceType, source_id: sourceId } }),
    onSuccess: (made) => {
      message.success(`견적 ${made.estimate_no}을 만들었습니다. ${made.summary_text}`)
      onCreated(made)
    },
    onError: (error) => message.error(errorMessage(error)),
  })
  return (
    <Space wrap>
      {types.length > 1 && (
        <Select
          value={sourceType}
          onChange={(value) => {
            setSourceType(value)
            setSourceId(null)
          }}
          options={types.map((value) => ({ value, label: kit.source_types[value] }))}
        />
      )}
      <Select
        showSearch
        optionFilterProp="label"
        placeholder={`${kit.source_types[sourceType]} 고르기`}
        style={{ minWidth: 320 }}
        loading={sources.isLoading}
        value={sourceId}
        onChange={setSourceId}
        options={(sources.data?.items ?? []).map((o) => ({ value: o.source_id, label: o.detail ? `${o.label} (${o.detail})` : o.label }))}
        notFoundContent="견적을 시작할 자료가 없습니다."
        aria-label="견적을 시작할 자료"
      />
      <Button type="primary" icon={<PlusOutlined />} disabled={sourceId === null} loading={create.isPending} onClick={() => create.mutate()}>
        견적 작성 시작
      </Button>
    </Space>
  )
}

export function EstimatePage() {
  const { message } = App.useApp()
  const client = useQueryClient()
  const [params, setParams] = useSearchParams()
  const selectedId = params.get('estimate') ? Number(params.get('estimate')) : null
  const [focused, setFocused] = useState<number | null>(null)
  const kit = useQuery({ queryKey: ['qte', 'estimate-kit'], queryFn: () => apiFetch<Kit>('/qte/estimate-kit'), retry: false })
  const list = useQuery({
    queryKey: LIST_KEY,
    queryFn: () => apiFetch<{ items: Estimate[] }>('/qte/estimates'),
    enabled: kit.isSuccess,
  })
  const detailKey = ['qte', 'estimate', selectedId] as const
  const detail = useQuery({
    queryKey: detailKey,
    queryFn: () => apiFetch<Estimate>(`/qte/estimates/${selectedId}`),
    enabled: kit.isSuccess && selectedId !== null,
  })
  const edits = useQuery({
    queryKey: ['qte', 'estimate-edits', selectedId, detail.data?.updated_at],
    queryFn: () => apiFetch<{ items: EditRow[] }>(`/qte/estimates/${selectedId}/edits`),
    enabled: detail.isSuccess,
  })
  const open = (id: number | null) => {
    setFocused(null)
    setParams(id === null ? {} : { estimate: String(id) })
  }
  const applied = (estimate: Estimate) => {
    client.setQueryData(['qte', 'estimate', estimate.id], estimate)
    void client.invalidateQueries({ queryKey: LIST_KEY })
  }
  const change = useMutation({
    mutationFn: (request: { path: string; method?: 'POST' | 'PATCH'; body?: unknown }) =>
      apiFetch<Estimate>(`/qte/estimates/${selectedId}${request.path}`, { method: request.method ?? 'POST', body: request.body }),
    onSuccess: applied,
    onError: (error) => {
      message.error(errorMessage(error))
      void client.invalidateQueries({ queryKey: detailKey })
    },
  })
  const revise = useMutation({
    mutationFn: () => apiFetch<Estimate>(`/qte/estimates/${selectedId}/revise`, { method: 'POST' }),
    onSuccess: (made) => {
      applied(made)
      open(made.id)
      message.success(`판 ${made.revision}을 만들었습니다.`)
    },
    onError: (error) => message.error(errorMessage(error)),
  })
  const download = useMutation({
    mutationFn: async (name: 'checklist' | 'document') => {
      saveFile(await apiFetchBlob(`/qte/estimates/${selectedId}/${name}.xlsx`), `${name}_${detail.data?.estimate_no ?? selectedId}.xlsx`)
    },
    onError: (error) => message.error(errorMessage(error)),
  })

  if (kit.isError) {
    const forbidden = kit.error instanceof ApiError && kit.error.status === 403
    return <Alert type={forbidden ? 'warning' : 'info'} showIcon title={errorMessage(kit.error)} />
  }
  if (!kit.data) return null
  const k = kit.data
  const e = detail.data
  const locked = e?.status !== 'draft'
  const cells = new Map<number, { cell: Cell; column: KitColumn | undefined; section: KitSection }>()
  for (const section of e?.sections ?? []) {
    const layout = k.sections.find((s) => s.key === section.key)
    if (!layout) continue
    for (const line of section.lines) {
      for (const cell of line.cells) {
        cells.set(cell.id, { cell, column: layout.columns.find((c) => c.field === cell.field), section: layout })
      }
    }
  }
  const openItems = (e?.checklist ?? []).filter((i) => i.state === 'missing' || !i.accepted)
  const goTo = (valueId: number) => {
    setFocused(valueId)
    const element = document.getElementById(`estimate-cell-${valueId}`)
    element?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    element?.querySelector<HTMLElement>('input, .ant-select-selector')?.focus()
  }
  const next = () => {
    if (openItems.length === 0) return
    const index = openItems.findIndex((i) => i.value_id === focused)
    goTo(openItems[(index + 1) % openItems.length].value_id)
  }
  const cellProps = {
    locked,
    busy: change.isPending,
    onSave: (cell: Cell, body: { value?: string; text_value?: string }) =>
      change.mutate({ path: `/values/${cell.id}`, method: 'PATCH', body }),
    onZero: (cell: Cell) => change.mutate({ path: `/values/${cell.id}/zero-ok` }),
    onFocus: (cell: Cell) => setFocused(cell.id),
  }

  const sectionCards = (e?.sections ?? []).map((section) => {
    const layout = k.sections.find((s) => s.key === section.key)
    if (!layout || (section.lines.length === 0 && !layout.addable)) return null
    const columns: TableColumnsType<Line> = layout.columns.map((column) => {
      const numeric = column.kind === 'number' || column.kind === 'money'
      return {
        title: column.unit ? `${column.label}(${column.unit})` : column.label,
        key: column.field,
        align: numeric ? 'right' : 'left',
        // 이름 칸은 넓게(품명이 잘리지 않게), 단위 칸은 좁게. 나머지는 남는 폭을 나눠 쓴다
        width: column.field === 'name' ? '28%' : column.field === 'unit' ? 70 : undefined,
        render: (_, line) => {
          if (column.derived) {
            const value = column.field === 'amount' ? line.amount : line.derived[column.field]
            return <span style={{ fontVariantNumeric: 'tabular-nums' }}>{column.kind === 'money' ? money(value) : numberText(value)}</span>
          }
          const cell = line.cells.find((c) => c.field === column.field)
          return cell ? <ValueCell cell={cell} column={column} {...cellProps} /> : null
        },
      }
    })
    if (layout.addable && !locked) {
      columns.push({
        title: '',
        key: 'remove',
        width: 60,
        className: 'estimate-no-print',
        render: (_, line) => (
          <Popconfirm title="이 줄을 뺄까요?" okText="뺌" cancelText="취소" onConfirm={() => change.mutate({ path: '/lines/remove', body: { line_key: line.line_key } })}>
            <Button size="small" type="link" danger>
              빼기
            </Button>
          </Popconfirm>
        ),
      })
    }
    return (
      <Card
        key={section.key}
        size="small"
        title={layout.label}
        extra={
          layout.addable && !locked ? (
            <Button size="small" icon={<PlusOutlined />} className="estimate-no-print" onClick={() => change.mutate({ path: '/lines', body: { section: section.key } })}>
              줄 더하기
            </Button>
          ) : null
        }
      >
        {layout.hint && <Typography.Paragraph type="secondary">{layout.hint}</Typography.Paragraph>}
        <Table<Line> size="small" rowKey="line_key" pagination={false} columns={columns} dataSource={section.lines} locale={{ emptyText: '줄이 없습니다.' }} tableLayout="fixed" />
      </Card>
    )
  })
  const summaryCard = e?.summary && (
    <Card key="summary" size="small" title="합계">
      <table style={{ width: '100%', borderCollapse: 'collapse' }} aria-label="합계 표">
        <tbody>
          {e.summary.map((row) => (
            <tr key={row.key} style={{ borderTop: row.strong ? '1px solid #d9d9d9' : undefined, fontWeight: row.strong ? 600 : 400 }}>
              <td style={{ padding: '4px 8px' }}>{row.label}</td>
              <td style={{ padding: '4px 8px', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{money(row.amount)} 원</td>
            </tr>
          ))}
        </tbody>
      </table>
      <Typography.Text type={e.missing_count > 0 ? 'danger' : e.estimated_count > 0 ? 'warning' : 'secondary'} data-testid="estimate-summary-text">
        {e.summary_text}
      </Typography.Text>
    </Card>
  )
  const focusedCell = focused === null ? undefined : cells.get(focused)
  // 한꺼번에 확인한 줄은 건수만 보여 준다(고친 기록이 묻히지 않게)
  const editRows = (edits.data?.items ?? []).filter((row) => row.action !== 'accept')
  const acceptCount = (edits.data?.items ?? []).length - editRows.length
  const listColumns: TableColumnsType<Estimate> = [
    { title: '견적번호', key: 'no', render: (_, r) => `${r.estimate_no} (판 ${r.revision})` },
    { title: '건명', dataIndex: 'title' },
    { title: '받는 곳', key: 'customer', render: (_, r) => r.customer_name ?? '-' },
    { title: '견적일', dataIndex: 'quote_date', width: 110 },
    {
      title: '상태',
      key: 'status',
      width: 150,
      render: (_, r) => (
        <Space size={4}>
          {r.status === 'draft' ? <Tag color="blue">작성 중</Tag> : <Tag color="green">확정</Tag>}
          {r.is_final && <Tag color="green">최종</Tag>}
        </Space>
      ),
    },
    { title: '확인 필요', key: 'open', width: 170, render: (_, r) => (r.estimated_count + r.missing_count === 0 ? '-' : `추정 ${r.estimated_count} · 없음 ${r.missing_count}`) },
    { title: '합계(원)', key: 'total', align: 'right', width: 140, render: (_, r) => money(r.total_amount) },
  ]

  return (
    <Flex vertical gap={16}>
      <style>{PRINT_STYLE}</style>
      <Card size="small" title="견적 작성" className="estimate-no-print" extra={<NewEstimate kit={k} onCreated={(made) => { applied(made); open(made.id) }} />}>
        <Table<Estimate>
          size="small"
          rowKey="id"
          loading={list.isLoading}
          columns={listColumns}
          dataSource={list.data?.items ?? []}
          pagination={{ pageSize: 5, hideOnSinglePage: true }}
          locale={{ emptyText: '작성한 견적이 없습니다. 위에서 자료를 골라 시작하세요.' }}
          onRow={(row) => ({ onClick: () => open(row.id), style: { cursor: 'pointer', background: row.id === selectedId ? '#e6f4ff' : undefined } })}
        />
      </Card>
      {detail.isError && <Alert type="error" showIcon title={errorMessage(detail.error)} />}
      {e && (
        <>
          <Card size="small" className="estimate-no-print">
            <Steps
              size="small"
              current={e.status === 'confirmed' ? 3 : 2}
              items={[
                { title: '자료 올림', content: e.source_label ?? undefined },
                { title: '값 읽음' },
                { title: e.status === 'confirmed' ? '확인 끝' : `확인 필요 ${openItems.length}건`, status: e.status === 'confirmed' || openItems.length === 0 ? 'finish' : 'process' },
                { title: e.status === 'confirmed' ? (e.is_final ? '확정(최종)' : '확정') : '확정' },
              ]}
            />
          </Card>
          <Flex justify="space-between" align="center" wrap gap={8}>
            <Space wrap>
              <Typography.Title level={4} style={{ margin: 0 }}>
                {k.document_title}
              </Typography.Title>
              <Typography.Text strong>
                {e.estimate_no} · 판 {e.revision}
              </Typography.Text>
              {e.status === 'draft' ? <Tag color="blue">작성 중(자동 저장)</Tag> : <Tag color="green">확정</Tag>}
              {e.is_final && <Tag color="green">최종</Tag>}
              <DataSourceTag source={e.data_source} />
            </Space>
            <Space wrap className="estimate-no-print">
              {!locked && (
                <>
                  <Button onClick={next} disabled={openItems.length === 0}>
                    다음 확인할 칸으로 ({openItems.length})
                  </Button>
                  <Button onClick={() => change.mutate({ path: '/accept-estimated' })} disabled={!openItems.some((i) => i.state === 'estimated')} loading={change.isPending}>
                    추천값 그대로 씀(추정 한꺼번에 확인)
                  </Button>
                  <Button type="primary" disabled={(e.blockers ?? []).length > 0} loading={change.isPending} onClick={() => change.mutate({ path: '/confirm' })}>
                    확정
                  </Button>
                </>
              )}
              {locked && (
                <Button onClick={() => revise.mutate()} loading={revise.isPending}>
                  새 판 만들기
                </Button>
              )}
              <Button icon={<PrinterOutlined />} onClick={() => window.print()}>
                인쇄(PDF로 저장)
              </Button>
              <Button icon={<DownloadOutlined />} onClick={() => download.mutate('document')} loading={download.isPending}>
                엑셀
              </Button>
            </Space>
          </Flex>
          {e.data_source === 'synthetic' && <Alert type="info" showIcon className="estimate-no-print" title="가상 데이터: 가상 단가와 가상 견적 이력으로 만든 견적입니다. 실제 견적이 아닙니다." />}
          {!locked && (e.blockers ?? []).map((text) => <Alert key={text} type="warning" showIcon className="estimate-no-print" title={text} />)}
          {e.notes.length > 0 && (
            <Alert type="info" showIcon className="estimate-no-print" title="자료를 읽을 때의 알림" description={e.notes.map((n) => <div key={n}>{n}</div>)} />
          )}
          <Row gutter={16}>
            <Col xs={24} xl={18} className="estimate-print">
              <Flex vertical gap={12}>
                <Descriptions size="small" column={3} bordered items={[
                  { key: 'title', label: '건명', children: e.title },
                  { key: 'customer', label: '받는 곳', children: e.customer_name ?? '-' },
                  { key: 'date', label: '견적일', children: e.quote_date },
                ]} />
                {k.summary_first ? [summaryCard, ...sectionCards] : [...sectionCards, summaryCard]}
              </Flex>
            </Col>
            <Col xs={24} xl={6} className="estimate-no-print">
              <Flex vertical gap={12}>
                <Card size="small" title="근거">
                  {!focusedCell && <Typography.Text type="secondary">칸을 누르면 그 값의 근거가 보입니다.</Typography.Text>}
                  {focusedCell && (
                    <Flex vertical gap={8}>
                      <Typography.Text strong>
                        {focusedCell.section.label} · {focusedCell.column?.label ?? focusedCell.cell.field}
                      </Typography.Text>
                      <Space size={4}>
                        <Tag color={STATE_COLOR[focusedCell.cell.state].tag}>{k.state_labels[focusedCell.cell.state]}</Tag>
                        <Tag>{k.origin_labels[focusedCell.cell.origin] ?? focusedCell.cell.origin}</Tag>
                      </Space>
                      {focusedCell.cell.reason && <Typography.Text>{focusedCell.cell.reason}</Typography.Text>}
                      {focusedCell.cell.basis && (
                        <Descriptions size="small" column={1} items={[
                          { key: 'method', label: '방법', children: focusedCell.cell.basis.method_label ?? '-' },
                          { key: 'count', label: '지난 견적', children: `${focusedCell.cell.basis.count ?? 0}건${focusedCell.cell.basis.weak ? ` (기준 ${k.min_basis_count}건보다 적음)` : ''}` },
                          { key: 'range', label: '범위', children: `${numberText(focusedCell.cell.basis.min)} ~ ${numberText(focusedCell.cell.basis.max)}` },
                          { key: 'sources', label: '견적번호', children: (focusedCell.cell.basis.sources ?? []).join(', ') || '-' },
                        ]} />
                      )}
                      {focusedCell.cell.basis?.weak && <Alert type="warning" showIcon title="근거 건수가 적습니다. 값을 꼭 확인해 주세요." />}
                    </Flex>
                  )}
                </Card>
                <Card size="small" title="도면 미리보기">
                  {(e.drawings ?? []).length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="이어진 도면이 없습니다." />}
                  <Flex vertical gap={12}>
                    {(e.drawings ?? []).slice(0, 3).map((file) => (
                      <DrawingPreview key={file.source_id} file={file} />
                    ))}
                  </Flex>
                </Card>
                <Card size="small" title="고친 기록">
                  {editRows.length === 0 && acceptCount === 0 && <Typography.Text type="secondary">아직 고친 값이 없습니다.</Typography.Text>}
                  {acceptCount > 0 && <Typography.Paragraph type="secondary">추천값 그대로 씀: {acceptCount}건</Typography.Paragraph>}
                  <Timeline
                    items={editRows.slice(0, 15).map((row) => ({
                      key: row.id,
                      content: (
                        <span>
                          {dayjs(row.created_at).format('MM-DD HH:mm')} · {row.user_name} · {ACTION[row.action] ?? row.action}
                          {row.action === 'edit' && ` · ${row.old_text ?? numberText(row.old_value)} → ${row.new_text ?? numberText(row.new_value)}`}
                        </span>
                      ),
                    }))}
                  />
                </Card>
              </Flex>
            </Col>
          </Row>
          <Card
            size="small"
            title={`확인 필요 사항 ${(e.checklist ?? []).length}건`}
            className="estimate-no-print"
            extra={
              <Button size="small" icon={<DownloadOutlined />} onClick={() => download.mutate('checklist')}>
                엑셀 내려받기
              </Button>
            }
          >
            <Table<CheckItem>
              size="small"
              rowKey="value_id"
              pagination={false}
              dataSource={e.checklist ?? []}
              locale={{ emptyText: '확인할 것이 없습니다.' }}
              onRow={(row) => ({ onClick: () => goTo(row.value_id), style: { cursor: 'pointer' } })}
              columns={[
                { title: '번호', dataIndex: 'no', width: 60 },
                { title: '무엇이', dataIndex: 'what' },
                {
                  title: '상태',
                  key: 'state',
                  width: 130,
                  render: (_, r) => <Tag color={STATE_COLOR[r.state].tag}>{r.state === 'missing' ? '없음' : r.accepted ? '추정·확인' : '추정'}</Tag>,
                },
                { title: '왜 확실하지 않은지', dataIndex: 'why' },
                { title: '지금 넣은 값', dataIndex: 'current', align: 'right', width: 150 },
                { title: '근거', dataIndex: 'basis' },
              ]}
            />
          </Card>
        </>
      )}
    </Flex>
  )
}
