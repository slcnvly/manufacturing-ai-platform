// 이 회사만 쓰는 화면 값(공통 화면이 src/companies/index.ts로 읽는다).
// 회사 표시(ADM-01): 로고는 회사 공식 누리집의 머리띠 그림이다(170×38 PNG, 투명 배경).
// 출처와 받은 날은 docs/onetouch/decisions-for-pm.md 22절. 회사 이름은 서버의 회사 프로필 값이다.
import type { CompanyScreens } from '../index'
import { FIELD } from './field'
import logo from './logo.png'

export const SCREENS: CompanyScreens = {
  // 로고 그림 안에 "(주)원터치 ONETOUCH"가 들어 있어 이름 글자를 따로 적지 않는다(사용자 지시 2026-12-25)
  brand: { logo, logoIncludesName: true },
  field: FIELD,
}
