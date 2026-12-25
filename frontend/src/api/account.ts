// 화면에 보이는 계정 이름. 자동 점검이 쓰는 계정(아이디가 e2e_로 시작, 서버의 TEST_USER_PREFIX)은 아이디 대신
// "점검용 계정"으로 보인다. 계정과 기록은 서버에 그대로 있다(보이는 글자만 바꾼다).
const TEST_PREFIX = 'e2e_'

export function accountName(loginId: string): string {
  return loginId.startsWith(TEST_PREFIX) ? '점검용 계정' : loginId
}
