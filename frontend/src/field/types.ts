// 현장 화면(/pop)의 API 모양(backend/app/field_api.py). 수량과 측정값은 서버가 글자로 준다(소수 오차 방지).

export interface CodeName {
  code: string
  name: string
}

export interface FieldSetup {
  processes: (CodeName & { outsourced: boolean })[]
  default_process: string
  inspection_process: string
  lot_process: string
  pause_reasons: CodeName[]
  work_types: CodeName[]
  completed_scopes: string[]
  uses_quantity: boolean
  uses_parts: boolean
  size_unit: string
  locations: { id: number; code: string; name: string }[]
  can_write: boolean
  can_inspect: boolean
  can_ship: boolean
  can_approve_drawing: boolean
}

export interface OrderCard {
  // 없으면 아직 고르지 않은 작업지시다
  job_id: number | null
  order_id: number
  order_no: string
  work_order_no: string | null
  // 현장 견적에서 만든 작업지시만 있다
  site_id: number | null
  product_name: string
  customer_name: string
  due_date: string | null
  planned_quantity: string | null
  process_code: string
  process_name: string
  part: string
  line_name: string | null
  rework_seq: number
  started: boolean
  remaining: string[]
  closed_at: string | null
}

export interface Today {
  work_date: string
  process_code: string
  in_progress: OrderCard[]
  waiting: OrderCard[]
  waiting_total: number
  done: OrderCard[]
}

export interface FieldLine {
  id: number
  line_no: number
  name: string
  length_mm: string
  quantity: string
  is_produced: boolean
}

export interface OrderChoices {
  order: OrderCard
  parts: string[]
  lines: FieldLine[]
  // 고를 것이 없다: 창을 보이지 않고 바로 연다
  no_choice: boolean
}

export interface FieldMaterial {
  lot_no: string
  material_grade: string
  spec: string
  heat_no: string | null
  mill_cert_no: string | null
  incoming_result: string | null
}

export type CheckStage = 'start' | 'close' | 'ship'

export interface FieldCheck {
  code: string
  label: string
  stage: CheckStage
  allow_not_applicable: boolean
  result: 'ok' | 'not_applicable' | null
  note: string | null
  checked_by: string | null
}

export type PersonState = 'work' | 'pause' | 'stopped'

export interface FieldPerson {
  user_id: number
  name: string
  is_me: boolean
  state: PersonState
  pause_reason: string | null
  first_started_at: string
  last_ended_at: string | null
  elapsed_seconds: number
  pause_seconds: number
  net_seconds: number
}

export interface FieldMeasurement {
  item_name: string
  value: string
  unit: string | null
  criterion: string | null
  lower_limit: string | null
  upper_limit: string | null
}

export interface FieldStandard {
  item_name: string
  criterion: string
  method: string | null
  lower_limit: string | null
  upper_limit: string | null
  unit: string | null
}

export type Applicability = 'required' | 'applicable' | 'undecided' | 'not_applicable'

export interface FieldInspection {
  code: string
  name: string
  applicability: Applicability
  basis: string | null
  standards: FieldStandard[]
  latest: {
    result: 'pass' | 'fail'
    inspected_at: string
    inspector: string | null
    instrument: string | null
    details: string | null
    measurements: FieldMeasurement[]
    files: { id: number; file_name: string }[]
  } | null
}

export interface Remaining {
  code: string
  label: string
}

export interface JobDetail {
  id: number
  server_time: string
  card: OrderCard
  // 이 제품이 거치는 공정(순서대로). 이름은 setup.processes에서 찾는다
  process_codes: string[]
  line: FieldLine | null
  // 전체 줄을 한 번에 하는 작업이면 그 작업지시의 줄(줄을 골라 연 작업이면 빈 목록)
  order_lines: FieldLine[]
  target_quantity: string | null
  drawing: {
    cad_file_id: number | null
    drawing_no: string
    revision: string
    note: string | null
    approved_by: string
    approved_at: string
  } | null
  suggested_drawing_no: string | null
  drawing_files: { cad_file_id: number; file_name: string }[]
  bom: { part: string; item_name: string; quantity: string | null; unit: string }[]
  spec: { spec_code: string; height: string; width: string; thickness: string; unit_weight_kg_per_m: string | null } | null
  is_punched: boolean | null
  materials: FieldMaterial[]
  needs_material: boolean
  checks: FieldCheck[]
  remaining_start: Remaining[]
  remaining_close: Remaining[]
  remaining_ship: Remaining[]
  people: FieldPerson[]
  my_state: PersonState | 'none'
  total_net_seconds: number
  standard_hours: string | null
  product_family: string | null
  size_value: string | null
  size_unit: string | null
  work_type: string | null
  completed_scope: string | null
  total_qty: string | null
  good_qty: string | null
  defect_qty: string | null
  pending_qty: string | null
  quantity_source: string | null
  issue_note: string | null
  first_article: FieldMeasurement[]
  inspections: FieldInspection[]
  lot: { shipment_no: string; product_lot_no: string; quantity: string | null; location_name: string | null; shipped_at: string | null } | null
  process_done: boolean
}
