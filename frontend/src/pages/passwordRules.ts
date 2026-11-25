// 화면 입력 안내용 길이 검사. 실제 정책은 백엔드가 검사한다(NFKC 정규화 후 10~128자,
// backend/app/config.py의 password_min_length와 같은 값으로 맞춘다).
// Python len()과 같게 코드포인트 수로 센다.
export const PASSWORD_MIN = 10
export const PASSWORD_MAX = 128

export function passwordLength(value: string): number {
  return [...value.normalize('NFKC')].length
}

export const passwordLengthRule = {
  validator: (_: unknown, value: unknown) => {
    const length = typeof value === 'string' ? passwordLength(value) : 0
    return length >= PASSWORD_MIN && length <= PASSWORD_MAX
      ? Promise.resolve()
      : Promise.reject(new Error(`${PASSWORD_MIN}자 이상 ${PASSWORD_MAX}자 이하로 입력하세요.`))
  },
}

export const PASSWORD_HINT = `${PASSWORD_MIN}자 이상 ${PASSWORD_MAX}자 이하. 문자 조합 규칙은 없습니다. 긴 문장형 비밀번호를 권장합니다.`
