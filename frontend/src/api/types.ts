// 백엔드 응답 타입(backend/app/auth.py, admin_users.py, admin_audit.py, mst_codes.py, hub_orders.py, agt_agent.py와 같게 유지)

export type PermissionLevel = 'read' | 'write'
export type DataKind = 'synthetic' | 'real'

export interface Me {
  id: number
  login_id: string
  display_name: string
  role: string
  role_name: string
  must_change_password: boolean
  permissions: Partial<Record<string, PermissionLevel>>
  // 메뉴 권한보다 좁은 동작 권한(예: 'inspection.write', 'shipment.write'). 버튼 숨김용
  actions: string[]
  // 데이터 종류(가상 / 실제)와 이 실행 환경의 회사 표시 이름(서버의 회사 프로필 값)
  data_kind: DataKind
  company_name: string
  // 이 회사만 쓰는 화면이 들어 있는 폴더 이름(src/companies/<값>). 화면 문구로 쓰지 않는다
  company_code: string
  // 회사별 말(서버의 회사 프로필), 마지막 공정 이름, 값이 없을 때의 문구, 이 회사가 쓰는 양식 가져오기
  terms: Partial<Record<string, string>>
  final_process_name: string
  final_stage_label: string
  undecided_label: string
  import_forms: string[]
  // 수주 엑셀 자리에서 함께 받는 납기·출하일 양식의 머리글. 없으면 빈 목록
  delivery_form_headers: string[]
  // 납기 비율을 숨긴 환경이면 false(건마다의 납기와 늦은 날수도 숨긴다), 건의 이름 칸의 머리글
  due_dates_visible: boolean
  product_label: string
  // 추적 구조(회사 프로필): 수주 1건에 만드는 일이 여러 건인가, 한 건에 제품 LOT이 여러 개인가
  many_work_orders: boolean
  many_lots: boolean
  // 현장 단위 견적 구조(현장·현장 도면·부재 목록·중량 단가 견적)를 쓰는 회사인가
  site_quotes: boolean
  // 견적 작성 화면(값의 상태: 확실·추정·없음)이 있는 회사인가, 이 사용자가 금액을 볼 수 있는가
  estimates: boolean
  can_view_prices: boolean
  // 바깥 상태 서버에서 라인 상태를 읽는 회사인가(DSH-03 화면 위쪽의 "라인 상태" 묶음)
  ext_status: boolean
  // 이 회사에서 닫아 둔 기능(요구사항 ID → 안내). 메뉴에서 숨기고 직접 열면 안내만 보인다
  closed_features: Partial<Record<string, string>>
  // 출하 화면의 칸 순서와 머리글([칸, 머리글]). 비어 있으면 공통 기본 순서 / 출하 줄을 보이지 않음
  shipment_columns: [string, string][]
  shipment_line_columns: [string, string][]
  // 왼쪽 메뉴에서 기능을 부르는 이 회사의 말(요구사항 ID → 이름). 없으면 기능 목록의 이름
  feature_labels: Partial<Record<string, string>>
  // 한 메뉴 줄로 합친 기능(합쳐진 요구사항 ID → 남는 요구사항 ID). 합쳐진 쪽은 메뉴에 없고 주소는 남는 쪽으로 간다
  merged_features: Partial<Record<string, string>>
  // 맨 위에 요약을 보여 주는 목록 화면의 이름(회사 프로필). 없으면 요약이 없다
  list_summaries: string[]
  // 현장 화면(/pop)을 쓰는 회사인가(회사 프로필)
  field_screens: boolean
}

// ---- 현장 단위 견적 구조 (QTE-01~03, /qte/sites …)
export interface Site {
  id: number
  site_no: string
  customer_code: string
  customer_name: string
  name: string
  first_seen_on: string
  data_source: DataKind
}

export interface SiteDrawing {
  id: number
  cad_file_id: number
  file_name: string
  file_size: number
  kind: 'original' | 'work_copy'
  file_date: string | null
  job_status: CadJobStatus
  error_message: string | null
  member_line_count: number | null
  rule_version: string | null
  created_at: string
}

export type MemberOrigin = 'table' | 'text' | 'dimension' | 'manual' | 'paste'

export interface MemberLine {
  line_no: number
  zone: string | null
  name: string
  spec_code: string
  length_mm: string
  quantity: string
  is_punched: boolean | null
  basis: string | null
  origin: MemberOrigin
  is_edited: boolean
  cad_file_id: number | null
  quote_spec_code: string
  // 기본값이 거래처 대응표에서 왔는가, 기본값, 줄에 저장돼 있는가(사람이 골랐거나 확정할 때 채움)
  mapping_applied: boolean
  quote_spec_default: string
  quote_spec_saved: boolean
}

export interface MemberList {
  id: number
  site_id: number
  source: 'manual' | 'rule' | 'ai'
  rule_version: string | null
  status: 'draft' | 'confirmed'
  confirmed_at: string | null
  created_at: string
  line_count: number
  edited_count: number
  // 자동으로 나온 줄 수와 그 가운데 사람이 고치지 않은 줄 수
  auto_count: number
  auto_kept_count: number
  notes: string[]
  edited_at: string | null
  data_source: DataKind
  lines: MemberLine[] | null
}

export interface MemberSpec {
  id: number
  spec_code: string
  shape: 'square_tube' | 'c_channel'
  height: string
  width: string
  thickness: string
  unit_weight_kg_per_m: string | null
  is_active: boolean
}

// 현장의 작업지시 건(구역 × 규격)과 줄 — GET /prc/sites/{id}/work-orders
export interface SiteWorkOrder {
  id: number
  order_no: string
  work_order_seq: number
  zone: string | null
  spec_code: string | null
  product_name: string
  planned_quantity: string | null
  due_date: string | null
  planned_ship_date: string | null
  work_order_no: string | null
  // 작업지시서의 판과, 따르고 있는 견적("번호-n판")
  revision: number
  quote_no: string | null
  lines: {
    id: number
    line_no: number
    name: string
    length_mm: string
    quantity: string
    bundle_no: string | null
    is_produced: boolean
  }[]
}

export interface SiteWorkOrders {
  items: SiteWorkOrder[]
  // 작업지시를 만든 견적의 판과 지금 최종인 판. 다르면 견적이 개정된 것이다(자동으로 다시 만들지 않는다)
  made_from_revision: number | null
  final_revision: number | null
  quote_revised: boolean
}

// 작업지시서 새 판 — GET /prc/sites/{id}/work-orders/revision
export interface RevisionStep {
  kind: 'changed' | 'new' | 'extra' | 'dropped' | 'same' | 'started' | 'short'
  zone: string | null
  spec_code: string | null
  work_order_no: string | null
  revision: number | null
  before_quantity: string | null
  after_quantity: string | null
}

export interface RevisionPlan {
  needed: boolean
  made_from: string | null
  final: string | null
  steps: RevisionStep[]
  warnings: string[]
  // 지금 바꿀 수 없으면 그 까닭
  blocked: string | null
}

export interface WorkOrderHistory {
  work_order_no: string | null
  revision: number
  status: 'changed' | 'dropped'
  quote_no: string | null
  product_name: string
  planned_quantity: string | null
  line_count: number
  replaced_at: string
}

export interface SpecMapping {
  id: number
  customer_code: string | null
  drawing_spec_code: string
  quote_spec_code: string
  is_assumed: boolean
  note: string | null
}

export interface WeightRate {
  id: number
  spec_code: string
  customer_code: string | null
  valid_from: string
  valid_to: string | null
  material_cost_per_kg: string
  processing_cost_per_kg: string
  adjustment_per_kg: string
}

export interface UnitPrice {
  id: number
  item_code: string
  item_name: string
  valid_from: string
  material_cost_each: string
  processing_cost_each: string
  adjustment_each: string
}

// POST /qte/weight-rates/import (미리보기·확정)
export interface RateImportResult {
  mode: 'preview' | 'confirm'
  row_count: number
  error_row_count: number
  saved_count: number
  rows: { row_no: number; values: Record<string, string>; errors: string[] }[]
}

export interface SiteQuoteLine {
  line_no: number
  kind: 'member' | 'unit' | 'transport' | 'deduction'
  name: string
  drawing_spec_code: string | null
  quote_spec_code: string | null
  rate_source: 'customer' | 'grade' | 'general' | 'direct' | null
  length_mm: string | null
  quantity: string | null
  weight_kg: string | null
  unit_price: string | null
  amount: string | null
}

export interface SiteQuote {
  id: number
  site_id: number
  site_no: string
  revision: number
  quote_date: string
  member_list_id: number
  is_complete: boolean
  is_final: boolean
  prices_hidden: boolean
  total_weight_kg: string | null
  total: string | null
  missing_inputs: string[]
  notes: string[]
  created_at: string
  data_source: DataKind
  lines: SiteQuoteLine[] | null
}

// GET /auth/environment (로그인 전에도 받는다)
export interface Environment {
  company_name: string
  data_kind: DataKind
}

export interface Role {
  code: string
  name: string
}

export interface UserRow {
  id: number
  login_id: string
  display_name: string
  role: string
  is_active: boolean
  must_change_password: boolean
  password_changed_at: string
  created_at: string
  updated_at: string
  login_locked: boolean
}

export interface AuditLog {
  id: number
  occurred_at: string
  actor_user_id: number | null
  actor_login_id: string | null
  action: string
  target_type: string
  target_id: string | null
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  client_ip: string | null
  request_id: string
}

export interface AuditLogPage {
  items: AuditLog[]
  total: number
  page: number
  page_size: number
}

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

// MST-03
export interface ItemRow {
  id: number
  item_code: string
  item_name: string
  default_unit: string
  is_active: boolean
  data_source: DataKind
  created_at: string
  updated_at: string
}

export interface CustomerRow {
  id: number
  customer_code: string
  customer_name: string
  is_active: boolean
  data_source: DataKind
  created_at: string
  updated_at: string
}

// HUB-01
export type ImportStatus = 'validating' | 'preview' | 'confirmed' | 'cancelled'

export interface ImportBatch {
  id: number
  file_name: string
  file_size: number
  file_sha256: string
  sheet_name: string
  data_source: DataKind
  status: ImportStatus
  total_rows: number
  valid_rows: number
  error_rows: number
  uploaded_by_login_id: string | null
  uploaded_at: string
  confirmed_by_login_id: string | null
  confirmed_at: string | null
  cancelled_by_login_id: string | null
  cancelled_at: string | null
}

export interface ImportRow {
  row_number: number
  raw_values: Record<string, string>
  errors: { field: string | null; message: string }[]
  // 오류는 아니지만 사람이 볼 것(날짜 확인 필요 등)
  notices: string[]
  is_valid: boolean
}

export interface ImportRowPage extends Page<ImportRow> {
  // 이 파일의 양식에 있는 열(보이는 순서)
  columns: string[]
  date_check_count: number
  total_weight_kg: string | null
}

// HUB-02. 수량·단가는 Decimal 문자열(부동소수점으로 바꾸지 않고 그대로 표시)
export interface SalesOrderRow {
  id: number
  order_no: string
  line_no: number
  order_date: string
  customer_code: string
  customer_name: string
  item_code: string
  item_name: string
  quantity: string
  unit: string
  unit_price: string | null
  due_date: string | null
  drawing_no: string | null
  quote_no: string | null
  remarks: string | null
  batch_id: number
  data_source: DataKind
  shipped_on: string | null
  date_check_needed: boolean
}

export interface SalesOrderPage extends Page<SalesOrderRow> {
  prices_visible: boolean
}

// AGT-01, AGT-05
export type AgentDisabledReason = 'disabled' | 'no_key' | 'no_model' | 'environment'

export interface AgentStatus {
  enabled: boolean
  reason: AgentDisabledReason | null
  model: string | null
  data_kind: DataKind
  // 답을 기다리는 최대 시간(초)
  timeout_seconds: number
  // 통합 AI질의의 추천 질문(회사 설정, 이 사용자가 볼 수 있는 것만)
  examples: string[]
}

export type AgentQuestionStatus = 'running' | 'completed' | 'failed' | 'aborted'

export interface AgentToolCall {
  seq: number
  tool_name: string
  status: string
  arguments: Record<string, unknown> | null
  error_fields: string[]
  result_count: number | null
  total_count: number | null
  truncated: boolean
  evidence: { kind: string; ids?: (number | string)[]; [key: string]: unknown } | null
}

export interface AgentQuestionSummary {
  id: number
  user_id: number
  user_login_id: string
  user_display_name: string
  asked_at: string
  finished_at: string | null
  question: string
  answer: string | null
  status: AgentQuestionStatus
  abort_reason: string | null
  message: string | null
  needs_evidence_check: boolean
  unverified_numbers: string[]
  model: string
  data_source: DataKind
  duration_ms: number | null
}

export interface AgentQuestion extends AgentQuestionSummary {
  tool_calls: AgentToolCall[]
  usage: {
    model_requests: number
    input_tokens: number
    cached_input_tokens: number
    output_tokens: number
    reasoning_tokens: number
    // 서버 계산 비용(USD, Decimal 문자열). 단가 설정이 없으면 null
    cost_usd: string | null
  }
  // 문서 검색으로 찾은 부분(문서번호·개정·절). 문서를 찾지 않았으면 빈 목록
  document_sources: AgentDocumentSource[]
}

// HUB-01 기초데이터 양식 업로드(KD-1, backend/app/hub_baseline.py)
export type BaselineBatchStatus = 'preview' | 'completed' | 'cancelled'
export type BaselineSheetStatus = 'preview' | 'confirmed' | 'cancelled'
export type BaselineRowFilter = 'all' | 'errors' | 'warnings' | 'changed' | 'excluded'

export interface BaselineSheet {
  sheet_name: string
  status: BaselineSheetStatus
  total_rows: number
  error_rows: number
  warning_rows: number
  insert_rows: number
  update_rows: number
  unchanged_rows: number
  excluded_rows: number
  confirmed_by_login_id: string | null
  confirmed_at: string | null
  headers: string[]
  price_headers: string[]
}

export interface BaselineBatch {
  id: number
  file_name: string
  file_size: number
  file_sha256: string
  data_source: DataKind
  status: BaselineBatchStatus
  uploaded_by_login_id: string | null
  uploaded_at: string
  cancelled_by_login_id: string | null
  cancelled_at: string | null
  can_exclude_error_rows: boolean
  prices_visible: boolean
  // 자료 요청 표: 보낸 표를 함께 올려 미리 채운 칸을 대조했는가
  sent_file_compared: boolean
  sheets: BaselineSheet[]
  skipped_sheets: { sheet: string; reason: string }[]
}

export interface BaselineBatchSummary {
  id: number
  file_name: string
  data_source: DataKind
  status: BaselineBatchStatus
  sheet_count: number
  total_rows: number
  error_rows: number
  uploaded_by_login_id: string | null
  uploaded_at: string
}

export interface BaselineIssue {
  field: string | null
  message: string
}

export interface BaselineRow {
  row_number: number
  raw_values: Record<string, string>
  errors: BaselineIssue[]
  warnings: BaselineIssue[]
  is_valid: boolean
  action: 'insert' | 'update' | 'unchanged' | null
  changes: Record<string, { before: string | null; after: string | null }> | null
  excluded: boolean
}

// QTE-01·QTE-02 도면 분석(backend/app/qte_cad.py)
export type CadJobStatus = 'queued' | 'running' | 'succeeded' | 'failed'
export type CadFeatureStatus = 'suggested' | 'missing' | 'edited' | 'confirmed' | 'not_applicable'
// 규칙 값과 Vision 값의 대조. Vision 결과가 없으면 null
export type CadAgreement = 'agree' | 'differ' | 'rule_only' | 'vision_only' | 'none'
export type CadMethodChoice = 'rule' | 'vision' | 'both' | 'neither'

export interface CadFileSummary {
  id: number
  file_name: string
  file_size: number
  file_format: 'dwg' | 'dxf' | 'pdf'
  dwg_version: string | null
  data_source: DataKind
  uploaded_by_login_id: string | null
  uploaded_at: string
  job_status: CadJobStatus
  error_message: string | null
  drawing_no: string | null
  model_code: string | null
  confirmed_features: number
}

export interface CadEvidence {
  text?: string
  handle?: string
  x?: number
  y?: number
  layer?: string
}

export interface CadFeature {
  name: string
  label: string
  kind: 'number' | 'text' | 'yn'
  unit: string | null
  required_for_bom: boolean
  value: string | null
  source: string | null
  confidence: 'high' | 'medium' | 'low' | 'none' | null
  status: CadFeatureStatus
  evidence: CadEvidence[]
  candidates: { value: string; count: number }[]
  // 두 방법이 읽은 값: 규칙(도면 파일 속 글자·표) / Vision(도면을 그림으로 바꿔 모델이 읽음)
  rule_value: string | null
  vision_value: string | null
  vision_where: string | null
  agreement: CadAgreement | null
  // 두 값이 달라 사람이 봐야 하는 칸
  needs_review: boolean
  // 검토자가 고른 "맞은 방법"(학습 데이터로 쌓인다)
  method_choice: CadMethodChoice | null
  updated_by_login_id: string | null
  updated_at: string | null
  edit_count: number
}

// Autodesk 비교(QTE-02). 처리 시간은 초(글자로 온 Decimal)
export interface AutodeskStatus {
  connected: boolean
  reason: string | null
  used_seconds: string
  stop_seconds: string
  free_seconds: string
}

export interface AutodeskRow {
  name: string
  label: string
  unit: string | null
  current_value: string | null
  autodesk_value: string | null
  match: 'agree' | 'differ' | 'current_only' | 'autodesk_only' | 'none' | null
}

export interface AutodeskCompare {
  file_id: number
  readable: boolean
  run: {
    id: number
    status: 'queued' | 'running' | 'ok' | 'error' | 'skipped'
    reason: string | null
    processing_seconds: string | null
    uploads_deleted: boolean
    created_at: string
    finished_at: string | null
  } | null
  rows: AutodeskRow[]
}

export interface AutodeskSummaryRow {
  name: string
  label: string
  current_found: number
  autodesk_found: number
  both_found: number
  agree: number
}

export interface AutodeskSummary {
  files: number
  succeeded: number
  rows: AutodeskSummaryRow[]
}

// 현장의 부재 목록을 두 방식으로 읽어 견주기(QTE-02). 수량·길이는 글자로 온 Decimal
export type SiteCompareState = 'ready' | 'no_quote' | 'no_drawing' | 'not_dwg' | 'processing' | 'not_read' | 'rule_version'

export interface MethodScore {
  matched: number
  matched_any_thickness: number
  found_groups: number
  extra_groups: number
  unknown_lines: number
  failed_drawings: number
}

export interface MemberCompareSide {
  name: string
  quantity: string
  matches?: boolean | null
}

export interface MemberCompareRow {
  spec: string
  length_mm: string
  quote: MemberCompareSide | null
  current: MemberCompareSide | null
  autodesk: MemberCompareSide | null
}

export interface SiteAutodeskCompare {
  site_id: number
  lacks_values: boolean
  state: SiteCompareState
  quote_lines: number
  drawings: { cad_file_id: number; file_name: string; readable: boolean; job_status: CadJobStatus; run: AutodeskCompare['run'] }[]
  current: MethodScore | null
  autodesk: MethodScore | null
  rows: MemberCompareRow[]
}

export interface SiteAutodeskGroup {
  sites: number
  quote_lines: number
  current: MethodScore
  autodesk: MethodScore
}

export interface SiteAutodeskSummary {
  all: SiteAutodeskGroup
  without_lacking: SiteAutodeskGroup
  sites: {
    site_id: number
    site_no: string
    name: string
    lacks_values: boolean
    state: SiteCompareState
    quote_lines: number
    current_matched: number | null
    autodesk_matched: number | null
  }[]
}

export interface CadFileDetail extends CadFileSummary {
  file_sha256: string
  job: {
    status: CadJobStatus
    attempts: number
    error_code: string | null
    error_message: string | null
    created_at: string
    started_at: string | null
    finished_at: string | null
    convert_ms: number | null
    convert_peak_rss_kb: number | null
    extract_ms: number | null
    extract_peak_rss_kb: number | null
  }
  extraction: {
    dxf_version: string | null
    insunits: number | null
    entity_counts: Record<string, number>
    text_count: number
    dimension_count: number
    layer_count: number
    extents: { min: number[]; max: number[] } | null
    warnings: string[]
    has_preview: boolean
    preview_bytes: number | null
    preview_note: string | null
    // Vision이 고른 도면 종류. 종류에서 읽지 않는 항목은 "해당 없음"
    drawing_kind: string | null
    drawing_kind_name: string | null
  } | null
  // 가장 최근 Vision 호출(도면당 1회, "다시 처리"할 때만 다시 부른다). 없으면 null
  vision: {
    status: 'ok' | 'error' | 'skipped'
    reason: string | null
    model: string | null
    image_count: number
    input_tokens: number | null
    output_tokens: number | null
    cost_usd: string | null
    created_at: string
  } | null
  features: CadFeature[]
  bom_ready: boolean
  missing_for_bom: string[]
}

export interface CadFeatureEdit {
  edited_by_login_id: string | null
  edited_at: string
  before: { value: string | null; status: string; source: string }
  after: { value: string | null; status: string; source: string }
  comment: string | null
}

// QTE-04 BOM 생성·QTE-03 규칙 원가(backend/app/qte_bom_api.py)
export type BomStatus = 'complete' | 'incomplete' | 'no_template'

export interface BomLine {
  line_no: number
  part: string
  item_code: string
  item_name: string
  material_grade: string | null
  unit: string
  quantity: string | null
  quantity_source: 'formula' | 'base' | 'missing'
  system_quantity_formula: string | null
  system_volume_formula: string | null
  reference_formula: string | null
  volume_mm3: string | null
  density_g_cm3: string | null
  weight_kg: string | null
  process_code: string
  process_name: string
  missing: string[]
  note: string | null
  template_line_id: number
}

export interface GeneratedBom {
  id: number
  file_id: number
  file_name: string
  data_source: DataKind
  status: BomStatus
  template_code: string | null
  template_version: number | null
  variables: Record<string, string | null>
  notes: string[]
  created_at: string
  created_by: string
  lines: BomLine[]
  prices_visible: boolean
  quote_status: 'complete' | 'incomplete' | null
}

export interface RuleQuoteLine {
  line_no: number
  kind: 'material' | 'labor' | 'outsource' | 'indirect' | 'purchase' | 'fabrication' | 'control_panel' | 'transport' | 'admin' | 'profit' | 'option'
  target_code: string
  description: string
  basis_quantity: string | null
  basis_unit: string | null
  unit_price: string | null
  price_unit: string | null
  amount: string | null
  // false = 합계에 넣지 않는 줄(추가 옵션)
  in_total: boolean
  missing: string[]
  notes: string[]
}

// 견적 구조의 견적별 입력(backend/app/qte_cost.py QuoteInputs). 금액·비율은 Decimal 문자열
export interface QuoteInputs {
  transport_amount: string | null
  admin_percent: string
  profit_percent: string
  overhead_base: string
  overhead_rounding: string
  // 고른 가격 기준(옵션 등: 가격 기준 id, 수량)
  selections?: { option_id: number; quantity: string }[]
  // 제작 작업량(작업 종류, 인원, 일수). null로 보내면 작업량 기준의 제안값으로 계산한다
  work?: { work_type_code: string; persons: string; days: string }[] | null
  // 서버가 알려 주는 값: 이 계산의 작업량이 기준 제안값인가, 넣은 값인가
  work_source?: 'suggested' | 'entered'
}

// QTE-03 제작 작업량 기준(견적 구조를 쓰는 회사의 API)
export interface QuoteWorkStandard {
  id: number
  work_type_code: string
  work_type_name: string
  product_family: string | null
  size_min: string | null
  size_max: string | null
  persons: string
  days: string
  rate_code: string
  sort_order: number
  is_active: boolean
  data_source: DataKind
  updated_at: string
}

export interface QuoteWorkStandardList {
  enabled: boolean
  items: QuoteWorkStandard[]
}

// QTE-05 견적 이력과 "시스템 계산 vs 최종 견적"(backend/app/qte_history_api.py). 금액은 권한이 없으면 null
export interface QuoteHistoryItem {
  id: number
  quote_no: string
  quote_date: string
  customer_name: string | null
  model_name: string | null
  drawing_no: string | null
  source_file_name: string | null
  is_final: boolean | null
  is_ordered: boolean | null
  drawings: { file_name: string; cad_file_id: number | null }[]
  quote_amount: string | null
  actual_cost: string | null
  actual_material_cost: string | null
  actual_outsourcing_cost: string | null
  actual_labor_cost: string | null
  has_actual_cost: boolean
  data_source: DataKind
  updated_at: string
}

export interface QuoteHistoryPage {
  items: QuoteHistoryItem[]
  total: number
  page: number
  page_size: number
  prices_visible: boolean
  can_edit: boolean
}

export interface QuoteAccuracyRow {
  id: number
  quote_no: string
  quote_date: string
  is_final: boolean | null
  is_ordered: boolean | null
  status: 'compared' | 'no_drawing' | 'no_calculation' | 'multiple' | 'zero_amount'
  status_label: string
  drawing_file_name: string | null
  quote_amount: string | null
  system_amount: string | null
  error_percent: string | null
}

export interface QuoteAccuracy {
  summary: {
    answer_count: number
    compared_count: number
    mean_abs_error_percent: string | null
    within_5_percent: string | null
    within_10_percent: string | null
    excluded: Record<string, number>
    unmarked_count: number
  }
  items: QuoteAccuracyRow[]
  prices_visible: boolean
  data_kind: DataKind
}

// QTE-03 옵션 가격 기준(견적 구조를 쓰는 회사의 API)
export interface QuoteOptionPrice {
  id: number
  code: string
  name: string
  category: 'control_panel' | 'body_part' | 'option'
  pricing: 'fixed' | 'per_unit' | 'percent_of_body'
  amount: string
  unit: string | null
  condition: string | null
  is_active: boolean
  data_source: DataKind
  updated_at: string
}

export interface QuoteOptionPriceList {
  enabled: boolean
  items: QuoteOptionPrice[]
  categories: { code: string; label: string }[]
  pricings: { code: string; label: string }[]
}

export interface RuleQuote {
  bom_id: number
  quote_id: number
  // process_hours = 자재 + 공정 공수 임률 + 외주 + 간접비, quote_structure = 견적서 구조
  structure: 'process_hours' | 'quote_structure'
  // 견적 구조에서만 값이 있다
  inputs: Partial<QuoteInputs>
  overhead_bases: { code: string; label: string }[]
  overhead_roundings: { code: string; label: string }[]
  data_source: DataKind
  status: 'complete' | 'incomplete'
  price_date: string
  subtotal_amount: string | null
  total_amount: string | null
  settings_snapshot: Record<string, string>
  needs_review: boolean
  review_notes: string[]
  lines: RuleQuoteLine[]
}

// QTE-03 견적서(backend/app/qte_quote_doc_api.py)
// 견적 구조 견적서의 금액 구성(1대 기준). 금액을 못 구한 항목은 null
export interface QuoteBreakdown {
  body_amount?: string | null
  items?: { code: string; label: string; amount: string | null; in_body: boolean }[]
  options?: { label: string; amount: string | null }[]
  total_amount?: string | null
}

export interface QuoteDocument {
  id: number
  breakdown: QuoteBreakdown
  quote_no: string
  bom_id: number
  file_id: number
  file_name: string
  customer_name: string | null
  quantity: number
  unit_price: string | null
  total_amount: string | null
  cost_status: 'complete' | 'incomplete'
  needs_review: boolean
  notes: string[]
  valid_until: string
  remarks: string | null
  data_source: DataKind
  created_by: string
  created_at: string
}

// HUB-03 데이터시각화(backend/app/hub_dashboard.py). 금액은 Decimal 문자열, 권한 없으면 null
export interface DashboardTopEntry {
  code: string
  name: string
  line_count: number
  amount: string | null
}

export interface DashboardData {
  data_kind: DataKind
  prices_visible: boolean
  orders: {
    line_count: number
    unpriced_line_count: number
    amount: string | null
    monthly: { month: string; line_count: number; unpriced_line_count: number; amount: string | null }[]
    top_customers: DashboardTopEntry[]
    top_items: DashboardTopEntry[]
  }
  cad: {
    file_count: number
    status_counts: Record<string, number>
    feature_confidence: { name: string; label: string; high: number; medium: number; low: number; none: number }[]
  }
  quotes: {
    document_count: number
    complete: number
    incomplete: number
    needs_review: number
    // 합계에 넣은 견적서 수(원가 완료 + 금액 있음). total_amount는 권한 없거나 이 값이 0이면 null
    amount_count: number
    total_amount: string | null
    amount_missing_count: number
  }
  agent: {
    question_count: number
    status_counts: Record<string, number>
    needs_evidence_check_count: number
    model_request_count: number
    input_tokens: number | null
    cached_input_tokens: number | null
    output_tokens: number | null
    reasoning_tokens: number | null
  }
  // 리드타임 KPI 요약(KPI-01과 같은 계산)
  lead_times: LeadTimeBrief[]
  delivery_rate_visible: boolean
  on_time_rate: string | null
  on_time_judged_count: number
  // 데이터 유효성 지표(회사 프로필에 목표가 있는 회사만. 없으면 빈 목록)
  data_quality: DataQualityMetric[]
}

// 데이터 유효성 지표 하나(backend/app/hub_data_quality.py). 계산식은 [가정]
export interface DataQualityMetric {
  code: string
  name: string
  target_percent: string | null
  // 계산할 자료가 없으면 null이고 note에 이유가 있다
  value_percent: string | null
  numerator: number | null
  denominator: number | null
  met: boolean | null
  basis: string
  note: string | null
  reference: string
}

export interface LeadTimeBrief {
  code: string
  name: string
  baseline_hours: string | null
  target_hours: string | null
  // 대상 건수. 0이면 average_hours는 null
  count: number
  average_hours: string | null
  excluded_count: number
}

// KPI-01 생산성 KPI 조회 (backend/app/kpi_productivity.py)
export interface LeadTimeKpi {
  code: string
  name: string
  definition: string
  baseline_hours: string | null
  target_hours: string | null
  count: number
  average_hours: string | null
  excluded_missing: number
  excluded_invalid: number
  monthly: { month: string; count: number; average_hours: string }[]
}

export interface LeadTimesData {
  data_kind: DataKind
  date_from: string | null
  date_to: string | null
  lead_times: LeadTimeKpi[]
  delivery: {
    // 거짓이면 납기를 지킨 비율을 숨기는 환경이다(건수·비율이 null)
    visible: boolean
    shipped_count: number
    on_time_count: number | null
    late_count: number | null
    no_due_date_count: number
    on_time_rate: string | null
    baseline: string | null
    target: string | null
    monthly: { month: string; judged_count: number; on_time_rate: string }[]
  }
}

// ---- 설비 수집(KD-IOT-01): DSH-03 설비상태 모니터링, PRC-02 공정 데이터 모니터링
export type EquipmentState = 'RUN' | 'IDLE' | 'STOP' | 'ALARM'

export interface EquipmentStatus {
  equipment_code: string
  // 회사 프로필의 설비 이름(없으면 null)과 가장 최근 측정값(측정값을 읽지 않는 설비는 빈 목록)
  equipment_name: string | null
  signals: { key: string; label: string; value: number }[]
  state: EquipmentState
  state_label: string
  equipment_time: string
  last_received_at: string
  seconds_since_received: number
  stale: boolean
  job_no: string | null
  produced_count: number
  state_seconds: Record<EquipmentState, number>
  observed_seconds: number
  no_data_seconds: number
  // Decimal 문자열(소수 첫째 자리). 관측 시간이 0이면 null
  availability_percent: string | null
  alarm_count: number
  sample_count: number
}

export interface EquipmentStatusPage {
  data_kind: DataKind
  window_minutes: number
  stale_after_seconds: number
  gap_seconds: number
  equipment: EquipmentStatus[]
}

// ---- 바깥 상태 서버에서 읽은 라인 상태(DSH-03, REQ-IOT) — GET /dsh/ext-status/lines, /alarms
export type ExtLineState = 'running' | 'idle' | 'alarm' | 'disconnected' | 'unknown'

export interface ExtStatusLine {
  line_code: string
  line_name: string | null
  equipment_code: string
  status: ExtLineState
  // 받은 상태 원문(한 번도 확인하지 못했으면 null)
  raw_state: string | null
  // 지금 가동 중이고 가공하는 파일이 있는가(파일 이름은 응답에 없다)
  processing: boolean
  // 가장 최근 스냅샷의 값(원본 값을 글자로). 없으면 null
  length_mm: string | null
  quantity: string | null
  speed: string | null
  job_no: string | null
  // 작업지시 번호가 우리 작업지시와 이어지면 그 수주번호·제품명
  order_no: string | null
  product_name: string | null
  coil_code: string | null
  // 코일 코드가 원자재 LOT과 이어지면 그 LOT 번호
  material_lot_no: string | null
  collected_at: string | null
  halted: boolean
  halt_reason: string | null
  last_success_at: string | null
}

export interface ExtStatusLinesPage {
  // 거짓이면 "아직 연결되지 않음"만 보여 준다(수집기가 돈 적이 없거나 꺼져 있다)
  connected: boolean
  stale_after_seconds: number
  // 수집기가 멈춘 상태인가와 그 이유(서버의 고정 문구)
  halted: boolean
  halt_reason: string | null
  lines: ExtStatusLine[]
}

export interface ExtStatusAlarm {
  id: number
  line_code: string
  word: string
  bit: number
  // 비트표의 이름·설명(비트표에 없으면 null)
  code_name: string | null
  description: string | null
  started_at: string
  ended_at: string | null
  duration_seconds: number
  active: boolean
}

export interface ExtStatusAlarmsPage {
  alarms: ExtStatusAlarm[]
}

export interface ProcessJob {
  equipment_code: string
  job_no: string
  started_at: string | null
  ended_at: string | null
  duration_seconds: number | null
  produced_count: number
  alarm_samples: number
}

export interface ProcessSample {
  equipment_code: string
  seq: number
  equipment_time: string
  received_at: string
  state: EquipmentState
  state_label: string
  job_no: string | null
  produced_count: number
  // 측정값 묶음(신호 이름 → 값). 측정값을 읽지 않는 설비는 null
  signals: Record<string, number> | null
  data_source: DataKind
}

export interface RejectedMessage {
  id: number
  received_at: string
  topic: string
  reason: string
  reason_label: string
  payload_bytes: number
}

// INB-01 입고관리 (backend/app/inb_receipts.py)
export interface MaterialLot {
  id: number
  lot_no: string
  received_on: string
  supplier_id: number
  supplier_name: string
  material_grade: string
  spec: string
  weight_kg: string
  // 단가 열람 권한이 없으면 항상 null
  unit_price: string | null
  mill_cert_no: string | null
  heat_no: string | null
  remarks: string | null
  latest_inspection: 'pass' | 'fail' | null
  used_order_count: number
  data_source: DataKind
  created_at: string
  updated_at: string
}

export interface MaterialLotPage extends Page<MaterialLot> {
  data_kind: DataKind
  price_visible: boolean
}

// 입고 예정(아직 들어오지 않은 것). 단가는 없다
export interface InboundPlan {
  id: number
  plan_no: string
  expected_on: string
  supplier_id: number
  supplier_name: string
  material_grade: string
  spec: string
  weight_kg: string
  remarks: string | null
  data_source: DataKind
}

export interface InboundPlanList {
  data_kind: DataKind
  today: string
  items: InboundPlan[]
}

// INB-02 원자재 이력조회 (backend/app/inb_lot_history.py)
export interface LotHistory {
  data_kind: DataKind
  lot: {
    lot_no: string
    received_on: string
    supplier_name: string
    material_grade: string
    spec: string
    weight_kg: string
    mill_cert_no: string | null
    data_source: DataKind
  }
  latest_inspection: 'pass' | 'fail' | null
  inspections: {
    inspection_type: string
    inspection_name: string
    result: 'pass' | 'fail'
    inspected_at: string
    inspector: string | null
    details: string | null
  }[]
  orders: LotUsedOrder[]
  impact: {
    order_count: number
    shipped_count: number
    not_shipped_count: number
    customer_count: number
    claim_count: number
  }
}

export interface LotUsedOrder {
  order_no: string
  work_order_no: string | null
  product_name: string
  customer_name: string
  due_date: string | null
  used_on: string | null
  shipment_no: string | null
  product_lot_no: string | null
  shipped_at: string | null
  claim_count: number
}

export interface SupplierOption {
  id: number
  code: string
  name: string
}

// SHP-01 출하관리 (backend/app/shp_shipments.py)
export interface Shipment {
  id: number
  shipment_no: string
  product_lot_no: string
  production_order_id: number
  order_no: string
  work_order_no: string | null
  product_name: string
  customer_name: string
  due_date: string | null
  // 이 제품 LOT의 수량(없으면 null). 수량 값은 글자(소수 정밀도 유지)
  quantity: string | null
  planned_ship_date: string | null
  shipped_at: string | null
  // 납기 준수. 출하 전이거나 납기일이 없으면 null
  on_time: boolean | null
  claim_count: number
  // 이 출하에 든 출하 줄(출하 서류의 줄) 수
  line_count: number
  // 다발번호의 수와, 실을 때 확인한 수
  bundle_count: number
  checked_bundle_count: number
  remarks: string | null
  data_source: DataKind
  created_at: string
}

// 출하 줄(출하 서류의 줄). GET /shp/shipments/{id}/lines
export interface ShipmentLine {
  line_no: number
  name: string
  spec_code: string | null
  length_mm: string
  quantity: string
  bundle_no: string | null
  checked_at: string | null
}

// 다발 라벨 자료 — GET /shp/shipments/{id}/labels
export interface BundleLabels {
  shipment_no: string
  customer_name: string
  site_name: string
  order_no: string
  work_order_no: string | null
  zone: string | null
  lines: ShipmentLine[]
}

export interface BundleCheck {
  result: 'ok' | 'again' | 'other' | 'unknown'
  message: string
  items: ShipmentLine[]
}

export interface ShipmentPage extends Page<Shipment> {
  data_kind: DataKind
  required_inspections: { code: string; name: string }[]
}

// HUB-04 데이터 다운로드 (backend/app/hub_exports.py)
export interface ExportInfo {
  key: string
  name: string
  menu_name: string
  row_count: number
  has_price_columns: boolean
  price_included: boolean
  allowed: boolean
}

export interface ExportList {
  data_kind: DataKind
  max_rows: number
  items: ExportInfo[]
}

// PRC-04 공정이력조회 (backend/app/prc_history.py)
export interface ProcessHistory {
  data_kind: DataKind
  matched_by: 'order' | 'work_order' | 'product_lot' | 'shipment' | 'material_lot'
  truncated: boolean
  orders: {
    order: OrderProgress
    product_lot_no: string | null
    shipped_at: string | null
    claim_count: number
    drawing_no: string | null
    quote_no: string | null
    drawing_file_id: number | null
    quote_document_id: number | null
    processes: (ProcessResultRow & { wait_seconds: number | null })[]
  }[]
}

// PRC-05 공정데이터 분석 (backend/app/prc_analysis.py)
export interface ProcessStat {
  process_code: string
  process_name: string
  is_outsourced: boolean
  measured_count: number
  average_hours: string | null
  min_hours: string | null
  max_hours: string | null
  share: string | null
  waited_count: number
  average_wait_hours: string | null
  running_count: number
  missing_time_count: number
}

export interface ProcessAnalysis {
  data_kind: DataKind
  date_from: string | null
  date_to: string | null
  processes: ProcessStat[]
  total_average_hours: string | null
  longest_process_code: string | null
  most_running_process_code: string | null
}

// MST-01 품질기준 관리 (backend/app/mst_quality_standards.py)
export interface QualityStandard {
  id: number
  inspection_type: string
  inspection_name: string
  target: 'material_lot' | 'production_order' | null
  // 빈 문자열 = 모든 제품 공통
  model_code: string
  item_name: string
  criterion: string
  method: string | null
  lower_limit: string | null
  upper_limit: string | null
  unit: string | null
  data_source: DataKind
}

export interface QualityStandardList {
  data_kind: DataKind
  total: number
  truncated: boolean
  inspection_types: { code: string; name: string; target: string; standard_count: number }[]
  items: QualityStandard[]
}

// HUB-05 AI학습 데이터관리 (backend/app/hub_training_data.py)
export interface TrainingKind {
  key: string
  name: string
  description: string
  available: boolean
  ready_label: string
  pending_label: string
  ready_count: number
  pending_count: number
  missing_cells: number
  cell_count: number
  missing_percent: string | null
  missing_definition: string
  edit_count: number | null
  last_changed_at: string | null
  has_price: boolean
  exportable: boolean
  blocked_reason: string | null
  last_export: { version_no: number; exported_at: string; exported_by: string | null; row_count: number } | null
}

export interface TrainingExportRecord {
  id: number
  dataset: string
  dataset_name: string
  version_no: number
  row_count: number
  content_sha256: string
  exported_at: string
  exported_by: string | null
}

export interface TrainingData {
  data_kind: DataKind
  kinds: TrainingKind[]
  exports: TrainingExportRecord[]
}

// QTE-05 ML분석, QTE-06 영향요인분석 (backend/app/qte_ml.py)
export interface MlInputImportance {
  name: string
  label: string
  importance_percent: string
}

export interface MlModelInfo {
  data_kind: DataKind
  available: boolean
  reason: string | null
  trained_on: DataKind | null
  source: string | null
  trained_at: string | null
  rows_train: number | null
  rows_valid: number | null
  mape_percent: string | null
  within_5_percent: string | null
  inputs: MlInputImportance[]
  notice: string
}

export interface MlContribution {
  name: string
  label: string
  value: string | null
  amount: string
}

export interface MlPrediction {
  file_id: number
  file_name: string
  drawing_no: string | null
  inputs: { name: string; label: string; value: string | null; unit: string | null; missing: boolean }[]
  missing_input_count: number
  predicted_amount: string | null
  base_amount: string | null
  rule_amount: string | null
  difference_percent: string | null
  top_contributions: MlContribution[]
}

export interface MlPredictionList {
  data_kind: DataKind
  available: boolean
  reason: string | null
  prices_hidden: boolean
  notice: string
  items: MlPrediction[]
}

// ADM-03 알림 설정, AGT-04 알림 및 추천 (backend/app/notifications.py)
export interface NotificationItem {
  id: number
  rule_code: string
  rule_name: string
  title: string
  body: string
  link_path: string | null
  target_ref: string | null
  created_at: string
  read: boolean
}

export interface NotificationPage {
  data_kind: DataKind
  unread_count: number
  total: number
  items: NotificationItem[]
}

export interface NotificationRule {
  code: string
  name: string
  description: string
  enabled: boolean
  roles: string[]
  default_roles: string[]
  customized: boolean
}

export interface NotificationRuleList {
  rules: NotificationRule[]
  role_options: { value: string; label: string }[]
  external_channel_count: number
}

// INB-05·SHP-05·AGT-02 메뉴별 Agent 화면 (backend/app/agent_scopes.py)
export interface AgentScope {
  feature_id: string
  title: string
  description: string
  // label = 화면에 보이는 글. description은 모델이 읽는 글이라 화면에 쓰지 않는다
  tools: { name: string; description: string; label: string }[]
  examples: string[]
  data_kind: DataKind
}

// AGT-03 의사결정 지원 (backend/app/agt_agent.py /agt/delivery-risks)
export interface DeliveryRiskRow {
  order_no: string
  // 수주 1건에 만드는 일이 여러 건인 회사만 온다
  work_order_no?: string | null
  product_name: string
  customer_name: string
  due_date: string
  days_to_due: number
  reason: 'overdue' | 'due_soon_unfinished'
  reason_text: string
  packed: boolean
  current_process_name: string | null
  remaining_process_count: number | null
  no_process_records: boolean
  not_passed_inspections: string[]
}

export interface DeliveryRisks {
  data_source: DataKind
  today: string
  soon_days: number
  period_end: string
  packing_process_name: string | null
  count: number
  overdue_count: number
  due_soon_unfinished_count: number
  no_due_date_count: number
  truncated: boolean
  rows: DeliveryRiskRow[]
}

// ADM-04 시스템 설정 (backend/app/adm_system.py)
export interface SystemLimit {
  group: string
  name: string
  value: string
  unit: string
}

export interface EditableSetting {
  key: string
  label: string
  description: string
  // bool의 값은 "1"(켜짐)과 "0"(꺼짐)이다
  kind: 'int' | 'decimal' | 'bool'
  minimum: string
  maximum: string
  unit: string
  used_by: string
  value: string
  default: string
  overridden: boolean
  updated_at: string | null
  updated_by: string | null
}

export interface SystemSettings {
  company_name: string
  data_kind: DataKind
  app_version: string
  db_revision: string | null
  limits: SystemLimit[]
  editable: EditableSetting[]
}

// PRC-03 작업조건관리 (backend/app/prc_work_conditions.py)
export interface WorkConditionOutlier {
  reference: string
  actual: string
  deviation_percent: string
  ended_at: string | null
}

export interface WorkConditionComparison {
  count: number
  average: string | null
  deviation_percent: string | null
  over_threshold: boolean | null
  outlier_count: number
  outliers: WorkConditionOutlier[]
  excluded_count: number
}

export interface WorkCondition {
  id: number
  process_code: string
  process_name: string
  process_known: boolean
  model_code: string
  item_name: string
  basis: string
  basis_label: string
  equipment_code: string | null
  standard_value: string
  unit: string | null
  note: string | null
  data_source: DataKind
  comparison: WorkConditionComparison | null
}

export interface WorkConditionList {
  data_kind: DataKind
  threshold_percent: string
  processes: { code: string; name: string; condition_count: number }[]
  basis_options: { value: string; label: string }[]
  over_threshold_count: number
  items: WorkCondition[]
}

// MST-02 작업표준관리 (backend/app/mst_work_standards.py)
export interface WorkStandard {
  id: number
  process_code: string
  process_name: string
  process_known: boolean
  is_outsourced: boolean
  // 빈 문자열 = 모든 제품 공통
  model_code: string
  step_no: number
  title: string
  procedure: string
  caution: string | null
  data_source: DataKind
}

export interface WorkStandardList {
  data_kind: DataKind
  total: number
  truncated: boolean
  processes: { code: string; name: string; is_outsourced: boolean; step_count: number }[]
  items: WorkStandard[]
}

// INB-03 입고 데이터관리 (backend/app/inb_data_quality.py)
export interface InboundCheckLot {
  lot_id: number
  lot_no: string
  received_on: string
  supplier_name: string
  material_grade: string
  spec: string
  detail: string
}

export interface InboundCheck {
  code: string
  name: string
  description: string
  severity: 'error' | 'warning'
  count: number
  lots: InboundCheckLot[]
  truncated: boolean
}

export interface InboundGradeGroup {
  normalized: string
  variants: { text: string; lot_count: number }[]
}

export interface InboundDataQuality {
  data_kind: DataKind
  lot_count: number
  clean_lot_count: number
  checks: InboundCheck[]
  grade_groups: InboundGradeGroup[]
}

// INB-04 공급처 품질분석 (backend/app/inb_supplier_quality.py)
export interface SupplierQualityRow {
  supplier_code: string
  supplier_name: string
  lot_count: number
  inspected_lot_count: number
  failed_lot_count: number
  uninspected_lot_count: number
  fail_rate: string | null
  total_weight_kg: string
  first_received_on: string
  last_received_on: string
  used_order_count: number
  linked_claim_count: number
}

export interface SupplierQualityData {
  data_kind: DataKind
  date_from: string | null
  date_to: string | null
  lot_count: number
  inspected_lot_count: number
  failed_lot_count: number
  fail_rate: string | null
  suppliers: SupplierQualityRow[]
}

// KPI-02 품질 KPI · KPI-03 KPI 관리 (backend/app/kpi_quality.py)
export interface RateKpi {
  code: string
  name: string
  // 분모가 0이면 null
  value: string | null
  numerator: number
  denominator: number
  baseline: string | null
  target: string | null
  direction: 'lower' | 'higher'
  monthly: { month: string; value: string; denominator: number }[]
}

export interface QualityKpis {
  data_kind: DataKind
  date_from: string | null
  date_to: string | null
  inspections: {
    code: string
    name: string
    required_for_shipment: boolean
    fail_rate: RateKpi
    first_pass_rate: RateKpi
  }[]
  claim_rate: RateKpi
  claim_count: number
  defect_types_available: boolean
  claims_by_cause: { process_name: string; claim_type_name: string; count: number }[]
}

export interface KpiTargetItem {
  code: string
  name: string
  group: 'lead_time' | 'quality' | 'delivery'
  unit: 'hours' | 'percent'
  direction: 'lower' | 'higher'
  baseline: string | null
  target: string | null
  set_at: string | null
  set_by: string | null
  note: string | null
}

export interface KpiTargets {
  data_kind: DataKind
  can_edit: boolean
  items: KpiTargetItem[]
}

export interface KpiTargetHistoryRow {
  baseline: string | null
  target: string | null
  note: string | null
  set_at: string
  set_by: string | null
}

// DSH-01 생산현황 (backend/app/dsh_production.py)
export interface ProductionStatus {
  data_kind: DataKind
  today: string
  order_count: number
  not_started_count: number
  in_progress_count: number
  completed_count: number
  waiting_count: number
  overdue_open_count: number
  no_due_date_open_count: number
  process_count: number
  processes: {
    process_code: string
    process_name: string
    is_outsourced: boolean
    running_count: number
    done_count: number
  }[]
  open_orders: {
    order_no: string
    work_order_no: string | null
    product_name: string
    customer_name: string
    due_date: string | null
    days_to_due: number | null
    current_process_name: string
    done_count: number
  }[]
}

// DSH-02 품질현황 (backend/app/dsh_quality.py)
export interface QualityStatus {
  data_kind: DataKind
  inspections: {
    code: string
    name: string
    required_for_shipment: boolean
    inspection_count: number
    fail_count: number
    fail_rate: string | null
    target_count: number
    first_pass_rate: string | null
  }[]
  blocked_order_count: number
  claim_count: number
  open_claim_count: number
  shipped_count: number
  claim_rate: string | null
  recent_fails: { inspected_at: string; inspection_name: string; target_no: string; details: string | null }[]
}

// DSH-04 출하현황 (backend/app/dsh_shipping.py)
export interface ShippingStatus {
  data_kind: DataKind
  today: string
  soon_days: number
  // 거짓이면 납기 안·넘김·준수율이 null이다
  delivery_rate_visible: boolean
  shipped_count: number
  on_time_count: number | null
  late_count: number | null
  no_due_date_shipped_count: number
  on_time_rate: string | null
  planned_count: number
  unshipped_order_count: number
  overdue_count: number
  due_soon_count: number
  no_due_date_unshipped_count: number
  monthly: { month: string; shipped_count: number; on_time_count: number | null; late_count: number | null }[]
  pending: {
    order_id: number
    order_no: string
    work_order_no: string | null
    product_name: string
    customer_name: string
    due_date: string
    days_to_due: number
    planned_ship_date: string | null
    packed: boolean
  }[]
}

// 현황 화면의 핵심 숫자·한 줄 요약·그래프 (backend/app/dsh_charts.py, dsh_timeline.py)
// 자료가 없는 값은 null이다(0이 아니다). 금액은 없다.
export interface ChartBasis {
  date_from: string | null
  date_to: string | null
  count: number
}

export type ChartOrderState = 'not_started' | 'in_progress' | 'completed'

export interface ProductionChartRow {
  order_id: number
  order_no: string
  work_order_no: string | null
  product_name: string
  customer_name: string
  status: ChartOrderState
  due_date: string | null
  overdue: boolean
  process_code: string | null
  process_name: string | null
  done_process_codes: string[]
  finished_on: string | null
  quantity: string | null
}

export interface ProductionCharts {
  days: number
  date_from: string
  date_to: string
  summary: string
  not_started_count: number
  in_progress_count: number
  completed_count: number
  overdue_count: number
  finished_count: number
  finished_quantity: string | null
  processes: { process_code: string; process_name: string; running_count: number; done_count: number }[]
  daily: { day: string; finished_count: number; quantity: string | null }[]
  rows: ProductionChartRow[]
  row_total: number
  basis: ChartBasis
}

export interface QualityChartRow {
  inspection_id: number
  inspected_on: string
  week_start: string
  inspection_code: string
  inspection_name: string
  target_no: string
  defect_type: string
  details: string | null
}

export interface QualityCharts {
  days: number
  date_from: string
  date_to: string
  summary: string
  inspection_count: number
  fail_count: number
  fail_rate: string | null
  blocked_order_count: number
  open_claim_count: number
  inspections: {
    code: string
    name: string
    inspection_count: number
    fail_count: number
    fail_rate: string | null
    target: string | null
    points: { week_start: string; inspection_count: number; fail_count: number; fail_rate: string }[]
  }[]
  defects: { name: string; count: number; cumulative_percent: string }[]
  rows: QualityChartRow[]
  basis: ChartBasis
}

export interface ShippingChartRow {
  shipment_id: number
  shipment_no: string
  order_no: string
  work_order_no: string | null
  product_name: string
  customer_name: string
  due_date: string | null
  shipped_on: string
  weight_kg: string | null
  delay_days: number | null
  delay_code: string | null
  date_check_needed: boolean
}

export interface ShippingCharts {
  days: number
  date_from: string
  date_to: string
  summary: string
  shipped_count: number
  weight_kg: string | null
  weighed_count: number
  overdue_count: number
  due_soon_count: number
  soon_days: number
  delivery_rate_visible: boolean
  on_time_count: number | null
  judged_count: number | null
  on_time_rate: string | null
  average_delay_days: string | null
  median_delay_days: string | null
  date_check_count: number
  daily: { day: string; shipped_count: number; weight_kg: string | null }[]
  customers: { customer_name: string; shipped_count: number; weight_kg: string | null }[]
  delays: { code: string; name: string; count: number }[]
  rows: ShippingChartRow[]
  basis: ChartBasis
}

export type TimelineState = 'RUN' | 'IDLE' | 'STOP' | 'ALARM' | 'DISCONNECTED' | 'NO_RECORD'

export interface TimelineSegment {
  state: TimelineState
  state_name: string
  started_at: string
  ended_at: string
}

export interface EquipmentTimeline {
  equipment_code: string
  name: string
  state: TimelineState
  state_name: string
  last_seen_at: string | null
  availability_percent: string | null
  alarm_count: number
  segments: TimelineSegment[]
  speeds: { at: string; speed: string }[]
}

export interface EquipmentCharts {
  window_minutes: number
  started_at: string
  ended_at: string
  summary: string
  running_count: number
  alarm_count: number
  disconnected_count: number
  availability_percent: string | null
  lines: EquipmentTimeline[]
  never_connected: string[]
}

// SHP-04 클레임분석 (backend/app/shp_claims.py)
export interface ClaimRecord {
  id: number
  claim_no: string
  received_on: string
  claim_type: string
  claim_type_name: string
  description: string
  cause_process_code: string | null
  cause_process_name: string | null
  status: 'open' | 'closed'
  product_lot_no: string
  shipment_no: string
  order_no: string
  product_name: string
  customer_name: string
  shipped_at: string | null
  data_source: DataKind
  created_at: string
}

export interface CodeOption {
  code: string
  name: string
}

export interface ClaimPage extends Page<ClaimRecord> {
  data_kind: DataKind
  types: CodeOption[]
  processes: CodeOption[]
}

export interface ClaimBucket {
  key: string
  name: string
  count: number
}

export interface ClaimAnalysis {
  data_kind: DataKind
  claim_count: number
  open_count: number
  shipped_count: number
  claimed_shipment_count: number
  // 클레임률(%). 출하 완료가 0건이면 null
  claim_rate: string | null
  by_type: ClaimBucket[]
  by_customer: ClaimBucket[]
  by_cause_process: ClaimBucket[]
  monthly: ClaimBucket[]
}

// SHP-03 검사결과관리 (backend/app/shp_inspections.py)
export interface InspectionRecord {
  id: number
  inspection_type: string
  inspection_name: string
  target: 'material_lot' | 'production_order'
  target_no: string
  target_description: string
  result: 'pass' | 'fail'
  inspected_at: string
  inspector: string | null
  details: string | null
  // 측정기와 측정값("항목 값 단위"). 현장 화면에서 넣는다
  instrument: string | null
  measurements: string[]
  data_source: DataKind
  created_at: string
}

export interface InspectionTypeOption {
  code: string
  name: string
  target: 'material_lot' | 'production_order'
  required_for_shipment: boolean
}

export interface InspectionPage extends Page<InspectionRecord> {
  data_kind: DataKind
  types: InspectionTypeOption[]
}

export interface BlockedOrder {
  order_no: string
  work_order_no: string | null
  product_name: string
  customer_name: string
  due_date: string | null
  missing_inspections: string[]
  failed_inspections: string[]
}

// SHP-02 LOT추적관리 (backend/app/shp_lot_trace.py)
export interface LotTrace {
  data_kind: DataKind
  matched_by: 'product_lot' | 'shipment' | 'work_order' | 'order'
  order: {
    order_no: string
    work_order_no: string | null
    product_name: string
    model_code: string | null
    drawing_no: string | null
    quote_no: string | null
    customer_name: string
    order_confirmed_at: string | null
    work_order_confirmed_at: string | null
    due_date: string | null
    data_source: DataKind
    // 번호가 같은 도면 파일·견적서(없으면 null). 금액은 열람 권한이 있을 때만
    drawing_file_id: number | null
    drawing_file_name: string | null
    quote_document_id: number | null
    quote_cost_status: string | null
    quote_total_amount: string | null
    quote_amount_visible: boolean
    // 견적 작성 화면에서 만든 견적과 현장(현장 단위 회사). 없으면 null
    estimate_id: number | null
    estimate_total_amount: string | null
    site_id: number | null
  }
  shipment: {
    shipment_no: string
    product_lot_no: string
    planned_ship_date: string | null
    shipped_at: string | null
  } | null
  processes: {
    process_code: string
    process_name: string
    is_outsourced: boolean
    started_at: string | null
    ended_at: string | null
    vendor_name: string | null
  }[]
  inspections: {
    inspection_type: string
    inspection_name: string
    result: 'pass' | 'fail'
    inspected_at: string
    inspector: string | null
    details: string | null
  }[]
  materials: {
    lot_no: string
    received_on: string
    supplier_name: string
    material_grade: string
    spec: string
    mill_cert_no: string | null
    latest_inspection: 'pass' | 'fail' | null
    other_order_count: number
  }[]
  claims: {
    claim_no: string
    received_on: string
    claim_type: string
    claim_type_name: string
    description: string
    cause_process_name: string | null
    status: 'open' | 'closed'
  }[]
}

// PRC-01 공정실적관리 (backend/app/prc_results.py)
export type ProductionState = 'not_started' | 'in_progress' | 'completed'

export interface OrderProgress {
  id: number
  order_no: string
  work_order_no: string | null
  work_order_confirmed_at: string | null
  product_name: string
  customer_name: string
  due_date: string | null
  state: ProductionState
  done_count: number
  process_count: number
  current_process_name: string | null
  // 이 건으로 만들 수량(없으면 null). 수량 값은 글자(소수 정밀도 유지)
  planned_quantity: string | null
  data_source: DataKind
}

// 제작 건 등록·작업지시 확정 (backend/app/prc_orders.py)
export interface OrderCandidate {
  order_no: string
  order_date: string
  customer_name: string
  line_count: number
  first_item_name: string
  due_date: string | null
  data_source: DataKind
}

export interface ProductionOrderOut {
  id: number
  order_no: string
  work_order_no: string | null
  work_order_confirmed_at: string | null
}

export interface OrderProgressPage extends Page<OrderProgress> {
  data_kind: DataKind
}

export interface ProcessResultRow {
  process_code: string
  process_name: string
  is_outsourced: boolean
  recorded: boolean
  started_at: string | null
  ended_at: string | null
  // 시작·종료가 모두 있을 때만(초)
  duration_seconds: number | null
  vendor_id: number | null
  vendor_name: string | null
  remarks: string | null
}

export interface OrderProcesses {
  data_kind: DataKind
  order: OrderProgress
  processes: ProcessResultRow[]
}

export interface ShippableOrder {
  id: number
  order_no: string
  work_order_no: string | null
  product_name: string
  customer_name: string
  due_date: string | null
  missing_inspections: string[]
}

export interface ProcessDataPage {
  data_kind: DataKind
  jobs: ProcessJob[]
  samples: ProcessSample[]
  rejected_total: number
  rejected: RejectedMessage[]
}

// HUB-01 Agent 문서(문서 검색, backend/app/hub_documents.py). INB-05·SHP-05의 답변 근거로 쓴다.
export interface AgentDocumentSource {
  doc_no: string
  revision: string
  title: string
  section: string
  chunk_seq: number
  // 답변의 숫자 가운데 이 부분에 적혀 있는 것
  numbers: string[]
}

export interface AgentDocument {
  id: number
  doc_no: string
  doc_type: string
  doc_type_name: string
  title: string
  revision: string
  // 같은 문서번호의 가장 최근 개정만 검색된다
  is_current: boolean
  data_source: DataKind
  file_name: string
  char_count: number
  chunk_count: number
  indexed_chunk_count: number
  uploaded_by_name: string
  created_at: string
}

export interface AgentDocumentChunk {
  seq: number
  section: string
  text: string
  indexed: boolean
}

export interface AgentDocumentDetail extends AgentDocument {
  chunks: AgentDocumentChunk[]
}

export interface AgentDocumentList {
  items: AgentDocument[]
  doc_types: { code: string; name: string }[]
  // 색인(임베딩)을 지금 할 수 있는지. 못 하면 문서는 저장되고 "색인 대기"로 남는다
  embedding: { available: boolean; reason: string | null; model: string | null }
  max_file_bytes: number
  data_kind: DataKind
}
