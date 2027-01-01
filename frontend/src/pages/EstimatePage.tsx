// 견적 작성 화면 (QTE-03): 추정값으로 견적이 끝까지 나오고, 사람이 확인·수정한 뒤 확정한다.
// - 묶음·칸·말은 서버의 회사 견적 도구(/qte/estimate-kit)가 준다. 이 화면에는 회사별 값이 없다.
// - 값의 상태: 확실(표시 없음, 회사 기준표 값은 "회사 기준") / 추정(노랑 + "추정") / 없음(빨강 + "없음", 0으로 계산). 빨강은 없음에만 쓴다.
// - 칸을 고치면 바로 저장하고(자동 임시 저장) 합계를 다시 받는다. 확정은 따로 한다.
// - 왼쪽 견적서 본문(머리 칸, 합계, 명세). 오른쪽은 화면을 내려도 따라온다: 합계, 확인 필요 묶음, 도면, 고친 기록.
// - 같은 종류·같은 이유의 확인 항목은 한 묶음이다. 묶음 단위로 확인하거나 값을 한 번에 넣는다.
import { DeleteOutlined, DownloadOutlined, PlusOutlined, PrinterOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  App,
  AutoComplete,
  Button,
  Card,
  Col,
  DatePicker,
  Empty,
  Flex,
  Image,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Popover,
  Row,
  Select,
  Space,
  Steps,
  Table,
  Tag,
  Timeline,
  Tooltip,
  Typography,
} from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router'
import { ApiError, apiFetch, apiFetchBlob, errorMessage } from '../api/client'
import type { DataKind } from '../api/types'
import { AlreadyExistsModal, alreadyExists } from '../components/AlreadyExists'
import { CaseChain } from '../components/CaseChain'
import { type FirstStep, FirstStepAlert } from '../components/FirstStepAlert'
import { useLeaveGuard } from '../components/leaveGuard'
import { ListSummary } from '../components/ListSummary'

type State = 'sure' | 'estimated' | 'missing'

interface KitColumn {
  field: string
  label: string
  kind: 'number' | 'money' | 'text' | 'choice'
  unit: string
  derived: boolean
  readonly: boolean
  choices: Record<string, string>
  width: number
  // 회사 안에서만 보는 칸(인쇄와 견적서 엑셀에는 나오지 않는다)
  internal: boolean
  allow_negative: boolean
}
interface KitSection {
  key: string
  label: string
  hint: string
  addable: boolean
  // 기준표에서 골라 넣을 수 있는 묶음
  has_presets: boolean
  group_by: string
  columns: KitColumn[]
}
interface Kit {
  head: { key: HeadKey; label: string }[]
  source_types: Record<string, string>
  sections: KitSection[]
  state_labels: Record<string, string>
  origin_labels: Record<string, string>
  document_title: string
  summary_first: boolean
  history_days: number
  min_basis_count: number
}
type HeadKey = 'customer_name' | 'title' | 'quote_date' | 'validity' | 'delivery' | 'delivery_place' | 'estimate_no'
interface SourceOption {
  source_id: number
  label: string
  detail: string
  // 이 자료를 먼저 확정해야 하면 그 안내
  first_step: FirstStep | null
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
  // 마지막으로 고친 사람(그 칸이 있는 묶음만)
  writer?: string | null
  // 구역 소계 줄(화면에서 만든다)
  subtotal?: { label: string; sums: Record<string, number> }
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
interface CheckGroup {
  no: number
  key: string
  what: string
  state: State
  why: string
  count: number
  value_ids: number[]
  current: string
  same_value: boolean
  basis: string
  accepted: boolean
  editable: boolean
  kind: string
  items: CheckItem[]
}
interface Estimate {
  id: number
  estimate_no: string
  revision: number
  source_label: string | null
  title: string
  customer_name: string | null
  quote_date: string
  validity: string | null
  delivery: string | null
  delivery_place: string | null
  status: 'draft' | 'confirmed'
  is_final: boolean
  total_amount: string
  // 처음에 추정이었던 칸 수와, 그 가운데 아직 확인하지 않은 칸 수("추정 n"은 뒤의 것)
  estimated_count: number
  open_estimated_count: number
  missing_count: number
  open_count: number
  summary_text: string
  notes: string[]
  data_source: DataKind
  updated_at: string
  sections: { key: string; lines: Line[] }[] | null
  summary: { key: string; label: string; amount: string; strong: boolean }[] | null
  checklist: CheckItem[] | null
  groups: CheckGroup[] | null
  blockers: string[] | null
  // 확정하려면 적어야 하는데 비어 있는 머리 칸(받는 곳, 유효기간 등)
  head_missing: { key: string; label: string }[] | null
  drawings: SourceOption[] | null
  // 작업지시로 이어지려면 먼저 끝내야 하는 일
  first_step: FirstStep | null
}
interface EditRow {
  id: number
  action: string
  user_name: string
  created_at: string
  text: string
  // 한 번에 바꾼 줄 수(한꺼번에 넣은 값은 한 줄로 온다)
  count: number
}
// 확정한 견적은 "추정 n" 대신 확인이 끝났다고 말한다(추천값을 그대로 쓴 칸 수)
function doneText(estimatedCount: number): string {
  return estimatedCount > 0 ? `확인 끝(추천값 ${estimatedCount}칸)` : '확인 끝'
}

const LIST_KEY = ['qte', 'estimates'] as const
// 빨강은 "없음"에만 쓴다. 글자를 진하게 해서 색이 없어도 구분된다
const STATE_STYLE: Record<State, { background: string; color: string; border: string }> = {
  sure: { background: 'transparent', color: 'inherit', border: 'transparent' },
  estimated: { background: '#fffbe6', color: '#874d00', border: '#ffe58f' },
  missing: { background: '#fff1f0', color: '#a8071a', border: '#ffa39e' },
}
const ACTION: Record<string, string> = {
  edit: '고침',
  zero_ok: '해당 없음',
  accept: '추천값 그대로 씀',
  add_line: '줄 더함',
  remove_line: '줄 삭제',
}
const ZERO_OK = 'zero_ok'
const STANDARD = 'standard'
// 칸 너비(픽셀). 품명 칸은 남는 폭을 쓴다. 숫자와 규격은 줄바꿈하지 않는다
const NAME_MIN = 64
const DELETE_WIDTH = 32
// 인쇄(PDF로 저장)할 때는 견적서 본문만 남긴다
const PAGE_STYLE = `
.estimate-number input { text-align: right; }
.estimate-cell { white-space: nowrap; }
.estimate-cell .ant-tag { padding-inline: 3px; font-size: 11px; line-height: 16px; }
.estimate-cell .ant-input-number, .estimate-cell .ant-input-number input, .estimate-cell .ant-input { padding-inline: 0 !important; }
/* 꼬리표가 값 아래 줄에 있어도 한 줄이 48픽셀을 넘지 않게 위아래를 좁힌다(부재 100줄을 훑어볼 수 있게) */
.estimate-cell .ant-input-number input, .estimate-cell textarea.ant-input { height: 20px; min-height: 20px; line-height: 20px; padding-block: 0 !important; }
.estimate-stacked .ant-tag { line-height: 13px; }
.estimate-table .ant-table-cell { padding-inline: 4px !important; }
.estimate-table .ant-table-tbody .ant-table-cell { padding-block: 3px !important; }
.estimate-wrap { white-space: normal; word-break: keep-all; overflow-wrap: anywhere; }
/* 오른쪽 칸: 합계는 위에 고정하고, 확인 목록부터는 칸 안에서 따로 내려 본다(옆에 나란히 놓일 때만) */
@media (min-width: 1200px) {
  .estimate-side { position: sticky; top: 8px; max-height: calc(100vh - 16px); display: flex; flex-direction: column; gap: 12px; }
  .estimate-side-fixed { flex: none; }
  .estimate-side-scroll { flex: 1 1 auto; min-height: 0; overflow-y: auto; overscroll-behavior: contain; padding-right: 4px; }
}
.estimate-group { border: 1px solid #f0f0f0; border-radius: 6px; padding: 6px 8px; cursor: pointer; }
.estimate-group[data-open="true"] { border-color: #91caff; background: #f5faff; }
.estimate-subtotal td { background: #fafafa; font-weight: 600; }
@media print {
  .ant-layout-sider, .ant-layout-header, .estimate-no-print { display: none !important; }
  .estimate-print { width: 100% !important; max-width: 100% !important; flex: 0 0 100% !important; }
  .estimate-cell { background: transparent !important; }
}`

function money(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '-'
  return Math.round(Number(value)).toLocaleString('ko-KR')
}

// 수량·중량은 소수 둘째 자리까지 보인다(저장한 값은 그대로다)
function numberText(value: string | number | null | undefined): string {
  if (value === null || value === undefined) return '-'
  return Number(value).toLocaleString('ko-KR', { maximumFractionDigits: 2 })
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

function widthOf(column: KitColumn): number | undefined {
  if (column.width) return column.width
  if (column.field === 'name') return undefined
  if (column.kind === 'choice') return 210
  if (column.kind === 'text') return 120
  if (column.kind === 'money') return column.derived ? 92 : 108
  return column.derived ? 64 : 92
}

function StateTag({ cell, locked }: { cell: Cell; locked: boolean }) {
  if (cell.origin === ZERO_OK) return <Tag style={{ marginInlineEnd: 0 }}>해당 없음(확인함)</Tag>
  // 회사 기준표에서 온 확실한 값은 출처만 작게 보인다(인쇄에는 나오지 않는다)
  if (cell.state === 'sure' && cell.origin === STANDARD) return <Tag className="estimate-no-print" color="blue" style={{ marginInlineEnd: 0 }}>회사 기준</Tag>
  if (cell.state === 'sure') return null
  // 확정한 뒤에는 확인한 추정을 작게만 표시한다
  if (locked && cell.state === 'estimated' && cell.accepted) return <Tag style={{ marginInlineEnd: 0 }}>추천값</Tag>
  const style = STATE_STYLE[cell.state]
  const label = cell.state === 'missing' ? '없음' : cell.accepted ? '추정·확인' : '추정'
  return (
    <Tag style={{ marginInlineEnd: 0, fontWeight: 700, color: style.color, background: style.background, borderColor: style.border }}>
      {label}
      {cell.basis?.weak ? ' · 근거 적음' : ''}
    </Tag>
  )
}

// 기준표(차종 × 지역의 운반비 등)에서 골라 그 금액으로 줄을 더한다
function PresetPicker(props: { estimateId: number; section: string; quoteDate: string; busy: boolean; onPick: (key: string) => void }) {
  const presets = useQuery({
    queryKey: ['qte', 'estimate-presets', props.estimateId, props.section, props.quoteDate],
    queryFn: () =>
      apiFetch<{ items: { key: string; label: string; amount: string | null }[] }>(`/qte/estimates/${props.estimateId}/presets`, { query: { section: props.section } }),
  })
  return (
    <Select
      size="small"
      style={{ width: 240 }}
      showSearch={{ optionFilterProp: 'label' }}
      value={null}
      placeholder="기준표에서 고르기"
      aria-label="기준표에서 고르기"
      loading={presets.isLoading}
      disabled={props.busy}
      notFoundContent={presets.isError ? errorMessage(presets.error) : '기준표에 줄이 없습니다.'}
      options={presets.data?.items.map((p) => ({ value: p.key, label: p.amount === null ? p.label : `${p.label} · ${money(p.amount)}원` }))}
      onChange={(key: string | null) => key && props.onPick(key)}
    />
  )
}

interface CellProps {
  cell: Cell
  column: KitColumn
  locked: boolean
  busy: boolean
  onSave: (cell: Cell, body: { value?: string; text_value?: string }) => void
  onFocus: (cell: Cell) => void
}

// 칸 하나. 누르면 바로 고칠 수 있고, 칸을 벗어나거나 Enter를 누르면 저장한다.
function ValueCell({ cell, column, locked, busy, onSave, onFocus }: CellProps) {
  const fixed = locked || column.readonly
  const numeric = column.kind === 'number' || column.kind === 'money'
  const shown = (value: string | null) => (column.kind === 'money' ? money(value) : numberText(value))
  const commitNumber = (raw: string) => {
    const text = raw.replace(/,/g, '').trim()
    if (text === '' || Number.isNaN(Number(text))) return
    // 값이 그대로면 저장하지 않는다(칸에 들어갔다 나오기만 해도 "사람이 넣음"이 되면 안 된다).
    // 화면에는 둘째 자리까지만 보이므로 보이는 값 그대로인 것도 그대로로 본다
    if (cell.value !== null && (Number(text) === Number(cell.value) || text === shown(cell.value).replace(/,/g, ''))) return
    onSave(cell, { value: text })
  }
  const commitText = (raw: string) => {
    const text = raw.trim()
    if (text && text !== cell.text_value) onSave(cell, { text_value: text })
  }
  let body
  if (cell.origin === ZERO_OK && (fixed || numeric)) {
    // "해당 없음(확인함)"은 값(0) 대신 표시만 보인다. 값을 넣으려면 오른쪽 묶음에서 넣는다
    body = null
  } else if (fixed) {
    const text = numeric ? shown(cell.value) : (column.choices[cell.text_value ?? ''] ?? cell.text_value ?? '-')
    body = <span className={column.field === 'name' ? 'estimate-wrap' : undefined}>{text}</span>
  } else if (column.kind === 'choice') {
    body = (
      <Select
        size="small"
        variant="borderless"
        value={cell.text_value ?? undefined}
        disabled={busy}
        style={{ width: '100%' }}
        options={Object.entries(column.choices).map(([value, label]) => ({ value, label }))}
        onFocus={() => onFocus(cell)}
        onChange={(value) => onSave(cell, { text_value: value })}
        aria-label={column.label}
      />
    )
  } else if (column.kind === 'text') {
    // 품명은 잘리지 않게 줄을 바꿔 보여 준다
    body = (
      <Input.TextArea
        key={`${cell.id}:${cell.text_value}`}
        size="small"
        variant="borderless"
        autoSize={{ minRows: 1, maxRows: 4 }}
        defaultValue={cell.text_value ?? ''}
        onFocus={() => onFocus(cell)}
        onBlur={(e) => commitText(e.target.value)}
        onPressEnter={(e) => {
          e.preventDefault()
          commitText((e.target as HTMLTextAreaElement).value)
        }}
        aria-label={column.label}
      />
    )
  } else {
    const digits = column.kind === 'money' ? 0 : 2
    body = (
      <InputNumber<string>
        key={`${cell.id}:${cell.value}:${cell.state}`}
        size="small"
        variant="borderless"
        controls={false}
        stringMode
        min={column.allow_negative ? undefined : '0'}
        defaultValue={cell.value === null ? undefined : String(Number(cell.value))}
        placeholder={cell.state === 'missing' ? '값 넣기' : undefined}
        formatter={(v, info) => {
          if (info.userTyping) return info.input
          return v === undefined || v === '' ? '' : Number(v).toLocaleString('ko-KR', { maximumFractionDigits: digits })
        }}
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
  // 확정한 뒤에는 확인한 추정의 노란 바탕을 없앤다
  const calm = cell.origin === ZERO_OK || (locked && cell.state === 'estimated' && cell.accepted)
  // 꼬리표(추정·확인 등)는 값 아래 줄에 둔다: 좁은 숫자 칸에서 옆에 두면 숫자를 가린다. 고르는 칸만 옆에 둔다
  const stacked = column.kind !== 'choice'
  return (
    <Flex
      id={`estimate-cell-${cell.id}`}
      className={stacked ? 'estimate-cell estimate-stacked' : 'estimate-cell'}
      vertical={stacked}
      align={stacked ? (numeric ? 'flex-end' : 'flex-start') : 'center'}
      gap={stacked ? 0 : 4}
      style={{ background: calm ? 'transparent' : STATE_STYLE[cell.state].background, padding: stacked ? '1px 4px' : '2px 4px', borderRadius: 4, textAlign: numeric ? 'right' : 'left' }}
      onClick={() => onFocus(cell)}
      data-state={cell.state}
      data-origin={cell.origin}
    >
      <div style={stacked ? { width: '100%' } : { flex: 1, minWidth: 0 }}>{body}</div>
      <StateTag cell={cell} locked={locked} />
    </Flex>
  )
}

// 선이 가는 도면도 작은 그림에서 보이도록, 그림 안의 선 굵기를 화면 기준 1픽셀로 고정한다
const THIN_LINES = '<style>*{vector-effect:non-scaling-stroke!important;stroke-width:1px!important}</style>'

async function visibleSvg(blob: Blob): Promise<Blob> {
  if (!blob.type.includes('svg')) return blob
  const text = await blob.text()
  const at = text.indexOf('>', text.indexOf('<svg'))
  if (at < 0) return blob
  return new Blob([text.slice(0, at + 1), THIN_LINES, text.slice(at + 1)], { type: 'image/svg+xml' })
}

function DrawingPreview({ file }: { file: SourceOption }) {
  const [url, setUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let alive = true
    let made: string | null = null
    apiFetchBlob(`/qte/cad-files/${file.source_id}/preview`)
      .then(visibleSvg)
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
      {/* SVG는 그림으로만 보여 준다(스크립트 실행 안 됨). 누르면 크게 본다 */}
      {url && (
        <Image
          src={url}
          alt={`도면 미리보기 ${file.label}`}
          width="100%"
          height={180}
          style={{ border: '1px solid #f0f0f0', background: '#fff', objectFit: 'contain' }}
        />
      )}
      {url && <Typography.Text type="secondary">그림을 누르면 크게 봅니다.</Typography.Text>}
      {failed && <Typography.Text type="secondary">미리보기를 만들 수 없는 도면입니다.</Typography.Text>}
    </Flex>
  )
}

function NewEstimate({ kit, onCreated, onOpen }: { kit: Kit; onCreated: (estimate: Estimate) => void; onOpen: (id: number) => void }) {
  const { message } = App.useApp()
  const types = Object.keys(kit.source_types)
  // 첫 화면의 "견적 시작"으로 오면 주소의 start(종류:id)로 자료가 골라져 있다
  const [start] = useState(() => (new URLSearchParams(window.location.search).get('start') ?? '').split(':'))
  const preset = types.includes(start[0]) && Number(start[1]) > 0
  const [sourceType, setSourceType] = useState(preset ? start[0] : types[0])
  const [sourceId, setSourceId] = useState<number | null>(preset ? Number(start[1]) : null)
  const [asked, setAsked] = useState<ApiError | null>(null)
  const sources = useQuery({
    queryKey: ['qte', 'estimate-sources', sourceType],
    queryFn: () => apiFetch<{ items: SourceOption[] }>('/qte/estimate-sources', { query: { source_type: sourceType } }),
  })
  const create = useMutation({
    mutationFn: (again: boolean) => apiFetch<Estimate>('/qte/estimates', { method: 'POST', body: { source_type: sourceType, source_id: sourceId, again } }),
    onSuccess: (made) => {
      message.success(`견적 ${made.estimate_no}을 만들었습니다. ${made.summary_text}`)
      setAsked(null)
      onCreated(made)
    },
    // 같은 자료의 견적이 이미 있으면 만들지 않고 묻는다
    onError: (error) => {
      const made = alreadyExists(error)
      if (made) setAsked(made)
      else message.error(errorMessage(error))
    },
  })
  const picked = sources.data?.items.find((o) => o.source_id === sourceId)
  return (
    <Space wrap>
      {picked?.first_step && <FirstStepAlert step={picked.first_step} />}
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
      <Button type="primary" icon={<PlusOutlined />} disabled={sourceId === null} loading={create.isPending} onClick={() => create.mutate(false)}>
        견적 작성 시작
      </Button>
      <AlreadyExistsModal
        error={asked}
        openLabel="있는 견적 열기"
        makeLabel="새로 하나 더 만들기"
        making={create.isPending}
        onOpen={(id) => {
          setAsked(null)
          onOpen(id)
        }}
        onMake={() => create.mutate(true)}
        onClose={() => setAsked(null)}
      />
    </Space>
  )
}

// 견적서 머리 칸 하나. 칸을 벗어나거나 Enter를 누르면 저장한다. 확정한 판에서는 글자만 보인다.
function HeadField({ name, label, estimate, locked, customers, onSave }: {
  name: HeadKey
  label: string
  estimate: Estimate
  locked: boolean
  customers: string[]
  onSave: (body: Partial<Record<HeadKey, string>>) => void
}) {
  const value = estimate[name] ?? ''
  const save = (raw: string) => {
    const text = raw.trim()
    if (text !== value) onSave({ [name]: text })
  }
  let control
  if (locked) {
    control = <span className="estimate-wrap">{value || '-'}</span>
  } else if (name === 'quote_date') {
    control = (
      <DatePicker
        size="small"
        variant="borderless"
        allowClear={false}
        value={dayjs(estimate.quote_date)}
        onChange={(day) => day && save(day.format('YYYY-MM-DD'))}
        aria-label={label}
      />
    )
  } else if (name === 'customer_name') {
    control = (
      <AutoComplete
        key={value}
        size="small"
        variant="borderless"
        style={{ width: '100%' }}
        defaultValue={value}
        options={customers.map((c) => ({ value: c }))}
        showSearch={{ filterOption: (input, option) => String(option?.value ?? '').includes(input) }}
        placeholder="거래처를 고르거나 적으세요"
        onSelect={(picked) => save(String(picked))}
        onBlur={(e) => save((e.target as HTMLInputElement).value)}
        aria-label={label}
      />
    )
  } else {
    control = (
      <Input
        key={value}
        size="small"
        variant="borderless"
        defaultValue={value}
        placeholder={name === 'title' || name === 'estimate_no' ? undefined : '비어 있음'}
        onBlur={(e) => save(e.target.value)}
        onPressEnter={(e) => save((e.target as HTMLInputElement).value)}
        aria-label={label}
      />
    )
  }
  return (
    <Flex align="center" gap={8} style={{ borderBottom: '1px solid #f0f0f0', padding: '2px 0', minWidth: 0, gridColumn: name === 'title' ? 'span 2' : undefined }}>
      <Typography.Text type="secondary" style={{ width: 76, flex: 'none' }}>
        {label}
      </Typography.Text>
      <div style={{ flex: 1, minWidth: 0 }}>{control}</div>
    </Flex>
  )
}

// 구역(묶는 칸)이 같은 줄끼리 모으고 묶음마다 소계 줄을 넣는다
function withSubtotals(lines: Line[], layout: KitSection): Line[] {
  if (!layout.group_by) return lines
  const zoneOf = (line: Line) => line.cells.find((c) => c.field === layout.group_by)?.text_value ?? ''
  const zones = [...new Set(lines.map(zoneOf))]
  if (zones.length < 2) return lines
  const out: Line[] = []
  for (const zone of zones) {
    const members = lines.filter((line) => zoneOf(line) === zone)
    const sums: Record<string, number> = {}
    for (const column of layout.columns.filter((c) => c.derived && c.kind !== 'text')) {
      sums[column.field] = members.reduce((sum, line) => sum + Number((column.field === 'amount' ? line.amount : line.derived[column.field]) ?? 0), 0)
    }
    out.push(...members, { line_key: `subtotal:${zone}`, cells: [], derived: {}, amount: null, subtotal: { label: `${zone || '구역 없음'} 소계 (${members.length}줄)`, sums } })
  }
  return out
}

export function EstimatePage() {
  const { message } = App.useApp()
  const client = useQueryClient()
  const [params, setParams] = useSearchParams()
  const selectedId = params.get('estimate') ? Number(params.get('estimate')) : null
  const [openGroup, setOpenGroup] = useState<string | null>(null)
  const [bulk, setBulk] = useState<string | null>(null)
  // 확정은 되돌릴 수 없어서, 단추를 누르면 확인 창을 먼저 띄운다
  const [confirming, setConfirming] = useState(false)
  const kit = useQuery({ queryKey: ['qte', 'estimate-kit'], queryFn: () => apiFetch<Kit>('/qte/estimate-kit'), retry: false })
  // 화면 위 요약에서 고른 조건(없으면 null)
  const [focus, setFocus] = useState<string | null>(null)
  const list = useQuery({
    queryKey: [...LIST_KEY, focus],
    queryFn: () => apiFetch<{ items: Estimate[] }>('/qte/estimates', { query: focus ? { focus } : {} }),
    enabled: kit.isSuccess,
  })
  const customers = useQuery({
    queryKey: ['qte', 'estimate-customers'],
    queryFn: () => apiFetch<{ items: string[] }>('/qte/estimate-customers'),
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
  // instead = 견적을 시작한 자리를 그 견적으로 바꾼다. 뒤로 가도 "견적 작성 시작"이 다시 나오지 않는다
  const open = (id: number, instead = false) => {
    setOpenGroup(null)
    setParams({ estimate: String(id) }, { replace: instead })
  }
  // 칸에 글자를 넣는 중인가. 칸을 벗어나거나 Enter를 누르면 저장하므로 그때 끝난다
  const typing = useRef(false)
  useLeaveGuard(() => typing.current)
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
    onError: (error) => {
      // 고치는 중인 판이 이미 있으면 그 판을 연다
      const made = alreadyExists(error)?.existing
      if (!made) return void message.error(errorMessage(error))
      message.info(`고치는 중인 ${made.label}을 엽니다.`)
      open(made.id)
    },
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
  const cells = new Map<number, Cell>()
  for (const section of e?.sections ?? []) {
    for (const line of section.lines) {
      for (const cell of line.cells) cells.set(cell.id, cell)
    }
  }
  const groups = e?.groups ?? []
  const openGroups = groups.filter((g) => g.state === 'missing' || !g.accepted)
  const doneGroups = groups.filter((g) => !(g.state === 'missing' || !g.accepted))
  const goTo = (valueId: number) => {
    const element = document.getElementById(`estimate-cell-${valueId}`)
    element?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    element?.querySelector<HTMLElement>('input, textarea, .ant-select-selector')?.focus({ preventScroll: true })
  }
  const show = (group: CheckGroup) => {
    setOpenGroup(group.key)
    setBulk(null)
    goTo(group.value_ids[0])
  }
  const next = () => {
    if (openGroups.length === 0) return
    const index = openGroups.findIndex((g) => g.key === openGroup)
    show(openGroups[(index + 1) % openGroups.length])
  }
  const cellProps = {
    locked,
    busy: change.isPending,
    onSave: (cell: Cell, body: { value?: string; text_value?: string }) =>
      change.mutate({ path: `/values/${cell.id}`, method: 'PATCH', body }),
    onFocus: (cell: Cell) => {
      // 칸을 누르면 오른쪽에서 그 칸이 든 묶음이 펼쳐진다
      const group = groups.find((g) => g.value_ids.includes(cell.id))
      if (group) setOpenGroup(group.key)
    },
  }

  const sectionCards = (e?.sections ?? []).map((section) => {
    const layout = k.sections.find((s) => s.key === section.key)
    if (!layout || (section.lines.length === 0 && !layout.addable)) return null
    const removable = layout.addable && !locked
    const columns: TableColumnsType<Line> = layout.columns.map((column, index) => {
      const numeric = column.kind === 'number' || column.kind === 'money'
      return {
        title: column.unit ? `${column.label}(${column.unit})` : column.label,
        key: column.field,
        align: numeric ? 'right' : 'left',
        width: widthOf(column),
        className: column.internal ? 'estimate-no-print' : undefined,
        onCell:(line) => (line.subtotal && index === 0 ? { colSpan: 2 } : line.subtotal && index === 1 ? { colSpan: 0 } : {}),
        render: (_, line) => {
          if (line.subtotal) {
            if (index === 0) return line.subtotal.label
            const sum = line.subtotal.sums[column.field]
            if (sum === undefined) return null
            return <span style={{ fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{column.kind === 'money' ? money(sum) : numberText(sum)}</span>
          }
          // 계산하는 칸 가운데 글자인 것은 마지막으로 고친 사람뿐이다(서버가 적는다)
          if (column.derived && column.kind === 'text') return line.writer ?? '-'
          if (column.derived) {
            const value =column.field === 'amount' ? line.amount : line.derived[column.field]
            return <span style={{ fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{column.kind === 'money' ? money(value) : numberText(value)}</span>
          }
          const cell = line.cells.find((c) => c.field === column.field)
          return cell ? <ValueCell cell={cell} column={column} {...cellProps} /> : null
        },
      }
    })
    if (removable) {
      columns.push({
        title: '',
        key: 'remove',
        width: DELETE_WIDTH,
        className: 'estimate-no-print',
        render: (_, line) =>
          line.subtotal ? null : (
            <Popconfirm title="이 줄을 삭제할까요?" okText="줄 삭제" cancelText="취소" onConfirm={() => change.mutate({ path: '/lines/remove', body: { line_key: line.line_key } })}>
              <Tooltip title="줄 삭제">
                <Button size="small" type="text" icon={<DeleteOutlined />} aria-label="줄 삭제" style={{ color: '#8c8c8c' }} />
              </Tooltip>
            </Popconfirm>
          ),
      })
    }
    const fixedWidth = layout.columns.reduce((sum, column) => sum + (widthOf(column) ?? NAME_MIN), 0) + (removable ? DELETE_WIDTH : 0)
    return (
      <Card
        key={section.key}
        size="small"
        title={layout.label}
        data-section={section.key}
        extra={
          removable ? (
            <Space className="estimate-no-print">
              {layout.has_presets && selectedId !== null && (
                <PresetPicker
                  estimateId={selectedId}
                  section={section.key}
                  quoteDate={e?.quote_date ?? ''}
                  busy={change.isPending}
                  onPick={(preset) => change.mutate({ path: '/lines', body: { section: section.key, preset } })}
                />
              )}
              <Button size="small" icon={<PlusOutlined />} onClick={() => change.mutate({ path: '/lines', body: { section: section.key } })}>
                줄 더하기
              </Button>
            </Space>
          ) : null
        }
      >
        {layout.hint && <Typography.Paragraph type="secondary">{layout.hint}</Typography.Paragraph>}
        <Table<Line>
          size="small"
          className="estimate-table"
          rowKey="line_key"
          pagination={false}
          columns={columns}
          dataSource={withSubtotals(section.lines, layout)}
          locale={{ emptyText: '줄이 없습니다.' }}
          tableLayout="fixed"
          scroll={{ x: fixedWidth }}
          // "해당 없음(확인함)"인 줄은 인쇄하지 않는다(화면과 기록에는 남는다)
          rowClassName={(line) => (line.subtotal ? 'estimate-subtotal' : line.cells.some((c) => c.origin === ZERO_OK) ? 'estimate-no-print' : '')}
        />
      </Card>
    )
  })
  const summaryRows = (label: string) =>
    e?.summary && (
      <table style={{ width: '100%', borderCollapse: 'collapse' }} aria-label={label}>
        <tbody>
          {e.summary.map((row) => (
            <tr key={row.key} style={{ borderTop: row.strong ? '1px solid #d9d9d9' : undefined, fontWeight: row.strong ? 600 : 400 }}>
              <td style={{ padding: '3px 8px' }}>{row.label}</td>
              <td style={{ padding: '3px 8px', textAlign: 'right', fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' }}>{money(row.amount)} 원</td>
            </tr>
          ))}
        </tbody>
      </table>
    )
  const summaryCard = e?.summary && (
    <Card key="summary" size="small" title="합계">
      {summaryRows('합계 표')}
    </Card>
  )
  // 확정 확인 창에 보여 줄 것: 받는 곳, 유효기간(머리 칸 이름은 회사 견적 도구가 준다), 합계 줄
  const headLabel = (key: HeadKey, fallback: string) => k.head.find((field) => field.key === key)?.label ?? fallback
  const totalRow = e?.summary?.find((row) => row.key === 'total')
  const confirmRows = [
    { label: headLabel('customer_name', '받는 곳'), text: e?.customer_name || '-', strong: false },
    { label: headLabel('validity', '유효기간'), text: e?.validity || '-', strong: false },
    { label: totalRow?.label ?? '합계(부가세 별도)', text: `${money(totalRow?.amount ?? e?.total_amount)} 원`, strong: true },
  ]
  // 한꺼번에 확인한 줄은 건수만 보여 준다(고친 기록이 묻히지 않게)
  const editRows = (edits.data?.items ?? []).filter((row) => row.action !== 'accept')
  const acceptCount = (edits.data?.items ?? []).filter((row) => row.action === 'accept').reduce((sum, row) => sum + row.count, 0)
  const headMissing = e?.head_missing ?? []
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
    {
      title: '확인 필요',
      key: 'open',
      width: 190,
      render: (_, r) => (r.status === 'confirmed' ? doneText(r.estimated_count) : r.open_estimated_count + r.missing_count === 0 ? '-' : `없음 ${r.missing_count} · 추정 ${r.open_estimated_count}`),
    },
    { title: '합계(원)', key: 'total', align: 'right', width: 140, render: (_, r) => money(r.total_amount) },
  ]

  const groupRow = (group: CheckGroup) => {
    const isOpen = openGroup === group.key
    const style = STATE_STYLE[group.state]
    const basis = cells.get(group.value_ids[0])?.basis
    const numeric = group.kind === 'number' || group.kind === 'money'
    const ids = { value_ids: group.value_ids }
    return (
      <div key={group.key} className="estimate-group" data-open={isOpen} data-state={group.state} onClick={() => show(group)}>
        <Flex justify="space-between" gap={8} align="start" wrap>
          <Space size={4} align="start">
            <Tag style={{ marginInlineEnd: 0, fontWeight: 700, color: style.color, background: style.background, borderColor: style.border }}>
              {group.state === 'missing' ? '없음' : group.accepted ? '추정·확인' : '추정'}
            </Tag>
            <Typography.Text className="estimate-wrap">
              {group.what}
              {group.count > 1 && <Typography.Text type="secondary"> · {group.count}줄</Typography.Text>}
            </Typography.Text>
          </Space>
          <Typography.Text style={{ whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' }}>{group.current}</Typography.Text>
        </Flex>
        {isOpen && (
          <Flex vertical gap={6} style={{ marginTop: 6 }} onClick={(event) => event.stopPropagation()}>
            <Typography.Text type="secondary" className="estimate-wrap">
              {group.why}
            </Typography.Text>
            {basis && (
              <Typography.Text className="estimate-wrap">
                근거: {basis.method_label ?? '-'} · 지난 견적 {basis.count ?? 0}건
                {basis.weak ? ` (기준 ${k.min_basis_count}건보다 적음)` : ''} · 범위 {numberText(basis.min)} ~ {numberText(basis.max)}
                {(basis.sources ?? []).length > 0 && ` · ${(basis.sources ?? []).join(', ')}`}
              </Typography.Text>
            )}
            {basis?.weak && <Alert type="warning" showIcon title="근거 건수가 적습니다. 값을 꼭 확인해 주세요." />}
            {!locked && (
              <Space wrap size={4}>
                {group.state === 'estimated' && !group.accepted && (
                  <Button size="small" type="primary" ghost loading={change.isPending} onClick={() => change.mutate({ path: '/accept-estimated', body: ids })}>
                    {group.count > 1 ? `${group.count}줄 추천값 그대로 씀` : '추천값 그대로 씀'}
                  </Button>
                )}
                {group.editable && numeric && group.state === 'missing' && (
                  <Button size="small" loading={change.isPending} onClick={() => change.mutate({ path: '/values/bulk', body: { ...ids, zero_ok: true } })}>
                    해당 없음(0이 맞음)
                  </Button>
                )}
                {group.editable && numeric && group.count > 1 && (
                  <Space.Compact size="small">
                    <InputNumber<string> stringMode min="0" controls={false} placeholder="값" style={{ width: 110 }} value={bulk} onChange={setBulk} aria-label="묶음에 넣을 값" />
                    <Button disabled={!bulk} loading={change.isPending} onClick={() => change.mutate({ path: '/values/bulk', body: { ...ids, value: bulk } })}>
                      {group.count}줄에 한 번에 넣기
                    </Button>
                  </Space.Compact>
                )}
              </Space>
            )}
            {group.count > 1 && (
              <Flex vertical gap={2}>
                {group.items.slice(0, 30).map((item) => (
                  <Typography.Link key={item.value_id} onClick={() => goTo(item.value_id)}>
                    {item.what.split(' · ').slice(1).join(' · ')} — {item.current}
                  </Typography.Link>
                ))}
                {group.count > 30 && <Typography.Text type="secondary">… 외 {group.count - 30}줄(본문에서 봅니다)</Typography.Text>}
              </Flex>
            )}
          </Flex>
        )}
      </div>
    )
  }

  return (
    <Flex vertical gap={12}>
      <style>{PAGE_STYLE}</style>
      <ListSummary
        screen="estimates"
        scope="qte"
        className="estimate-no-print"
        focus={focus}
        onFocus={setFocus}
        onOpen={(row) => open(row.id)}
      />
      <Card size="small" title="견적 작성" className="estimate-no-print" extra={<NewEstimate kit={k} onCreated={(made) => { applied(made); open(made.id, true) }} onOpen={(id) => open(id, true)} />}>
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
          <Modal
            title="이 견적을 확정할까요?"
            open={confirming && !locked}
            okText="확정"
            cancelText="취소"
            confirmLoading={change.isPending}
            onCancel={() => setConfirming(false)}
            onOk={() => change.mutate({ path: '/confirm' }, { onSettled: () => setConfirming(false) })}
            destroyOnHidden
          >
            <table style={{ width: '100%', borderCollapse: 'collapse' }} aria-label="확정할 내용">
              <tbody>
                {confirmRows.map((row) => (
                  <tr key={row.label} style={{ fontWeight: row.strong ? 600 : 400 }}>
                    <td style={{ padding: '3px 8px', whiteSpace: 'nowrap' }}>{row.label}</td>
                    <td style={{ padding: '3px 8px', textAlign: 'right', fontVariantNumeric: 'tabular-nums' }} className="estimate-wrap">
                      {row.text}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Alert type="warning" showIcon style={{ marginTop: 12 }} title="확정하면 금액이 고정되고 되돌릴 수 없습니다." />
          </Modal>
          <Card size="small" className="estimate-no-print">
            <Steps
              size="small"
              current={e.status === 'confirmed' ? 3 : 2}
              items={[
                { title: '자료 올림', content: e.source_label ?? undefined },
                { title: '값 읽음' },
                {
                  title: e.status === 'confirmed' ? '확인 끝' : `확인 필요 ${openGroups.length + headMissing.length}묶음`,
                  status: e.status === 'confirmed' || openGroups.length + headMissing.length === 0 ? 'finish' : 'process',
                },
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
            </Space>
            <Space wrap className="estimate-no-print">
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
          {/* 먼저 끝낼 일(예: 부재 목록 확정). 확정한 뒤에는 오른쪽 "이어진 서류"에 같은 안내가 있다 */}
          {e.first_step && !locked && (
            <div className="estimate-no-print">
              <FirstStepAlert step={e.first_step} />
            </div>
          )}
          {/* 상태 띠 한 줄: 남은 건수, 다음 확인, 한꺼번에 확인, 확정 */}
          <Card size="small" className="estimate-no-print" aria-label="견적 상태" styles={{ body: { padding: '6px 12px' } }}>
            <Flex justify="space-between" align="center" wrap gap={8}>
              <Space wrap size={8}>
                <Typography.Text strong data-testid="estimate-summary-text">
                  {e.status === 'confirmed' ? (
                    doneText(e.estimated_count)
                  ) : (
                    <>
                      {/* 없음 건수는 서버가 센 숫자 하나를 쓴다(값의 없음 + 비어 있는 필수 머리 칸). 목록·첫 화면과 같다 */}
                      <span style={{ color: e.missing_count > 0 ? STATE_STYLE.missing.color : undefined }}>없음 {e.missing_count}</span>
                      {' · '}
                      {/* 추정은 아직 확인하지 않은 칸만 센다. 처음에 추정이었던 칸 수는 옆에 작게 남긴다 */}
                      <span style={{ color: e.open_estimated_count > 0 ? STATE_STYLE.estimated.color : undefined }}>추정 {e.open_estimated_count}</span>
                    </>
                  )}
                </Typography.Text>
                {!locked && e.estimated_count > e.open_estimated_count && (
                  <Typography.Text type="secondary" data-testid="estimate-accepted-text">
                    처음 추정 {e.estimated_count}칸 가운데 {e.estimated_count - e.open_estimated_count}칸 확인함
                  </Typography.Text>
                )}
                {!locked && <Typography.Text type="secondary">확인할 묶음 {openGroups.length + headMissing.length}개</Typography.Text>}
                {e.notes.length > 0 && (
                  <Popover title="자료를 읽을 때의 알림" content={<div style={{ maxWidth: 420 }}>{e.notes.map((n) => <div key={n}>{n}</div>)}</div>}>
                    <Button size="small" type="link">
                      읽을 때의 알림 {e.notes.length}건
                    </Button>
                  </Popover>
                )}
              </Space>
              {!locked && (
                <Space wrap size={8}>
                  <Button onClick={next} disabled={openGroups.length === 0}>
                    다음 확인
                  </Button>
                  <Button onClick={() => change.mutate({ path: '/accept-estimated' })} disabled={!openGroups.some((g) => g.state === 'estimated')} loading={change.isPending}>
                    추천값 모두 그대로 씀
                  </Button>
                  <Tooltip title={(e.blockers ?? []).join(' ')}>
                    <Button type="primary" disabled={(e.blockers ?? []).length > 0} loading={change.isPending} onClick={() => setConfirming(true)}>
                      확정
                    </Button>
                  </Tooltip>
                </Space>
              )}
            </Flex>
          </Card>
          <Row gutter={12}>
            <Col
              xs={24}
              xl={18}
              className="estimate-print"
              onInput={() => (typing.current = true)}
              onBlur={() => (typing.current = false)}
              onKeyDown={(event) => event.key === 'Enter' && (typing.current = false)}
            >
              <Flex vertical gap={12}>
                <Card size="small" aria-label="견적서 머리 칸">
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', columnGap: 16 }}>
                    {k.head.map((field) => (
                      <HeadField
                        key={field.key}
                        name={field.key}
                        label={field.label}
                        estimate={e}
                        locked={locked}
                        customers={customers.data?.items ?? []}
                        onSave={(body) => change.mutate({ path: '', method: 'PATCH', body })}
                      />
                    ))}
                  </div>
                </Card>
                {k.summary_first ? [summaryCard, ...sectionCards] : [...sectionCards, summaryCard]}
              </Flex>
            </Col>
            <Col xs={24} xl={6} className="estimate-no-print">
              <div className="estimate-side">
                <Card size="small" title="합계" className="estimate-side-fixed" styles={{ body: { padding: 8 } }}>
                  {summaryRows('합계 요약')}
                </Card>
                <Flex vertical gap={12} className="estimate-side-scroll" aria-label="확인 목록과 기록">
                <Card
                  size="small"
                  title={locked ? doneText(e.estimated_count) : `확인 필요 ${openGroups.length + headMissing.length}묶음`}
                  aria-label="확인 필요"
                  styles={{ body: { padding: 8 } }}
                  extra={
                    <Tooltip title="확인 목록 엑셀 내려받기">
                      <Button size="small" icon={<DownloadOutlined />} onClick={() => download.mutate('checklist')} aria-label="확인 목록 엑셀 내려받기" />
                    </Tooltip>
                  }
                >
                  <Flex vertical gap={6}>
                    {groups.length === 0 && headMissing.length === 0 && <Typography.Text type="secondary">확인할 것이 없습니다.</Typography.Text>}
                    {/* 확정하려면 적어야 하는 머리 칸(받는 곳, 유효기간): 비어 있으면 빨강 "없음" */}
                    {headMissing.map((field) => (
                      <div
                        key={field.key}
                        className="estimate-group"
                        data-state="missing"
                        onClick={() => document.querySelector('[aria-label="견적서 머리 칸"]')?.scrollIntoView({ behavior: 'smooth', block: 'center' })}
                      >
                        <Space size={4} align="start">
                          <Tag style={{ marginInlineEnd: 0, fontWeight: 700, color: STATE_STYLE.missing.color, background: STATE_STYLE.missing.background, borderColor: STATE_STYLE.missing.border }}>
                            없음
                          </Tag>
                          <Typography.Text className="estimate-wrap">
                            {field.label}
                            <Typography.Text type="secondary"> · 적어야 확정됩니다(견적서 머리 칸)</Typography.Text>
                          </Typography.Text>
                        </Space>
                      </div>
                    ))}
                    {openGroups.map(groupRow)}
                    {doneGroups.length > 0 && <Typography.Text type="secondary">확인한 것 {doneGroups.length}묶음</Typography.Text>}
                    {doneGroups.map(groupRow)}
                  </Flex>
                </Card>
                {e.status === 'confirmed' && (
                  <Card size="small" title="이어진 서류" styles={{ body: { padding: 8 } }}>
                    <CaseChain estimateId={e.id} compact />
                  </Card>
                )}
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
                        <span className="estimate-wrap">
                          {row.text || ACTION[row.action] || row.action}
                          <br />
                          <Typography.Text type="secondary">
                            {dayjs(row.created_at).format('MM-DD HH:mm')} · {row.user_name} · {ACTION[row.action] ?? row.action}
                          </Typography.Text>
                        </span>
                      ),
                    }))}
                  />
                </Card>
                </Flex>
              </div>
            </Col>
          </Row>
        </>
      )}
    </Flex>
  )
}
