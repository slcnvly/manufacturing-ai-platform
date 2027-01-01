// 지금 보고 있는 주문 한 건 (QTE-01~03, HUB-01, PRC-01, SHP-01, SHP-03).
// - 현장 단위 견적 구조를 쓰는 회사에서만 쓴다(me.site_quotes). 단계와 다음 할 일은 서버(/flow/case)가 정한다.
// - 주소에 현장·견적·수주번호가 있으면 그 주문을 고른다. 주소에 없는 화면(수주 엑셀, 입고 등)으로 옮겨도
//   같은 주문을 이어 보도록 현장 번호를 이 탭에만 기억한다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import { useLocation, useNavigate } from 'react-router'
import { apiFetch } from '../api/client'
import { useMe } from '../auth/context'

export interface CaseLink {
  label: string
  link: string
  can_act: boolean
}
export interface CaseStep {
  key: string
  label: string
  state: 'done' | 'now' | 'todo' | 'skipped'
  detail: string
  link: string
}
export interface CaseOrder {
  id: number
  order_no: string
  work_order_no: string | null
  product_name: string
  planned_quantity: string | null
  due_date: string | null
  product_lot_no: string | null
  shipped: boolean
  checks: { code: string; name: string; result: 'pass' | 'fail' | null }[]
}
export interface OrderCase {
  site_id: number
  site_no: string
  title: string
  customer_name: string
  steps: CaseStep[]
  next: CaseLink | null
  waiting: string | null
  also: CaseLink[]
  orders: CaseOrder[]
  sales_orders: { order_no: string; due_date: string | null; lines: number; quantity: string; remarks: string | null; linked: boolean }[]
  new_lots: { lot_no: string; material_grade: string; spec: string; result: 'pass' | 'fail' | null }[]
}
export interface CaseRef {
  site?: number
  estimate?: number
  order?: string
}

export const CASE_KEY = ['flow', 'case'] as const

// ---- 고른 주문(이 탭에만) -----------------------------------------------------------------

const STORE = 'current-case'
interface Picked {
  site: number | null
  // "닫기"를 누른 주소. 같은 주소에 있는 동안에는 다시 열지 않는다
  closed: string | null
  // 같은 화면을 새로 여는 횟수(주소의 값을 처음 한 번만 읽는 화면을 다시 그리게 한다)
  visit: number
}

function firstPicked(): Picked {
  const site = Number(window.sessionStorage.getItem(STORE))
  return { site: Number.isInteger(site) && site > 0 ? site : null, closed: null, visit: 0 }
}

let picked: Picked = firstPicked()
const listeners = new Set<() => void>()

function update(next: Partial<Picked>) {
  picked = { ...picked, ...next }
  if (picked.site === null) window.sessionStorage.removeItem(STORE)
  else window.sessionStorage.setItem(STORE, String(picked.site))
  listeners.forEach((listener) => listener())
}

function usePicked(): Picked {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => picked,
  )
}

export function pickCase(site: number) {
  if (picked.site !== site || picked.closed !== null) update({ site, closed: null })
}

export function closeCase(address: string) {
  update({ site: null, closed: address })
}

export function useVisit(): number {
  return usePicked().visit
}

// 그 주소로 간다. 이미 그 화면에 있어도 새로 연다
export function useGo(): (link: string) => void {
  const navigate = useNavigate()
  return useCallback(
    (link: string) => {
      update({ visit: picked.visit + 1 })
      void navigate(link)
    },
    [navigate],
  )
}

// ---- 읽기 ---------------------------------------------------------------------------------

export function useCase(ref: CaseRef | null) {
  const me = useMe()
  const known = ref !== null && (ref.site !== undefined || ref.estimate !== undefined || ref.order !== undefined)
  return useQuery({
    queryKey: [...CASE_KEY, ref],
    // 찾는 말(order)에 이어진 현장이 없으면 null이다
    queryFn: () => apiFetch<OrderCase | null>('/flow/case', { query: { ...ref } }),
    enabled: me.site_quotes && me.permissions.PRC !== undefined && known,
    // 도면을 읽는 동안만 다시 부른다
    refetchInterval: (query) => (query.state.data?.waiting ? 3000 : false),
  })
}

// 주소에서 주문을 알아낸다. 찾는 말(q)은 작업지시·출하 화면에서만 수주번호로 본다
function refOf(pathname: string, search: string): CaseRef | null {
  const params = new URLSearchParams(search)
  const site = Number(params.get('site'))
  if (Number.isInteger(site) && site > 0) return { site }
  const estimate = Number(params.get('estimate') ?? params.get('todo'))
  if (Number.isInteger(estimate) && estimate > 0) return { estimate }
  const order = params.get('q')?.trim()
  if (order && order.length <= 50 && (pathname === '/prc-01' || pathname === '/shp-01')) return { order }
  return null
}

export function useCurrentCase(): { data: OrderCase | undefined; close: () => void } {
  const { pathname, search } = useLocation()
  const { site, closed } = usePicked()
  const address = pathname + search
  const ref = closed === address ? null : refOf(pathname, search)
  const byAddress = useCase(ref)
  const byPicked = useCase(ref === null || byAddress.isError || byAddress.data === null ? (site === null ? null : { site }) : null)
  const client = useQueryClient()
  const found = byAddress.data
  useEffect(() => {
    if (!found) return
    pickCase(found.site_id)
    // 주소에 번호가 없는 화면으로 옮기면 현장 번호로 읽는다. 옛 단계가 잠깐 보이지 않게 지금 것을 넣어 둔다
    client.setQueryData([...CASE_KEY, { site: found.site_id }], found)
  }, [client, found])
  return { data: byAddress.data ?? byPicked.data ?? undefined, close: () => closeCase(address) }
}
