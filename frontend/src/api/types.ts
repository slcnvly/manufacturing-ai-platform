// 백엔드 응답 타입(backend/app/auth.py, admin_users.py, admin_audit.py, mst_codes.py, hub_orders.py, agt_agent.py와 같게 유지)

export type PermissionLevel = 'read' | 'write'
export type DataEnvironment = 'synthetic' | 'reference' | 'onetouch'

export interface Me {
  id: number
  login_id: string
  display_name: string
  role: string
  role_name: string
  must_change_password: boolean
  permissions: Partial<Record<string, PermissionLevel>>
  data_environment: DataEnvironment
  // reference 환경의 자료 출처 이름(서버 설정값). 그 밖의 환경에서는 빈 값
  data_environment_label: string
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
  data_source: DataEnvironment
  created_at: string
  updated_at: string
}

export interface CustomerRow {
  id: number
  customer_code: string
  customer_name: string
  is_active: boolean
  data_source: DataEnvironment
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
  data_source: DataEnvironment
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
  is_valid: boolean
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
  data_source: DataEnvironment
}

// AGT-01, AGT-05
export type AgentDisabledReason = 'disabled' | 'no_key' | 'no_model' | 'environment'

export interface AgentStatus {
  enabled: boolean
  reason: AgentDisabledReason | null
  model: string | null
  data_environment: DataEnvironment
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
  evidence: { kind: string; ids: (number | string)[]; [key: string]: unknown } | null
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
  data_source: DataEnvironment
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
  data_source: DataEnvironment
  status: BaselineBatchStatus
  uploaded_by_login_id: string | null
  uploaded_at: string
  cancelled_by_login_id: string | null
  cancelled_at: string | null
  can_exclude_error_rows: boolean
  prices_visible: boolean
  sheets: BaselineSheet[]
  skipped_sheets: { sheet: string; reason: string }[]
}

export interface BaselineBatchSummary {
  id: number
  file_name: string
  data_source: DataEnvironment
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
