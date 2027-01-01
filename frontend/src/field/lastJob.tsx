// 현장 화면에서 하던 작업 (PRC-01). 이 탭에서 마지막으로 연 작업을 기억해, 오늘 작업으로 나오거나
// 새로 고쳐도 하던 주문이 먼저 보이게 한다. 작업 화면에서는 "지금 주문"과 그 주문으로 돌아가는 단추를 보인다.
import { createContext, useContext, useEffect, useSyncExternalStore, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { pickCase, useCase } from '../components/currentCase'
import type { OrderCard } from './types'
import { BigButton } from './buttons'

const STORE = 'current-field-job'

export interface LastJob {
  job_id: number | null
  order_id: number
  order_no: string
  work_order_no: string | null
  site_id: number | null
  customer_name: string
}

function read(): LastJob | null {
  try {
    const saved: unknown = JSON.parse(window.sessionStorage.getItem(STORE) ?? 'null')
    return typeof saved === 'object' && saved !== null && 'order_id' in saved && 'order_no' in saved ? (saved as LastJob) : null
  } catch {
    return null
  }
}

let last: LastJob | null = read()
const listeners = new Set<() => void>()

export function useLastJob(): LastJob | null {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => last,
  )
}

// 작업 화면이 열릴 때마다 부른다
export function useRememberJob(card: OrderCard): void {
  const { job_id, order_id, order_no, work_order_no, site_id, customer_name } = card
  useEffect(() => {
    last = { job_id, order_id, order_no, work_order_no, site_id, customer_name }
    window.sessionStorage.setItem(STORE, JSON.stringify(last))
    listeners.forEach((listener) => listener())
  }, [job_id, order_id, order_no, work_order_no, site_id, customer_name])
}

const ShownOrder = createContext<LastJob | null>(null)

export function FieldOrder({ order, children }: { order: LastJob | null; children: ReactNode }) {
  return <ShownOrder value={order}>{children}</ShownOrder>
}

// 화면 틀이 쓰는 것: 제목 위의 "지금 주문" 한 줄과 돌아가는 단추. 볼 주문이 없으면 둘 다 없다
export function useShownOrder(): { line: ReactNode; back: ReactNode } {
  const order = useContext(ShownOrder)
  const navigate = useNavigate()
  // 현장 견적에서 만든 작업지시만 읽는다(이어진 현장이 없으면 부르지 않는다)
  const site = useCase(order?.site_id ? { site: order.site_id } : null).data
  if (order === null) return { line: null, back: null }
  const go = () => {
    if (site) pickCase(site.site_id)
    void navigate(`/prc-01?q=${encodeURIComponent(order.order_no)}`)
  }
  return {
    line: (
      <div className="pop-order" data-testid="pop-order">
        지금 주문 · {[site?.title, order.customer_name, order.order_no].filter(Boolean).join(' · ')}
      </div>
    ),
    back: <BigButton onClick={go}>이 주문으로 돌아가기</BigButton>,
  }
}
