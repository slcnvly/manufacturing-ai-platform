// 감사 로그 action 코드 → 화면 표시 이름. 목록에 없는 코드는 코드 그대로 보여준다.
export const AUDIT_ACTION_LABELS: Record<string, string> = {
  'auth.login_succeeded': '로그인 성공',
  'auth.login_failed': '로그인 실패',
  'auth.logout': '로그아웃',
  'auth.password_changed': '본인 비밀번호 변경',
  'user.created': '사용자 생성',
  'user.updated': '사용자 수정',
  'user.role_changed': '권한(역할) 변경',
  'user.deactivated': '사용자 비활성화',
  'user.password_reset': '관리자 비밀번호 재설정',
  'cli.admin_created': 'CLI 관리자 생성',
  'cli.password_reset': 'CLI 비밀번호 재설정',
}

export function auditActionLabel(action: string): string {
  return AUDIT_ACTION_LABELS[action] ?? action
}
