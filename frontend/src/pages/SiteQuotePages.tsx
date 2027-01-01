// 현장 단위 견적 구조를 쓰는 회사의 QTE-01~04 화면(서버의 회사 프로필이 정한다: me.site_quotes).
//   QTE-01 현장 · 현장 도면: 현장 등록, 도면 올리기(고객 원본 / 회사 작업본), 처리 상태
//   QTE-02·04 부재 목록: 도면에서 뽑은 초안 검토·수정(출처·고친 줄 표시) → 확정
//   QTE-03 견적: 확정한 부재 목록 + 단가표 → 견적 한 판(단가 출처, 차감 줄), 판·최종 표시
// 금액은 서버가 금액 권한이 있는 역할에만 준다(없으면 값이 비어 온다).
import { PlusOutlined, UploadOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  App,
  Button,
  Card,
  Checkbox,
  DatePicker,
  Flex,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Table,
  Tag,
  Typography,
  Upload,
} from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import type {
  MemberLine,
  MemberList,
  MemberOrigin,
  MemberSpec,
  Site,
  SiteDrawing,
  SiteQuote,
  SiteQuoteLine,
  SiteWorkOrder,
  SiteWorkOrders,
} from '../api/types'
import { useMe } from '../auth/context'
import { useCase } from '../components/currentCase'
import { DataSourceTag } from '../components/DataSourceTag'
import { PageTitle } from '../components/PageTitle'
import { WorkBoard } from '../components/WorkBoard'
import { WorkOrderHistoryList, WorkOrderRevisionAlert } from '../components/WorkOrderRevision'
import { JOB_STATUS } from './CadAnalysisPage'
import { SiteAutodeskPanel } from './SiteAutodeskPanel'
import { SiteMastersPanel } from './SiteMastersPanel'

const SITE_KEY = ['qte', 'sites'] as const
const ORIGIN: Record<MemberOrigin, string> = {
  table: '자동(표)',
  text: '자동(글자)',
  dimension: '자동(치수)',
  manual: '사람 입력',
  paste: '붙여넣기',
}
const RATE_SOURCE: Record<string, { text: string; color: string }> = {
  customer: { text: '협의 단가', color: 'blue' },
  grade: { text: '거래처 방식 단가', color: 'blue' },
  general: { text: '일반 단가', color: 'default' },
  direct: { text: '직접 입력', color: 'purple' },
}
const LINE_KIND: Record<SiteQuoteLine['kind'], string> = {
  member: '부재',
  unit: '부속',
  transport: '운반비',
  deduction: '차감',
}

// 부재 목록의 "출처 · 근거" 칸의 가장 좁은 너비(픽셀). 표 전체는 1440 폭 화면에서 옆으로 밀지 않고 다 보인다
const BASIS_WIDTH = 220
const MEMBER_COLUMNS_WIDTH = 774

function num(value: string | null | undefined): string {
  if (value === null || value === undefined) return '-'
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed.toLocaleString('ko-KR') : value
}

// 현장 고르기: 주소의 ?site= 에 남긴다(세 화면이 같은 현장을 이어 본다).
function useSite() {
  const [params, setParams] = useSearchParams()
  const sites = useQuery({ queryKey: SITE_KEY, queryFn: () => apiFetch<{ items: Site[] }>('/qte/sites') })
  const raw = Number(params.get('site'))
  const site = sites.data?.items.find((s) => s.id === raw) ?? null
  const select = (id: number | undefined) => {
    setParams(id === undefined ? {} : { site: String(id) })
  }
  return { sites, site, select }
}

function SitePicker({ state, extra }: { state: ReturnType<typeof useSite>; extra?: React.ReactNode }) {
  const { sites, site, select } = state
  const me = useMe()
  // 견적 작성을 쓰는 회사는 이 현장의 견적(없으면 이 현장의 부재 목록을 고른 새 견적)으로 간다
  const current = useCase(site && me.estimates && me.can_view_prices ? { site: site.id } : null)
  const estimateLink = current.data?.steps.find((step) => step.key === 'estimate')?.link
  return (
    <Card size="small">
      <Flex gap={12} wrap align="center">
        <Typography.Text strong>현장</Typography.Text>
        <Select
          style={{ minWidth: 360 }}
          placeholder="현장을 고르세요"
          aria-label="현장"
          showSearch
          optionFilterProp="label"
          loading={sites.isLoading}
          value={site?.id}
          onChange={select}
          options={sites.data?.items.map((s) => ({
            value: s.id,
            label: `${s.site_no} · ${s.customer_name} · ${s.name}`,
          }))}
          notFoundContent="등록한 현장이 없습니다."
        />
        {site && <DataSourceTag source={site.data_source} />}
        {site && (
          <Flex gap={12}>
            <Link to={`/qte-01?site=${site.id}`}>현장 도면</Link>
            <Link to={`/qte-02?site=${site.id}`}>부재 목록</Link>
            <Link to={estimateLink ?? `/qte-03?site=${site.id}`}>견적</Link>
          </Flex>
        )}
        {extra}
      </Flex>
      {sites.isError && <Alert type="error" showIcon title={errorMessage(sites.error)} />}
      {/* 현장을 고르기 전에는 현장 목록을 보여 준다(줄을 누르면 그 현장으로) */}
      {!site && (sites.data?.items.length ?? 0) > 0 && (
        <Table<Site>
          style={{ marginTop: 12 }}
          size="small"
          rowKey="id"
          aria-label="현장 목록"
          dataSource={sites.data?.items}
          pagination={{ pageSize: 10, showSizeChanger: false, hideOnSinglePage: true }}
          onRow={(row) => ({ onClick: () => select(row.id), style: { cursor: 'pointer' } })}
          columns={[
            { title: '현장번호', dataIndex: 'site_no', width: 140 },
            { title: '거래처', dataIndex: 'customer_name' },
            { title: '현장', dataIndex: 'name' },
            { title: '처음 받은 날', dataIndex: 'first_seen_on', width: 130 },
          ]}
        />
      )}
    </Card>
  )
}

// ---------------------------------------------------------------- QTE-01 현장 · 현장 도면

function NewSiteCard({ onCreated }: { onCreated: (site: Site) => void }) {
  const { message } = App.useApp()
  const [form] = Form.useForm<{ customer_code: string; name: string; first_seen_on: Dayjs }>()
  const create = useMutation({
    mutationFn: (values: { customer_code: string; name: string; first_seen_on: Dayjs }) =>
      apiFetch<Site>('/qte/sites', {
        method: 'POST',
        body: { ...values, first_seen_on: values.first_seen_on.format('YYYY-MM-DD') },
      }),
    onSuccess: (site) => {
      message.success(`현장을 등록했습니다(${site.site_no}).`)
      form.resetFields()
      onCreated(site)
    },
  })
  return (
    <Card size="small" title="현장 등록">
      <Form form={form} layout="inline" onFinish={(v) => create.mutate(v)} initialValues={{ first_seen_on: dayjs() }}>
        <Form.Item name="customer_code" label="거래처 코드" rules={[{ required: true, message: '거래처 코드를 적어 주세요.' }]}>
          <Input style={{ width: 140 }} />
        </Form.Item>
        <Form.Item name="name" label="현장 이름" rules={[{ required: true, message: '현장 이름을 적어 주세요.' }]}>
          <Input style={{ width: 240 }} maxLength={200} />
        </Form.Item>
        <Form.Item name="first_seen_on" label="처음 본 날짜" rules={[{ required: true }]}>
          <DatePicker allowClear={false} />
        </Form.Item>
        <Button type="primary" htmlType="submit" icon={<PlusOutlined />} loading={create.isPending}>
          등록
        </Button>
      </Form>
      <Typography.Text type="secondary">현장 번호는 등록할 때 만들어집니다(거래처 코드 - 연월 - 순번).</Typography.Text>
      {create.isError && <Alert type="error" showIcon title={errorMessage(create.error)} />}
    </Card>
  )
}

function DrawingUpload({ site, onUploaded }: { site: Site; onUploaded: () => void }) {
  const { message } = App.useApp()
  const [file, setFile] = useState<File | null>(null)
  const [kind, setKind] = useState<'original' | 'work_copy'>('original')
  const [fileDate, setFileDate] = useState<Dayjs | null>(null)
  const [localError, setLocalError] = useState<string | null>(null)
  const upload = useMutation({
    mutationFn: () => {
      const form = new FormData()
      form.append('file', file as File)
      form.append('kind', kind)
      if (fileDate) form.append('file_date', fileDate.format('YYYY-MM-DD'))
      return apiFetch<SiteDrawing>(`/qte/sites/${site.id}/drawings`, { method: 'POST', body: form })
    },
    onSuccess: () => {
      message.success('도면을 올렸습니다. 처리가 끝나면 부재 목록 초안이 만들어집니다.')
      setFile(null)
      onUploaded()
    },
  })
  return (
    <Card size="small" title="현장 도면 올리기">
      <Flex vertical gap={8}>
        <Typography.Text type="secondary">
          .dwg 또는 .dxf. 고객 원본이 있으면 초안은 원본으로만 만들고, 원본이 없을 때만 작업본으로 만듭니다. 도면이
          여럿이면 날짜가 늦은 도면의 줄이 앞의 것을 대신합니다.
        </Typography.Text>
        <Flex gap={8} wrap align="center">
          <Select
            style={{ width: 160 }}
            aria-label="도면 종류"
            value={kind}
            onChange={setKind}
            options={[
              { value: 'original', label: '고객 원본' },
              { value: 'work_copy', label: '회사 작업본' },
            ]}
          />
          <DatePicker placeholder="도면 날짜(선택)" value={fileDate} onChange={setFileDate} />
          <Upload
            accept=".dwg,.dxf"
            maxCount={1}
            fileList={file ? [{ uid: 'selected', name: file.name, status: 'done' }] : []}
            beforeUpload={(selected) => {
              const lower = selected.name.toLowerCase()
              if (!lower.endsWith('.dwg') && !lower.endsWith('.dxf')) {
                setLocalError('.dwg 또는 .dxf 파일만 올릴 수 있습니다.')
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
          <Button type="primary" disabled={!file} loading={upload.isPending} onClick={() => upload.mutate()}>
            올리기
          </Button>
        </Flex>
        {localError && <Alert type="error" showIcon title={localError} />}
        {upload.isError && <Alert type="error" showIcon title={errorMessage(upload.error)} />}
      </Flex>
    </Card>
  )
}

export function SiteDrawingsPage() {
  const me = useMe()
  const canWrite = me.permissions.QTE === 'write'
  const queryClient = useQueryClient()
  const state = useSite()
  const { site } = state
  const drawings = useQuery({
    queryKey: [...SITE_KEY, site?.id, 'drawings'],
    queryFn: () => apiFetch<{ items: SiteDrawing[] }>(`/qte/sites/${site?.id}/drawings`),
    enabled: site !== null,
    refetchInterval: (query) =>
      query.state.data?.items.some((d) => d.job_status === 'queued' || d.job_status === 'running') ? 3000 : false,
  })
  const columns: TableColumnsType<SiteDrawing> = [
    { title: '파일', dataIndex: 'file_name' },
    { title: '종류', dataIndex: 'kind', render: (k: string) => (k === 'original' ? '고객 원본' : '회사 작업본') },
    { title: '도면 날짜', dataIndex: 'file_date', render: (v: string | null) => v ?? '-' },
    { title: '크기', dataIndex: 'file_size', render: (v: number) => `${(v / 1024 / 1024).toFixed(1)}MB` },
    {
      title: '처리',
      key: 'status',
      render: (_, d) => (
        <Flex vertical>
          <Tag color={JOB_STATUS[d.job_status].color}>{JOB_STATUS[d.job_status].text}</Tag>
          {d.error_message && <Typography.Text type="danger">{d.error_message}</Typography.Text>}
        </Flex>
      ),
    },
    {
      title: '뽑은 부재 줄',
      key: 'lines',
      render: (_, d) =>
        d.member_line_count === null ? '-' : `${d.member_line_count}줄${d.rule_version ? ` (규칙 ${d.rule_version})` : ''}`,
    },
    { title: '올린 때', dataIndex: 'created_at', render: (v: string) => dayjs(v).format('MM-DD HH:mm') },
  ]
  return (
    <>
      <PageTitle spaced />
      <Flex vertical gap={16}>
        {/* 현장을 고르기 전의 기본 화면은 "지금 처리할 것"(현장 목록)이다 */}
        {site === null && <WorkBoard />}
        <SitePicker state={state} />
        {canWrite && (
          <NewSiteCard
            onCreated={(created) => {
              void queryClient.invalidateQueries({ queryKey: SITE_KEY })
              state.select(created.id)
            }}
          />
        )}
        {site && canWrite && (
          <DrawingUpload site={site} onUploaded={() => void queryClient.invalidateQueries({ queryKey: SITE_KEY })} />
        )}
        {site && (
          <Card size="small" title={`현장 도면 (${site.site_no})`}>
            {drawings.isError && <Alert type="error" showIcon title={errorMessage(drawings.error)} />}
            <Table<SiteDrawing>
              rowKey="id"
              size="small"
              columns={columns}
              dataSource={drawings.data?.items}
              loading={drawings.isLoading}
              pagination={false}
              locale={{ emptyText: '올린 도면이 없습니다.' }}
            />
          </Card>
        )}
      </Flex>
    </>
  )
}

// ---------------------------------------------------------------- QTE-02 부재 목록 검토

interface EditLine {
  key: string
  from_line_no: number | null
  zone: string
  name: string
  spec_code: string
  length_mm: number | null
  quantity: number | null
  is_punched: boolean | null
  // 새로 넣는 줄을 어떻게 넣었는가(이미 있던 줄에는 쓰지 않는다)
  entered_by: 'manual' | 'paste'
  // 사람이 고른 견적 규격. null이면 기본값(거래처 대응표 → 도면 규격)
  quote_spec_code: string | null
}

interface PastedRow {
  zone: string
  name: string
  spec_text: string
  length_mm: number | null
  quantity: number | null
}

function pastedNumber(cell: string): number | null {
  const cleaned = cell.replace(/,/g, '').replace(/(mm|ea|개|본)\s*$/i, '').trim()
  const value = Number(cleaned)
  return cleaned !== '' && Number.isFinite(value) && value > 0 ? value : null
}

// 엑셀·표에서 복사한 글자를 줄로 바꾼다. 칸은 탭(없으면 쉼표)으로 나뉜다.
// 칸 순서: [구역] 이름 규격 길이 수량 — 5칸이면 구역이 있고, 3칸이면 이름이 없다(규격 길이 수량).
function parsePasted(text: string): PastedRow[] {
  const rows: PastedRow[] = []
  for (const raw of text.split(/\r?\n/)) {
    if (!raw.trim()) continue
    const cells = (raw.includes('\t') ? raw.split('\t') : raw.split(',')).map((c) => c.trim())
    if (cells.length < 3) continue
    const [quantity, length, spec] = [cells.at(-1) ?? '', cells.at(-2) ?? '', cells.at(-3) ?? '']
    // 머리글 줄(길이·수량이 숫자가 아님)은 건너뛴다
    if (pastedNumber(length) === null && pastedNumber(quantity) === null) continue
    rows.push({
      zone: cells.length >= 5 ? (cells.at(-5) ?? '') : '',
      name: cells.length >= 4 ? (cells.at(-4) ?? '') : '',
      spec_text: spec,
      length_mm: pastedNumber(length),
      quantity: pastedNumber(quantity),
    })
  }
  return rows
}

function specKey(text: string): string {
  return text.replace(/\s/g, '').replace(/[*×X]/g, 'x').toLowerCase()
}

function PasteModal({ open, onClose, onRows }: { open: boolean; onClose: () => void; onRows: (rows: PastedRow[]) => void }) {
  const [text, setText] = useState('')
  const rows = parsePasted(text)
  return (
    <Modal
      title="표에서 복사해 붙여넣기"
      open={open}
      onCancel={onClose}
      okText={`${rows.length}줄 넣기`}
      cancelText="취소"
      okButtonProps={{ disabled: rows.length === 0 }}
      onOk={() => {
        onRows(rows)
        setText('')
        onClose()
      }}
    >
      <Flex vertical gap={8}>
        <Typography.Text type="secondary">
          엑셀에서 칸을 골라 복사한 뒤 아래에 붙여 넣으세요. 칸 순서는 [구역] 이름 · 규격 · 길이(mm) · 수량입니다(구역과 이름은 없어도
          됩니다). 규격 글자가 등록된 규격 코드와 같으면 자동으로 골라지고, 아니면 줄에서 직접 고릅니다.
        </Typography.Text>
        <Input.TextArea aria-label="붙여 넣을 내용" rows={8} value={text} onChange={(e) => setText(e.target.value)} />
        <Typography.Text>읽은 줄: {rows.length}</Typography.Text>
      </Flex>
    </Modal>
  )
}

function toEdit(line: MemberLine): EditLine {
  return {
    entered_by: 'manual',
    key: `line-${line.line_no}`,
    from_line_no: line.line_no,
    zone: line.zone ?? '',
    name: line.name,
    spec_code: line.spec_code,
    length_mm: Number(line.length_mm),
    quantity: Number(line.quantity),
    is_punched: line.is_punched,
    quote_spec_code: line.quote_spec_saved ? line.quote_spec_code : null,
  }
}

function changed(edit: EditLine, original: MemberLine | undefined): boolean {
  if (!original) return true
  return (
    edit.zone !== (original.zone ?? '') ||
    edit.name !== original.name ||
    edit.spec_code !== original.spec_code ||
    edit.length_mm !== Number(original.length_mm) ||
    edit.quantity !== Number(original.quantity) ||
    edit.quote_spec_code !== (original.quote_spec_saved ? original.quote_spec_code : null)
  )
}

function lineTag(line: { origin: MemberOrigin; is_edited: boolean }) {
  if (line.origin === 'paste') return <Tag color="cyan">붙여넣기</Tag>
  if (line.origin === 'manual') return <Tag color="purple">넣은 줄</Tag>
  return line.is_edited ? <Tag color="gold">고침</Tag> : <Tag>초안</Tag>
}

function MemberListEditor({ list, canWrite }: { list: MemberList; canWrite: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const original = list.lines ?? []
  const byNo = new Map(original.map((l) => [l.line_no, l]))
  const [rows, setRows] = useState<EditLine[]>(original.map(toEdit))
  const [added, setAdded] = useState(0)
  const [selected, setSelected] = useState<string[]>([])
  const [bulkQuantity, setBulkQuantity] = useState<number | null>(null)
  const [pasteOpen, setPasteOpen] = useState(false)
  const specs = useQuery({
    queryKey: ['qte', 'member-specs'],
    queryFn: () => apiFetch<{ items: MemberSpec[] }>('/qte/member-specs'),
  })
  const editable = canWrite && list.status === 'draft'
  const refresh = () => void queryClient.invalidateQueries({ queryKey: SITE_KEY })
  const save = useMutation({
    mutationFn: () =>
      apiFetch<MemberList>(`/qte/member-lists/${list.id}`, {
        method: 'PUT',
        body: {
          lines: rows.map((r) => ({
            from_line_no: r.from_line_no,
            zone: r.zone || null,
            name: r.name,
            spec_code: r.spec_code,
            length_mm: String(r.length_mm ?? ''),
            quantity: String(r.quantity ?? ''),
            is_punched: r.is_punched,
            entered_by: r.entered_by,
            quote_spec_code: r.quote_spec_code,
          })),
        },
      }),
    onSuccess: () => {
      message.success('부재 목록을 저장했습니다.')
      refresh()
    },
  })
  const confirm = useMutation({
    mutationFn: () => apiFetch<MemberList>(`/qte/member-lists/${list.id}/confirm`, { method: 'POST' }),
    onSuccess: () => {
      message.success('부재 목록을 확정했습니다. 이제 견적을 만들 수 있습니다.')
      refresh()
    },
  })
  const set = (key: string, patch: Partial<EditLine>) =>
    setRows((current) => current.map((r) => (r.key === key ? { ...r, ...patch } : r)))
  const dirty =
    rows.length !== original.length || rows.some((r) => r.from_line_no === null || changed(r, byNo.get(r.from_line_no)))
  const invalid = rows.length === 0 || rows.some((r) => !r.name.trim() || !r.spec_code || !r.length_mm || !r.quantity)
  const specOptions = specs.data?.items.filter((s) => s.is_active).map((s) => ({ value: s.spec_code, label: s.spec_code }))
  // 새 줄의 열쇠는 겹치지 않게 번호를 이어 붙인다
  const appendRows = (more: Omit<EditLine, 'key'>[]) => {
    setRows([...rows, ...more.map((r, i) => ({ ...r, key: `new-${added + i}` }))])
    setAdded(added + more.length)
  }
  const blank: Omit<EditLine, 'key'> = {
    from_line_no: null,
    zone: '',
    name: '',
    spec_code: '',
    length_mm: null,
    quantity: null,
    is_punched: null,
    entered_by: 'manual',
    quote_spec_code: null,
  }
  const addPasted = (pasted: PastedRow[]) => {
    const codes = new Map((specs.data?.items ?? []).map((s) => [specKey(s.spec_code), s.spec_code]))
    appendRows(
      pasted.map((p, i) => ({
        ...blank,
        zone: p.zone,
        name: p.name || `부재 ${rows.length + i + 1}`,
        spec_code: codes.get(specKey(p.spec_text)) ?? '',
        length_mm: p.length_mm,
        quantity: p.quantity,
        entered_by: 'paste',
      })),
    )
  }
  const duplicate = (keys: string[]) =>
    appendRows(rows.filter((r) => keys.includes(r.key)).map(({ key: _key, ...rest }) => ({ ...rest, from_line_no: null, entered_by: 'manual' })))
  const columns: TableColumnsType<EditLine> = [
    {
      title: '표시',
      key: 'tag',
      width: 96,
      render: (_, r) => {
        const source = r.from_line_no === null ? undefined : byNo.get(r.from_line_no)
        if (!source) return r.entered_by === 'paste' ? <Tag color="cyan">붙여넣기</Tag> : <Tag color="purple">넣은 줄</Tag>
        if (changed(r, source)) return <Tag color="gold">고침(저장 전)</Tag>
        return lineTag(source)
      },
    },
    {
      title: '구역',
      key: 'zone',
      width: 64,
      render: (_, r) =>
        editable ? (
          <Input size="small" value={r.zone} maxLength={50} onChange={(e) => set(r.key, { zone: e.target.value })} />
        ) : (
          r.zone || '-'
        ),
    },
    {
      title: '이름(기호)',
      key: 'name',
      width: 96,
      render: (_, r) =>
        editable ? (
          <Input size="small" value={r.name} maxLength={100} onChange={(e) => set(r.key, { name: e.target.value })} />
        ) : (
          r.name
        ),
    },
    {
      title: '도면 규격',
      key: 'spec',
      width: 152,
      render: (_, r) =>
        editable ? (
          <Select
            size="small"
            style={{ width: 136 }}
            popupMatchSelectWidth={false}
            showSearch
            value={r.spec_code || undefined}
            options={specOptions}
            onChange={(v: string) => set(r.key, { spec_code: v })}
          />
        ) : (
          r.spec_code
        ),
    },
    {
      title: '견적 규격',
      key: 'quote_spec',
      width: 210,
      render: (_, r) => {
        const source = r.from_line_no === null ? undefined : byNo.get(r.from_line_no)
        // 기본값: 이 거래처의 대응표 값(대응표에 없으면 도면 규격). 도면 규격을 바꾼 줄은 저장해야 기본값이 다시 정해진다
        const fallback = source && source.spec_code === r.spec_code ? source.quote_spec_default : r.spec_code
        const shown = r.quote_spec_code ?? fallback
        const hint = r.quote_spec_code === null ? (source?.mapping_applied && source.spec_code === r.spec_code ? '규칙으로 바뀜' : '기본') : '고름'
        if (!editable) {
          return (
            <Flex gap={4} align="center">
              {shown}
              {source?.mapping_applied && <Tag color="blue">규칙으로 바뀜</Tag>}
            </Flex>
          )
        }
        return (
          <Flex gap={4} align="center">
            <Select
              size="small"
              style={{ width: 136 }}
              popupMatchSelectWidth={false}
              showSearch
              aria-label="견적 규격"
              value={shown}
              options={specOptions}
              onChange={(v: string) => set(r.key, { quote_spec_code: v === fallback ? null : v })}
            />
            <Tag color={hint === '고름' ? 'gold' : hint === '규칙으로 바뀜' ? 'blue' : 'default'}>{hint}</Tag>
          </Flex>
        )
      },
    },
    {
      title: '길이(mm)',
      key: 'length',
      width: 84,
      render: (_, r) =>
        editable ? (
          <InputNumber size="small" style={{ width: '100%' }} min={1} max={100000} value={r.length_mm} onChange={(v) => set(r.key, { length_mm: v })} />
        ) : (
          num(String(r.length_mm))
        ),
    },
    {
      title: '수량',
      key: 'quantity',
      width: 72,
      render: (_, r) =>
        editable ? (
          <InputNumber size="small" style={{ width: '100%' }} min={1} value={r.quantity} onChange={(v) => set(r.key, { quantity: v })} />
        ) : (
          num(String(r.quantity))
        ),
    },
    {
      // 두 줄까지 짧게 보여 주고, "더 보기"를 누르면 그 줄만 다 펼친다
      title: '출처 · 근거',
      key: 'basis',
      // 폭을 정하지 않는다: 남는 자리를 이 칸이 모두 쓴다(가장 좁은 폭은 아래 scroll.x가 지킨다)
      render: (_, r) => {
        const source = r.from_line_no === null ? undefined : byNo.get(r.from_line_no)
        if (!source) return '사람'
        return (
          <Typography.Paragraph
            type="secondary"
            data-testid="member-basis"
            style={{ margin: 0, wordBreak: 'keep-all', overflowWrap: 'anywhere' }}
            ellipsis={{ rows: 2, expandable: 'collapsible', symbol: (expanded) => (expanded ? '접기' : '더 보기') }}
          >
            {`${ORIGIN[source.origin]}${source.basis ? ` · ${source.basis}` : ''}`}
          </Typography.Paragraph>
        )
      },
    },
    ...(editable
      ? [
          {
            title: '',
            key: 'remove',
            width: 100,
            render: (_: unknown, r: EditLine) => (
              <Flex>
                <Button size="small" type="link" onClick={() => duplicate([r.key])}>
                  복제
                </Button>
                <Button size="small" type="link" danger onClick={() => setRows((c) => c.filter((x) => x.key !== r.key))}>
                  빼기
                </Button>
              </Flex>
            ),
          },
        ]
      : []),
  ]
  return (
    <Card
      size="small"
      title={
        <Flex gap={8} align="center" wrap>
          <span>부재 목록 #{list.id}</span>
          <Tag color={list.status === 'confirmed' ? 'green' : 'default'}>{list.status === 'confirmed' ? '확정' : '고치는 중'}</Tag>
          <Tag>{list.source === 'rule' ? `도면에서 뽑음(규칙 ${list.rule_version ?? '-'})` : '사람이 넣음'}</Tag>
          <Typography.Text type="secondary">
            {list.line_count}줄 · 고치거나 넣은 줄 {list.edited_count}
            {list.auto_count > 0 && ` · 자동 줄 ${list.auto_count} 가운데 그대로 ${list.auto_kept_count}`}
          </Typography.Text>
        </Flex>
      }
    >
      <Flex vertical gap={8}>
        {editable && (
          <Alert
            type="warning"
            showIcon
            data-testid="member-confirm-first"
            title="부재 목록을 먼저 확정해 주세요"
            description="확정해야 이 현장의 견적을 작업지시로 이을 수 있습니다. 줄을 확인한 뒤 표 아래의 확정을 누르세요."
          />
        )}
        {list.notes.map((note) => (
          <Alert key={note} type="info" showIcon title={note} />
        ))}
        <Table<EditLine>
          rowKey="key"
          size="small"
          columns={columns}
          dataSource={rows}
          pagination={false}
          tableLayout="fixed"
          scroll={{ x: MEMBER_COLUMNS_WIDTH + BASIS_WIDTH + (editable ? 132 : 0) }}
          rowSelection={editable ? { selectedRowKeys: selected, onChange: (keys) => setSelected(keys.map(String)) } : undefined}
        />
        {editable && (
          <Flex gap={8} wrap align="center">
            <Button icon={<PlusOutlined />} onClick={() => appendRows([blank])}>
              줄 더하기
            </Button>
            <Button onClick={() => setPasteOpen(true)}>표에서 붙여넣기</Button>
            <Button disabled={selected.length === 0} onClick={() => duplicate(selected)}>
              고른 줄 복제
            </Button>
            <InputNumber
              style={{ width: 130 }}
              min={1}
              placeholder="수량"
              aria-label="일괄 변경할 수량"
              value={bulkQuantity}
              onChange={setBulkQuantity}
            />
            <Button
              disabled={selected.length === 0 || bulkQuantity === null}
              onClick={() => setRows(rows.map((r) => (selected.includes(r.key) ? { ...r, quantity: bulkQuantity } : r)))}
            >
              고른 줄 수량 바꾸기
            </Button>
            <Button type="primary" disabled={!dirty || invalid} loading={save.isPending} onClick={() => save.mutate()}>
              저장
            </Button>
            <Popconfirm
              title="확정하면 이 목록은 고칠 수 없습니다. 확정할까요?"
              okText="확정"
              cancelText="취소"
              onConfirm={() => confirm.mutate()}
              disabled={dirty}
            >
              <Button type={dirty ? 'default' : 'primary'} disabled={dirty} loading={confirm.isPending}>
                확정
              </Button>
            </Popconfirm>
            {dirty && <Typography.Text type="secondary">저장한 뒤에 확정할 수 있습니다.</Typography.Text>}
          </Flex>
        )}
        {editable && invalid && rows.length > 0 && (
          <Alert type="warning" showIcon title="이름·규격·길이·수량이 빈 줄이 있습니다. 채우거나 뺀 뒤에 저장할 수 있습니다." />
        )}
        <PasteModal open={pasteOpen} onClose={() => setPasteOpen(false)} onRows={addPasted} />
        {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} />}
        {confirm.isError && <Alert type="error" showIcon title={errorMessage(confirm.error)} />}
      </Flex>
    </Card>
  )
}

export function SiteMemberListPage() {
  const me = useMe()
  const canWrite = me.permissions.QTE === 'write'
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const state = useSite()
  const { site } = state
  const [picked, setPicked] = useState<number | null>(null)
  const [redrafts, setRedrafts] = useState(0)
  const lists = useQuery({
    queryKey: [...SITE_KEY, site?.id, 'member-lists'],
    queryFn: () => apiFetch<{ items: MemberList[] }>(`/qte/sites/${site?.id}/member-lists`),
    enabled: site !== null,
  })
  const items = lists.data?.items ?? []
  // 고르지 않았으면 가장 최근 판을 연다
  const listId = items.some((l) => l.id === picked) ? picked : (items.at(-1)?.id ?? null)
  const detail = useQuery({
    queryKey: [...SITE_KEY, site?.id, 'member-list', listId],
    queryFn: () => apiFetch<MemberList>(`/qte/member-lists/${listId}`),
    enabled: listId !== null,
  })
  const [pasteOpen, setPasteOpen] = useState(false)
  const [pasteError, setPasteError] = useState<string | null>(null)
  const specs = useQuery({
    queryKey: ['qte', 'member-specs'],
    queryFn: () => apiFetch<{ items: MemberSpec[] }>('/qte/member-specs'),
  })
  const createPasted = useMutation({
    mutationFn: (lines: unknown[]) =>
      apiFetch<MemberList>(`/qte/sites/${site?.id}/member-lists`, { method: 'POST', body: { lines } }),
    onSuccess: (made) => {
      message.success(`붙여 넣은 줄로 부재 목록 #${made.id}을 만들었습니다.`)
      setPicked(made.id)
      void queryClient.invalidateQueries({ queryKey: SITE_KEY })
    },
  })
  const redraft = useMutation({
    mutationFn: () => apiFetch<{ id: number }>(`/qte/sites/${site?.id}/member-lists/draft`, { method: 'POST' }),
    onSuccess: (made) => {
      message.success(`초안을 만들었습니다(부재 목록 #${made.id}).`)
      setPicked(made.id)
      setRedrafts(redrafts + 1)
      void queryClient.invalidateQueries({ queryKey: SITE_KEY })
    },
  })
  return (
    <>
      <PageTitle spaced />
      <Flex vertical gap={16}>
        <SitePicker state={state} />
        {site && (
          <Card size="small" title="부재 목록의 판">
            <Flex gap={8} wrap align="center">
              <Select
                style={{ minWidth: 320 }}
                aria-label="부재 목록의 판"
                placeholder="부재 목록이 없습니다"
                value={listId ?? undefined}
                onChange={setPicked}
                options={items.map((l) => ({
                  value: l.id,
                  label: `#${l.id} · ${l.source === 'rule' ? '도면에서 뽑음' : '사람이 넣음'} · ${l.status === 'confirmed' ? '확정' : '고치는 중'} · ${l.line_count}줄`,
                }))}
              />
              {canWrite && (
                <Button loading={redraft.isPending} onClick={() => redraft.mutate()}>
                  도면으로 초안 다시 만들기
                </Button>
              )}
              {canWrite && (
                <Button loading={createPasted.isPending} onClick={() => setPasteOpen(true)}>
                  붙여넣기로 새 목록 만들기
                </Button>
              )}
              <Typography.Text type="secondary">
                손대지 않은 초안은 다시 만들 때 바뀌고, 고쳤거나 확정한 목록은 그대로 두고 새 판이 생깁니다.
              </Typography.Text>
            </Flex>
            {lists.isError && <Alert type="error" showIcon title={errorMessage(lists.error)} />}
            {redraft.isError && <Alert type="error" showIcon title={errorMessage(redraft.error)} />}
            {pasteError && <Alert type="error" showIcon title={pasteError} />}
            {createPasted.isError && <Alert type="error" showIcon title={errorMessage(createPasted.error)} />}
            <PasteModal
              open={pasteOpen}
              onClose={() => setPasteOpen(false)}
              onRows={(pasted) => {
                // 새 목록은 규격이 모두 등록돼 있어야 만든다(모르는 규격은 기준정보에 먼저 넣는다)
                const codes = new Map((specs.data?.items ?? []).map((s) => [specKey(s.spec_code), s.spec_code]))
                const unknown = pasted.filter((p) => !codes.has(specKey(p.spec_text)) || !p.length_mm || !p.quantity)
                if (unknown.length > 0) {
                  setPasteError(
                    `규격을 찾지 못했거나 길이·수량이 빈 줄이 ${unknown.length}개 있습니다. 규격은 기준정보에 먼저 등록해 주세요.`,
                  )
                  return
                }
                setPasteError(null)
                createPasted.mutate(
                  pasted.map((p, i) => ({
                    zone: p.zone || null,
                    name: p.name || `부재 ${i + 1}`,
                    spec_code: codes.get(specKey(p.spec_text)),
                    length_mm: String(p.length_mm),
                    quantity: String(p.quantity),
                    entered_by: 'paste',
                  })),
                )
              }}
            />
            {!lists.isLoading && items.length === 0 && (
              <Alert type="info" showIcon title="부재 목록이 없습니다. 현장 도면을 올리면 처리가 끝난 뒤 초안이 만들어집니다." />
            )}
          </Card>
        )}
        {detail.isError && <Alert type="error" showIcon title={errorMessage(detail.error)} />}
        {/* 서버에서 다시 읽으면(저장·확정·다시 만들기) 편집 줄을 새로 맞춘다 */}
        {site && detail.data && (
          <MemberListEditor
            key={`${detail.data.id}-${detail.data.status}-${detail.data.edited_at}-${detail.data.line_count}-${redrafts}`}
            list={detail.data}
            canWrite={canWrite}
          />
        )}
        <SiteAutodeskPanel siteId={site?.id ?? null} canWrite={canWrite} />
      </Flex>
    </>
  )
}

// ---------------------------------------------------------------- QTE-03 견적

interface AmountRow {
  key: number
  description: string
  amount: number | null
}

function AmountRows({ title, rows, onChange }: { title: string; rows: AmountRow[]; onChange: (rows: AmountRow[]) => void }) {
  return (
    <Flex vertical gap={4}>
      <Flex gap={8} align="center">
        <Typography.Text strong>{title}</Typography.Text>
        <Button
          size="small"
          icon={<PlusOutlined />}
          onClick={() => onChange([...rows, { key: Date.now(), description: '', amount: null }])}
        >
          {title} 줄 더하기
        </Button>
      </Flex>
      {rows.map((row) => (
        <Flex key={row.key} gap={8} align="center">
          <Input
            style={{ width: 280 }}
            placeholder={`${title} 내용`}
            aria-label={`${title} 내용`}
            maxLength={100}
            value={row.description}
            onChange={(e) => onChange(rows.map((r) => (r.key === row.key ? { ...r, description: e.target.value } : r)))}
          />
          <InputNumber
            style={{ width: 180 }}
            placeholder="금액(원)"
            aria-label={`${title} 금액`}
            min={0}
            value={row.amount}
            onChange={(v) => onChange(rows.map((r) => (r.key === row.key ? { ...r, amount: v } : r)))}
          />
          <Button type="link" danger onClick={() => onChange(rows.filter((r) => r.key !== row.key))}>
            빼기
          </Button>
        </Flex>
      ))}
    </Flex>
  )
}

function NewQuoteCard({ site, lists, onCreated }: { site: Site; lists: MemberList[]; onCreated: (quote: SiteQuote) => void }) {
  const { message } = App.useApp()
  const confirmed = lists.filter((l) => l.status === 'confirmed')
  const [listId, setListId] = useState<number | null>(null)
  const [quoteDate, setQuoteDate] = useState<Dayjs>(dayjs())
  const [transports, setTransports] = useState<AmountRow[]>([])
  const [deductions, setDeductions] = useState<AmountRow[]>([])
  const [direct, setDirect] = useState<Record<number, number | null>>({})
  // 직접 입력을 자재원가·가공비로 나눠 넣기(선택). 나눠 넣을 때 direct는 자재원가, directProcessing은 가공비다
  const [split, setSplit] = useState(false)
  const [directProcessing, setDirectProcessing] = useState<Record<number, number | null>>({})
  const directIncomplete =
    split &&
    Object.keys({ ...direct, ...directProcessing }).some((key) => {
      const material = direct[Number(key)] ?? null
      const processing = directProcessing[Number(key)] ?? null
      return (material === null) !== (processing === null)
    })
  const chosen = confirmed.some((l) => l.id === listId) ? listId : (confirmed.at(-1)?.id ?? null)
  const detail = useQuery({
    queryKey: [...SITE_KEY, site.id, 'member-list', chosen],
    queryFn: () => apiFetch<MemberList>(`/qte/member-lists/${chosen}`),
    enabled: chosen !== null,
  })
  const create = useMutation({
    mutationFn: () =>
      apiFetch<SiteQuote>(`/qte/sites/${site.id}/quotes`, {
        method: 'POST',
        body: {
          quote_date: quoteDate.format('YYYY-MM-DD'),
          member_list_id: chosen,
          adjustments: Object.entries(direct)
            .filter(([, price]) => price !== null)
            .map(([lineNo, price]) =>
              split
                ? {
                    line_no: Number(lineNo),
                    direct_material_per_kg: String(price),
                    direct_processing_per_kg: String(directProcessing[Number(lineNo)]),
                  }
                : { line_no: Number(lineNo), direct_price_per_kg: String(price) },
            ),
          transports: transports.map((t) => ({ description: t.description, amount: t.amount === null ? null : String(t.amount) })),
          deductions: deductions.map((d) => ({ description: d.description, amount: d.amount === null ? null : String(d.amount) })),
        },
      }),
    onSuccess: (quote) => {
      message.success(`견적 ${quote.revision}판을 저장했습니다.`)
      setTransports([])
      setDeductions([])
      setDirect({})
      setDirectProcessing({})
      onCreated(quote)
    },
  })
  if (confirmed.length === 0) {
    return <Alert type="info" showIcon title="확정한 부재 목록이 없습니다. 부재 목록을 확정한 뒤에 견적을 만들 수 있습니다." />
  }
  const columns: TableColumnsType<MemberLine> = [
    { title: '줄', dataIndex: 'line_no', width: 50 },
    { title: '이름(기호)', dataIndex: 'name' },
    { title: '도면 규격', dataIndex: 'spec_code' },
    {
      title: '견적 규격',
      key: 'quote_spec',
      render: (_, l) => (l.mapping_applied ? <Tag color="blue">{l.quote_spec_code}</Tag> : l.quote_spec_code),
    },
    { title: '길이(mm)', dataIndex: 'length_mm', render: num },
    { title: '수량', dataIndex: 'quantity', render: num },
    {
      title: split ? 'kg당 자재원가 · 가공비 직접 입력(비우면 단가표)' : 'kg당 단가 직접 입력(비우면 단가표)',
      key: 'direct',
      render: (_, l) => (
        <Flex gap={4}>
          <InputNumber
            size="small"
            style={{ width: split ? 110 : 160 }}
            min={0}
            placeholder={split ? '자재원가' : undefined}
            aria-label={split ? `${l.line_no}번 줄 직접 입력 자재원가` : `${l.line_no}번 줄 직접 입력 단가`}
            value={direct[l.line_no] ?? null}
            onChange={(v) => setDirect({ ...direct, [l.line_no]: v })}
          />
          {split && (
            <InputNumber
              size="small"
              style={{ width: 110 }}
              min={0}
              placeholder="가공비"
              aria-label={`${l.line_no}번 줄 직접 입력 가공비`}
              value={directProcessing[l.line_no] ?? null}
              onChange={(v) => setDirectProcessing({ ...directProcessing, [l.line_no]: v })}
            />
          )}
        </Flex>
      ),
    },
  ]
  return (
    <Card size="small" title="새 견적 만들기">
      <Flex vertical gap={12}>
        <Flex gap={8} wrap align="center">
          <Select
            style={{ minWidth: 260 }}
            aria-label="확정한 부재 목록"
            value={chosen ?? undefined}
            onChange={setListId}
            options={confirmed.map((l) => ({ value: l.id, label: `부재 목록 #${l.id} · ${l.line_count}줄` }))}
          />
          <DatePicker allowClear={false} value={quoteDate} onChange={(v) => v && setQuoteDate(v)} aria-label="견적일자" />
          <Typography.Text type="secondary">단가는 견적일자에 맞는 단가표에서 찾습니다(협의 단가 → 일반 단가).</Typography.Text>
          <Checkbox
            checked={split}
            onChange={(e) => {
              setSplit(e.target.checked)
              setDirect({})
              setDirectProcessing({})
            }}
          >
            직접 입력을 자재원가·가공비로 나눠 넣기
          </Checkbox>
        </Flex>
        {directIncomplete && <Alert type="warning" showIcon title="나눠 넣을 때는 자재원가와 가공비를 둘 다 넣어 주세요." />}
        <Table<MemberLine> rowKey="line_no" size="small" columns={columns} dataSource={detail.data?.lines ?? []} pagination={false} loading={detail.isLoading} />
        <AmountRows title="운반비" rows={transports} onChange={setTransports} />
        <AmountRows title="차감" rows={deductions} onChange={setDeductions} />
        <Flex>
          <Button type="primary" loading={create.isPending} disabled={chosen === null || directIncomplete} onClick={() => create.mutate()}>
            견적 저장
          </Button>
        </Flex>
        {create.isError && <Alert type="error" showIcon title={errorMessage(create.error)} />}
      </Flex>
    </Card>
  )
}

function QuoteDetail({ quoteId, canWrite }: { quoteId: number; canWrite: boolean }) {
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const quote = useQuery({
    queryKey: [...SITE_KEY, 'quote', quoteId],
    queryFn: () => apiFetch<SiteQuote>(`/qte/site-quotes/${quoteId}`),
  })
  const final = useMutation({
    mutationFn: () => apiFetch<SiteQuote>(`/qte/site-quotes/${quoteId}/final`, { method: 'POST' }),
    onSuccess: (saved) => {
      message.success(`${saved.revision}판을 최종 견적으로 표시했습니다.`)
      void queryClient.invalidateQueries({ queryKey: SITE_KEY })
    },
  })
  const data = quote.data
  if (quote.isError) return <Alert type="error" showIcon title={errorMessage(quote.error)} />
  if (!data) return null
  const columns: TableColumnsType<SiteQuoteLine> = [
    { title: '줄', dataIndex: 'line_no', width: 50 },
    { title: '종류', dataIndex: 'kind', width: 80, render: (k: SiteQuoteLine['kind']) => LINE_KIND[k] },
    { title: '이름', dataIndex: 'name' },
    {
      title: '규격(도면 → 견적)',
      key: 'spec',
      render: (_, l) =>
        l.quote_spec_code === null
          ? '-'
          : l.drawing_spec_code && l.drawing_spec_code !== l.quote_spec_code
            ? `${l.drawing_spec_code} → ${l.quote_spec_code}`
            : l.quote_spec_code,
    },
    { title: '길이(mm)', dataIndex: 'length_mm', render: num },
    { title: '수량', dataIndex: 'quantity', render: num },
    { title: '중량(kg)', dataIndex: 'weight_kg', render: num },
    ...(data.prices_hidden
      ? []
      : ([
          {
            title: '단가 출처',
            key: 'source',
            render: (_, l) => {
              if (l.kind !== 'member') return '-'
              const source = l.rate_source ? RATE_SOURCE[l.rate_source] : undefined
              return source ? <Tag color={source.color}>{source.text}</Tag> : <Tag color="red">단가 없음</Tag>
            },
          },
          { title: '단가', dataIndex: 'unit_price', render: num },
          { title: '금액', dataIndex: 'amount', render: num },
        ] as TableColumnsType<SiteQuoteLine>)),
  ]
  return (
    <Card
      size="small"
      title={
        <Flex gap={8} align="center" wrap>
          <span>
            견적 {data.site_no} · {data.revision}판
          </span>
          {data.is_final && <Tag color="green">최종</Tag>}
          {!data.is_complete && <Tag color="red">빠진 입력값 있음</Tag>}
          <DataSourceTag source={data.data_source} />
          <Typography.Text type="secondary">
            견적일자 {data.quote_date} · 부재 목록 #{data.member_list_id}
          </Typography.Text>
        </Flex>
      }
      extra={
        canWrite && !data.prices_hidden && !data.is_final ? (
          <Popconfirm title="이 판을 최종 견적으로 표시할까요?" okText="표시" cancelText="취소" onConfirm={() => final.mutate()}>
            <Button size="small" loading={final.isPending}>
              최종으로 표시
            </Button>
          </Popconfirm>
        ) : null
      }
    >
      <Flex vertical gap={8}>
        {data.prices_hidden && <Alert type="info" showIcon title="금액은 금액 권한이 있는 역할에만 보입니다. 중량까지만 표시합니다." />}
        {data.missing_inputs.length > 0 && (
          <Alert type="warning" showIcon title={`빠진 입력값(0으로 채우지 않습니다): ${data.missing_inputs.join(', ')}`} />
        )}
        {data.notes.map((note) => (
          <Alert key={note} type="info" showIcon title={note} />
        ))}
        <Table<SiteQuoteLine> rowKey="line_no" size="small" columns={columns} dataSource={data.lines ?? []} pagination={false} scroll={{ x: 1000 }} />
        <Flex gap={24} justify="flex-end">
          <Typography.Text>총중량 {num(data.total_weight_kg)} kg</Typography.Text>
          {!data.prices_hidden && <Typography.Text strong>합계 {data.total === null ? '계산할 수 없음' : `${num(data.total)} 원`}</Typography.Text>}
        </Flex>
        {final.isError && <Alert type="error" showIcon title={errorMessage(final.error)} />}
      </Flex>
    </Card>
  )
}

// 최종 견적 → 작업지시 건(구역 × 견적 규격)과 줄. 만들기는 공정 쓰기 권한이 있는 역할만 한다.
function SiteWorkOrdersCard({ site, finalQuote }: { site: Site; finalQuote: SiteQuote | undefined }) {
  const me = useMe()
  const { message } = App.useApp()
  const queryClient = useQueryClient()
  const canMake = me.permissions.PRC === 'write'
  const canRead = me.permissions.PRC !== undefined
  const [shipDate, setShipDate] = useState<Dayjs | null>(null)
  const orders = useQuery({
    queryKey: [...SITE_KEY, site.id, 'work-orders'],
    queryFn: () => apiFetch<SiteWorkOrders>(`/prc/sites/${site.id}/work-orders`),
    enabled: canRead,
  })
  const make = useMutation({
    mutationFn: () =>
      apiFetch<SiteWorkOrders>(`/prc/site-quotes/${finalQuote?.id}/work-orders`, {
        method: 'POST',
        body: { order_confirmed_at: dayjs().toISOString(), planned_ship_date: shipDate ? shipDate.format('YYYY-MM-DD') : null },
      }),
    onSuccess: (made) => {
      message.success(`작업지시 ${made.items.length}건을 만들었습니다.`)
      void queryClient.invalidateQueries({ queryKey: SITE_KEY })
    },
  })
  if (!canRead) return null
  const items = orders.data?.items ?? []
  const columns: TableColumnsType<SiteWorkOrder> = [
    { title: '수주번호 - 순번', key: 'no', render: (_, o) => `${o.order_no} - ${o.work_order_seq}` },
    { title: '작업지시서', key: 'revision', render: (_, o) => `${o.work_order_no ?? '-'} (${o.revision}판)` },
    { title: '구역', dataIndex: 'zone', render: (v: string | null) => v ?? '구역 없음' },
    { title: '규격', dataIndex: 'spec_code', render: (v: string | null) => v ?? '-' },
    { title: '줄', key: 'lines', render: (_, o) => `${o.lines.length}줄` },
    { title: '계획 수량', dataIndex: 'planned_quantity', render: num },
    { title: '출고 예정일', dataIndex: 'planned_ship_date', render: (v: string | null) => v ?? '-' },
  ]
  const lineColumns: TableColumnsType<SiteWorkOrder['lines'][number]> = [
    { title: '줄', dataIndex: 'line_no', width: 50 },
    { title: '이름(기호)', dataIndex: 'name' },
    { title: '길이(mm)', dataIndex: 'length_mm', render: num },
    { title: '수량', dataIndex: 'quantity', render: num },
    { title: '다발 번호', dataIndex: 'bundle_no', render: (v: string | null) => v ?? '-' },
    { title: '생산', dataIndex: 'is_produced', render: (v: boolean) => (v ? <Tag color="green">만듦</Tag> : <Tag>전</Tag>) },
  ]
  return (
    <Card size="small" title={`작업지시 (${site.site_no})`}>
      <Flex vertical gap={8}>
        <Typography.Text type="secondary">
          최종으로 표시한 견적의 부재 목록을 구역 × 규격으로 묶어 작업지시 건을 만듭니다. 한 건 안의 줄이 부재(이름·길이·수량)입니다.
        </Typography.Text>
        {items.length === 0 && canMake && (
          <Flex gap={8} wrap align="center">
            <DatePicker placeholder="출고 예정일(선택)" value={shipDate} onChange={setShipDate} />
            <Button type="primary" disabled={!finalQuote} loading={make.isPending} onClick={() => make.mutate()}>
              최종 견적으로 작업지시 만들기
            </Button>
            {!finalQuote && <Typography.Text type="secondary">먼저 견적 한 판을 최종으로 표시해 주세요.</Typography.Text>}
          </Flex>
        )}
        {items.length > 0 && <WorkOrderRevisionAlert key={finalQuote?.id} siteId={site.id} />}
        {make.isError && <Alert type="error" showIcon title={errorMessage(make.error)} />}
        {orders.isError && <Alert type="error" showIcon title={errorMessage(orders.error)} />}
        <Table<SiteWorkOrder>
          rowKey="id"
          size="small"
          columns={columns}
          dataSource={items}
          loading={orders.isLoading}
          pagination={false}
          locale={{ emptyText: '만든 작업지시가 없습니다.' }}
          expandable={{
            expandedRowRender: (o) => <Table rowKey="id" size="small" columns={lineColumns} dataSource={o.lines} pagination={false} />,
          }}
        />
        {items.length > 0 && <WorkOrderHistoryList siteId={site.id} />}
      </Flex>
    </Card>
  )
}

export function SiteQuotePage() {
  const me = useMe()
  const canWrite = me.permissions.QTE === 'write'
  const queryClient = useQueryClient()
  const state = useSite()
  const { site } = state
  const [picked, setPicked] = useState<number | null>(null)
  const quotes = useQuery({
    queryKey: [...SITE_KEY, site?.id, 'quotes'],
    queryFn: () => apiFetch<{ items: SiteQuote[] }>(`/qte/sites/${site?.id}/quotes`),
    enabled: site !== null,
  })
  const lists = useQuery({
    queryKey: [...SITE_KEY, site?.id, 'member-lists'],
    queryFn: () => apiFetch<{ items: MemberList[] }>(`/qte/sites/${site?.id}/member-lists`),
    enabled: site !== null,
  })
  const items = quotes.data?.items ?? []
  const quoteId = items.some((q) => q.id === picked) ? picked : (items.at(-1)?.id ?? null)
  const columns: TableColumnsType<SiteQuote> = [
    { title: '판', dataIndex: 'revision', width: 60, render: (v: number) => `${v}판` },
    { title: '견적일자', dataIndex: 'quote_date' },
    { title: '부재 목록', dataIndex: 'member_list_id', render: (v: number) => `#${v}` },
    { title: '총중량(kg)', dataIndex: 'total_weight_kg', render: num },
    { title: '합계(원)', key: 'total', render: (_, q) => (q.prices_hidden ? '권한 없음' : q.total === null ? '계산할 수 없음' : num(q.total)) },
    {
      title: '표시',
      key: 'flags',
      render: (_, q) => (
        <Flex gap={4}>
          {q.is_final && <Tag color="green">최종</Tag>}
          {!q.is_complete && <Tag color="red">빠진 입력값</Tag>}
        </Flex>
      ),
    },
    { title: '만든 때', dataIndex: 'created_at', render: (v: string) => dayjs(v).format('MM-DD HH:mm') },
  ]
  return (
    <>
      {/* 화면 제목은 이 화면을 감싸는 틀(QuoteWorkspacePage)이 그린다 */}
      <Flex vertical gap={16}>
        <SitePicker state={state} />
        {site && (
          <Card size="small" title="견적의 판 (행을 누르면 아래에 줄이 보입니다)">
            {quotes.isError && <Alert type="error" showIcon title={errorMessage(quotes.error)} />}
            <Table<SiteQuote>
              rowKey="id"
              size="small"
              columns={columns}
              dataSource={items}
              loading={quotes.isLoading}
              pagination={false}
              locale={{ emptyText: '저장한 견적이 없습니다.' }}
              rowSelection={{ type: 'radio', selectedRowKeys: quoteId === null ? [] : [quoteId], onChange: (keys) => setPicked(Number(keys[0])) }}
              onRow={(q) => ({ onClick: () => setPicked(q.id), style: { cursor: 'pointer' } })}
            />
          </Card>
        )}
        {site && quoteId !== null && <QuoteDetail key={quoteId} quoteId={quoteId} canWrite={canWrite} />}
        {site && <SiteWorkOrdersCard site={site} finalQuote={items.find((q) => q.is_final)} />}
        {site && canWrite && (
          <NewQuoteCard
            site={site}
            lists={lists.data?.items ?? []}
            onCreated={(quote) => {
              setPicked(quote.id)
              void queryClient.invalidateQueries({ queryKey: SITE_KEY })
            }}
          />
        )}
        <Card size="small" title="기준정보 (규격 · 단가 · 거래처별 대응표)">
          <SiteMastersPanel canWrite={canWrite} />
        </Card>
      </Flex>
    </>
  )
}
