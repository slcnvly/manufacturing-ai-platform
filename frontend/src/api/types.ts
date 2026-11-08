// 백엔드 응답 타입(backend/app/auth.py, admin_users.py, admin_audit.py와 같게 유지)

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
