// 회사별 말(서버의 회사 프로필 → /auth/me). 화면 코드는 회사 고유의 말을 직접 적지 않고 여기서 읽는다.
// 값은 로그인 정보(me)를 받을 때 한 번 넣는다(AuthProvider). 한 실행 환경에는 한 회사만 있다.
import type { Me } from '../api/types'

export type CompanyWordKey = 'production_order' | 'product_model' | 'ml_input_examples' | 'shipping_document_examples'

interface CompanyWords {
  terms: Partial<Record<string, string>>
  finalProcessName: string
  finalStageLabel: string
  undecided: string
  importForms: string[]
  manyWorkOrders: boolean
  manyLots: boolean
  shipmentColumns: [string, string][]
  shipmentLineColumns: [string, string][]
  dueDatesVisible: boolean
  productLabel: string
}

const EMPTY: CompanyWords = {
  dueDatesVisible: true,
  productLabel: '제품',
  shipmentColumns: [],
  shipmentLineColumns: [],
  terms: {},
  finalProcessName: '',
  finalStageLabel: '',
  undecided: '',
  importForms: [],
  manyWorkOrders: false,
  manyLots: false,
}
let current: CompanyWords = EMPTY

export function setCompanyWords(me: Me | null): void {
  current =
    me === null
      ? EMPTY
      : {
          terms: me.terms,
          finalProcessName: me.final_process_name,
          finalStageLabel: me.final_stage_label,
          undecided: me.undecided_label,
          importForms: me.import_forms,
          manyWorkOrders: me.many_work_orders,
          manyLots: me.many_lots,
          shipmentColumns: me.shipment_columns,
          shipmentLineColumns: me.shipment_line_columns,
          dueDatesVisible: me.due_dates_visible,
          productLabel: me.product_label,
        }
}

// 납기 비율을 숨긴 환경에서는 건마다의 납기와 늦은 날수도 보이지 않는다(출하일과 견주면 비율이 된다)
export function dueDatesHidden(): boolean {
  return !current.dueDatesVisible
}

// 건의 이름(product_name) 칸의 머리글. 보통 "제품", 그 칸에 현장 이름이 든 환경은 "현장"
export function productLabel(): string {
  return current.productLabel
}

// 회사별 말 하나. 회사 프로필에 없으면 서버가 "… 계획서 기준 미정"을 준다.
export function word(key: CompanyWordKey): string {
  return current.terms[key] ?? current.undecided
}

// 마지막 공정(이 공정이 끝나면 만든 것으로 본다)의 이름. 공정 목록이 없으면 미정 문구.
export function finalProcessName(): string {
  return current.finalProcessName
}

// 화면에서 마지막 단계를 부르는 짧은 말(열 이름, "… 완료 / … 전" 꼬리표). 회사 프로필에 없으면 마지막 공정 이름.
export function finalStageLabel(): string {
  return current.finalStageLabel
}

export function undecidedLabel(): string {
  return current.undecided
}

// 추적 구조(회사 프로필): 수주 1건에 만드는 일(작업지시)이 여러 건인가
export function manyWorkOrders(): boolean {
  return current.manyWorkOrders
}

// 추적 구조(회사 프로필): 만드는 일 한 건에 제품 LOT(출하)이 여러 개인가
export function manyLots(): boolean {
  return current.manyLots
}

// 출하 화면 "오늘 나갈 것"의 칸 순서와 머리글([칸, 머리글]). 회사 프로필에 없으면 공통 기본 순서
const DEFAULT_SHIPMENT_COLUMNS: [string, string][] = [
  ['to', '받는 곳'],
  ['item', '품명'],
  ['quantity', '수량'],
  ['shipment_no', '출하번호'],
  ['lot', '제품 LOT'],
  ['date', '출하 예정일'],
]
export function shipmentColumns(): [string, string][] {
  return current.shipmentColumns.length > 0 ? current.shipmentColumns : DEFAULT_SHIPMENT_COLUMNS
}

// 출하 줄(출하 서류의 줄) 표의 칸 순서와 머리글. 비어 있으면 출하 줄을 보이지 않는다
export function shipmentLineColumns(): [string, string][] {
  return current.shipmentLineColumns
}

// 목록의 행을 구분하는 키. 수주 1건에 만드는 일이 여러 건일 수 있어 작업지시번호를 붙인다.
// 작업지시번호를 아직 받지 않은 줄이 한 수주에 여럿일 수 있어, 번호가 없으면 줄마다 다른 순번을 붙인다.
const unnumbered = new WeakMap<object, number>()
let unnumberedCount = 0
export function orderRowKey(row: { order_no: string; work_order_no?: string | null }): string {
  if (row.work_order_no) return `${row.order_no}|${row.work_order_no}`
  let at = unnumbered.get(row)
  if (at === undefined) {
    at = ++unnumberedCount
    unnumbered.set(row, at)
  }
  return `${row.order_no}|#${at}`
}

// 이 회사가 쓰는 양식 가져오기(HUB-01 탭)
export function hasImportForm(form: string): boolean {
  return current.importForms.includes(form)
}
