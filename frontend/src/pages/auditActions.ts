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
  'item.created': '품목 등록',
  'item.activated': '품목 사용',
  'item.deactivated': '품목 사용 중지',
  'customer.created': '거래처 등록',
  'customer.activated': '거래처 사용',
  'customer.deactivated': '거래처 사용 중지',
  'cli.item.created': 'CLI 가상 품목 등록',
  'cli.customer.created': 'CLI 가상 거래처 등록',
  'order_import.uploaded': '수주 엑셀 업로드',
  'order_import.rejected': '수주 엑셀 거부',
  'order_import.confirmed': '수주 업로드 확정',
  'order_import.confirm_rejected': '수주 확정 재검증 실패',
  'order_import.cancelled': '수주 업로드 취소',
  'agent.tool_forbidden': 'Agent 도구 권한 거부',
  'agent.tool_invalid': 'Agent 도구 요청 검증 실패',
  'agent.limit_exceeded': 'Agent 한도 초과',
  'agent.history_view_other': 'Agent 타인 질문 이력 열람',
}

export function auditActionLabel(action: string): string {
  return AUDIT_ACTION_LABELS[action] ?? action
}
