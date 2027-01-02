// "주문 따라가기"에 쓰는 자료 읽기 (QTE-01~03, HUB-02, PRC-01, SHP-01~03). 보기만 하고 저장하지 않는다.
// - 있는 API만 쓴다. 현장 하나의 자료를 한 번에 읽고, 그 현장의 것이 아닌 줄은 여기서 버린다.
// - 역할이 볼 수 없는 자료(403)는 비워 둔다(화면이 "볼 수 없습니다"로 적는다).
import { useQueries, useQuery } from '@tanstack/react-query'
import { ApiError, apiFetch } from '../../../api/client'
import { useMe } from '../../../auth/context'
import { CASE_KEY, type OrderCase } from '../../../components/currentCase'

export interface Line {
  name: string
  spec: string
  length: number
  quantity: number
}
export interface Drawing {
  cad_file_id: number
  file_name: string
  member_line_count: number | null
  created_at: string
}
export interface Estimate {
  estimate_no: string
  quote_date: string
  total_amount: string
  status: string
  source_type: string
  source_id: number | null
  sections: { key: string; lines: { cells: { field: string; value: string | null; text_value: string | null }[]; derived: Record<string, string>; amount: string | null }[] }[] | null
  summary: { key: string; label: string; amount: string; strong: boolean }[] | null
}
export interface Sales {
  order_no: string
  line_no: number
  order_date: string
  customer_name: string
  item_name: string
  quantity: string
  due_date: string | null
  drawing_no: string | null
}
export interface WorkOrder {
  id: number
  order_no: string
  work_order_no: string | null
  spec_code: string | null
  product_name: string
  planned_quantity: string | null
  due_date: string | null
  lines: { name: string; length_mm: string; quantity: string; is_produced: boolean }[]
}
export interface Trace {
  order: { work_order_no: string | null; site_id: number | null }
  processes: { process_code: string; process_name: string; started_at: string | null; ended_at: string | null }[]
  inspections: { inspection_type: string; inspection_name: string; result: string; inspected_at: string }[]
  materials: { lot_no: string; received_on: string; supplier_name: string; material_grade: string; spec: string; latest_inspection: string | null }[]
}
export interface Shipped {
  id: number
  shipment_no: string
  product_lot_no: string
  production_order_id: number
  quantity: string | null
  shipped_at: string | null
}
export interface Story {
  info: OrderCase
  drawings: Drawing[] | null
  members: Line[] | null
  estimate: Estimate | null
  // 견적이 있는데 내 역할이 볼 수 없다
  estimateHidden: boolean
  sales: Sales[]
  works: WorkOrder[]
  traces: Map<number, Trace>
  shipments: Shipped[]
}

// 역할이 볼 수 없거나 없는 자료는 null
async function may<T>(promise: Promise<T>): Promise<T | null> {
  try {
    return await promise
  } catch (error) {
    if (error instanceof ApiError && (error.status === 403 || error.status === 404)) return null
    throw error
  }
}

interface ListHead {
  id: number
  site_id: number
  status: string
}
interface ListDetail extends ListHead {
  lines: { name: string; spec_code: string; length_mm: string; quantity: string }[] | null
}

async function loadSales(info: OrderCase, customer: string | undefined): Promise<Sales[]> {
  const step = info.steps.find((s) => s.key === 'sales')
  if (step?.state !== 'done' || !step.detail) return []
  const out: Sales[] = []
  for (let page = 1; page <= 5; page += 1) {
    const found = await may(
      apiFetch<{ items: Sales[]; total: number; page_size: number }>('/hub/sales-orders', { query: { customer_code: customer, page, page_size: 200 } }),
    )
    if (found === null) break
    out.push(...found.items.filter((s) => s.order_no === step.detail && s.customer_name === info.customer_name))
    if (out.length > 0 || page * found.page_size >= found.total) break
  }
  return out.sort((a, b) => a.line_no - b.line_no)
}

// 내 역할이 볼 수 있는 것. 볼 수 없는 것은 부르지 않는다(실제 권한 검사는 서버)
interface Can {
  quotes: boolean
  prices: boolean
  sales: boolean
  ships: boolean
}

async function loadStory(site: number, customer: string | undefined, can: Can): Promise<Story> {
  const info = await apiFetch<OrderCase>('/flow/case', { query: { site } })
  const estimateId = Number(new URL(info.steps.find((s) => s.key === 'estimate')?.link ?? '/', window.location.origin).searchParams.get('estimate'))
  const orderNo = info.orders[0]?.order_no
  const ids = new Set(info.orders.map((o) => o.id))
  const [drawings, lists, estimate, sales, works, shipments, traces] = await Promise.all([
    can.quotes ? may(apiFetch<{ items: Drawing[] }>(`/qte/sites/${site}/drawings`)) : null,
    can.quotes ? may(apiFetch<{ items: ListHead[] }>(`/qte/sites/${site}/member-lists`)) : null,
    can.quotes && can.prices && estimateId > 0 ? may(apiFetch<Estimate>(`/qte/estimates/${estimateId}`)) : null,
    can.sales ? loadSales(info, customer) : [],
    ids.size > 0 ? may(apiFetch<{ items: WorkOrder[] }>(`/prc/sites/${site}/work-orders`)) : null,
    can.ships && orderNo ? may(apiFetch<{ items: Shipped[] }>('/shp/shipments', { query: { q: orderNo, page_size: 100 } })) : null,
    Promise.all(
      info.orders.slice(0, 20).map(async (o) => {
        const trace = can.ships && o.work_order_no ? await may(apiFetch<Trace>('/shp/lot-trace', { query: { q: o.work_order_no } })) : null
        return [o.id, trace] as const
      }),
    ),
  ])
  const heads = (lists?.items ?? []).filter((l) => l.site_id === site)
  // 견적이 쓴 부재 목록, 없으면 확정한 것, 그것도 없으면 가장 최근 것(서버 /flow/case와 같은 순서)
  const newest = [...heads].sort((a, b) => b.id - a.id)
  const head = newest.find((l) => l.id === estimate?.source_id) ?? newest.find((l) => l.status === 'confirmed') ?? newest[0]
  const detail = head ? await may(apiFetch<ListDetail>(`/qte/member-lists/${head.id}`)) : null
  const mine = estimate !== null && heads.some((l) => l.id === estimate.source_id)
  return {
    info,
    drawings: drawings?.items ?? null,
    members: detail?.lines?.map((l) => ({ name: l.name, spec: l.spec_code, length: Number(l.length_mm), quantity: Number(l.quantity) })) ?? null,
    estimate: mine ? estimate : null,
    estimateHidden: estimateId > 0 && !mine,
    sales,
    works: (works?.items ?? []).filter((w) => ids.has(w.id)),
    traces: new Map(traces.flatMap(([id, trace]) => (trace !== null && trace.order.site_id === site ? [[id, trace] as const] : []))),
    shipments: (shipments?.items ?? []).filter((s) => ids.has(s.production_order_id)).sort((a, b) => a.id - b.id),
  }
}

export function useStory(site: number | null, customer: string | undefined) {
  const me = useMe()
  const can: Can = {
    quotes: me.permissions.QTE !== undefined,
    prices: me.can_view_prices,
    sales: me.permissions.HUB !== undefined,
    ships: me.permissions.SHP !== undefined,
  }
  return useQuery({
    queryKey: [...CASE_KEY, 'story', site, customer, can],
    queryFn: () => loadStory(site ?? 0, customer, can),
    enabled: site !== null,
  })
}

// ---- 고를 수 있는 주문 -------------------------------------------------------------------------

export interface Choice {
  site: number
  title: string
  customer: string
  customerCode: string | undefined
  finished: boolean
  // 지금 단계 이름(끝났으면 빈 값)
  now: string
}

const MAX_CHOICES = 30

export const isFinished = (info: OrderCase) => info.orders.length > 0 && info.steps.every((s) => s.state === 'done' || s.state === 'skipped')

// 현장마다 단계를 읽는다. 현장 목록을 볼 수 없는 역할은 출하 목록의 수주번호로 찾는다
export function useChoices(): { choices: Choice[]; loading: boolean; failed: boolean } {
  const canSites = useMe().permissions.QTE !== undefined
  const refs = useQuery({
    queryKey: [...CASE_KEY, 'story-list', canSites],
    queryFn: async (): Promise<{ query: { site?: number; order?: string }; code?: string }[]> => {
      if (canSites) {
        const sites = await apiFetch<{ items: { id: number; customer_code: string }[] }>('/qte/sites')
        return [...sites.items]
          .sort((a, b) => b.id - a.id)
          .slice(0, MAX_CHOICES)
          .map((s) => ({ query: { site: s.id }, code: s.customer_code }))
      }
      const page = await apiFetch<{ items: { order_no: string }[] }>('/shp/shipments', { query: { page_size: 100 } })
      return [...new Set(page.items.map((s) => s.order_no))].slice(0, MAX_CHOICES).map((order) => ({ query: { order } }))
    },
  })
  const cases = useQueries({
    queries: (refs.data ?? []).map((ref) => ({
      queryKey: [...CASE_KEY, 'story-case', ref.query],
      queryFn: () => may(apiFetch<OrderCase>('/flow/case', { query: ref.query })),
    })),
  })
  const choices: Choice[] = []
  cases.forEach((found, index) => {
    const info = found.data
    if (!info || choices.some((c) => c.site === info.site_id)) return
    choices.push({
      site: info.site_id,
      title: info.title,
      customer: info.customer_name,
      customerCode: refs.data?.[index].code,
      finished: isFinished(info),
      now: info.steps.find((s) => s.state === 'now')?.label ?? '',
    })
  })
  return { choices, loading: refs.isLoading || cases.some((c) => c.isLoading), failed: refs.isError || cases.some((c) => c.isError) }
}

// ---- 이어지는 값 --------------------------------------------------------------------------------

// 규격 앞 글자로 부르는 이름. 모르는 것은 규격 그대로 적는다
export function kindOf(spec: string): string {
  if (spec.startsWith('C-')) return 'C형강'
  if (spec.startsWith('SQ-')) return '각관'
  return spec
}

export type Amounts = Map<string, number>

export function amountsOf(rows: { kind: string; quantity: number }[]): Amounts {
  const out: Amounts = new Map()
  for (const row of rows) out.set(row.kind, (out.get(row.kind) ?? 0) + row.quantity)
  return out
}

const cellOf = (cells: { field: string; value: string | null; text_value: string | null }[], field: string) => cells.find((c) => c.field === field)

export function estimateLines(estimate: Estimate): (Line & { weight: number | null; amount: number | null })[] {
  return (estimate.sections?.find((s) => s.key === 'members')?.lines ?? []).map((l) => ({
    name: cellOf(l.cells, 'name')?.text_value ?? '',
    spec: cellOf(l.cells, 'spec')?.text_value ?? '',
    length: Number(cellOf(l.cells, 'length')?.value ?? 0),
    quantity: Number(cellOf(l.cells, 'quantity')?.value ?? 0),
    weight: l.derived.weight === undefined ? null : Number(l.derived.weight),
    amount: l.amount === null ? null : Number(l.amount),
  }))
}

// 서류마다 적힌 종류별 수량. 그 서류에 수량이 없으면 null(지어내지 않는다)
export function quantities(story: Story): (Amounts | null)[] {
  const { members, estimate, sales, works, shipments } = story
  const made = works.flatMap((w) => w.lines.filter((l) => l.is_produced).map((l) => ({ kind: kindOf(w.spec_code ?? w.product_name), quantity: Number(l.quantity) })))
  const sent = shipments.filter((s) => s.shipped_at !== null)
  const workOf = new Map(works.map((w) => [w.id, w]))
  return [
    null,
    members && members.length > 0 ? amountsOf(members.map((l) => ({ kind: kindOf(l.spec), quantity: l.quantity }))) : null,
    estimate ? amountsOf(estimateLines(estimate).map((l) => ({ kind: kindOf(l.spec), quantity: l.quantity }))) : null,
    sales.length > 0 ? amountsOf(sales.map((s) => ({ kind: s.item_name, quantity: Number(s.quantity) }))) : null,
    works.length > 0
      ? amountsOf(works.flatMap((w) => w.lines.map((l) => ({ kind: kindOf(w.spec_code ?? w.product_name), quantity: Number(l.quantity) }))))
      : null,
    made.length > 0 ? amountsOf(made) : null,
    null,
    sent.length > 0 && sent.every((s) => s.quantity !== null && workOf.has(s.production_order_id))
      ? amountsOf(
          sent.map((s) => {
            const work = workOf.get(s.production_order_id)
            return { kind: kindOf(work?.spec_code ?? work?.product_name ?? ''), quantity: Number(s.quantity) }
          }),
        )
      : null,
  ]
}

const lineKey = (l: Line) => [l.name, l.spec, l.length, l.quantity].join('|')

// 총 중량은 견적에서만 계산한다. 다른 서류는 줄(이름·규격·길이·수량)이 견적과 모두 같을 때만 같은 중량이다
export function estimateWeight(estimate: Estimate | null): number | null {
  if (!estimate) return null
  const weights = estimateLines(estimate).map((l) => l.weight)
  return weights.length === 0 || weights.some((w) => w === null) ? null : weights.reduce<number>((sum, w) => sum + (w ?? 0), 0)
}

export function sameLines(estimate: Estimate | null, lines: Line[] | null): boolean {
  if (!estimate || !lines || lines.length === 0) return false
  const left = estimateLines(estimate).map(lineKey).sort()
  const right = lines.map(lineKey).sort()
  return left.length === right.length && left.every((key, index) => key === right[index])
}

export const workLines = (works: WorkOrder[]): Line[] =>
  works.flatMap((w) => w.lines.map((l) => ({ name: l.name, spec: w.spec_code ?? '', length: Number(l.length_mm), quantity: Number(l.quantity) })))
