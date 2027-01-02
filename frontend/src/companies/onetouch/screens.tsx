// 이 회사만 쓰는 화면 값(공통 화면이 src/companies/index.ts로 읽는다).
// 회사 표시(ADM-01): 로고는 회사가 준 로고를 선명하게 다시 그린 SVG다(투명 배경, 비율 4.25 : 1).
// 색과 비율을 바꾸지 않는다. 글자가 남색이라 흰 바탕 위에만 둔다(로그인 카드와 머리띠가 흰색이다).
// 받은 날과 지난 로고는 docs/onetouch/decisions-for-pm.md 22절. 회사 이름은 서버의 회사 프로필 값이다.
import type { CompanyScreens } from '../index'
import { FIELD } from './field'
import logo from './logo.svg'
import { StoryPage } from './story/StoryPage'

export const SCREENS: CompanyScreens = {
  // 로고 그림 안에 "(주)원터치 ONETOUCH"가 들어 있어 이름 글자를 따로 적지 않는다(사용자 지시 2026-12-25)
  brand: { logo, logoIncludesName: true },
  field: FIELD,
  orderStory: { label: '주문 따라가기', Page: StoryPage },
}
