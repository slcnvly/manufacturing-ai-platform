// 한 회사만 쓰는 화면을 공통 화면에 끼우는 자리.
// 회사 폴더(src/companies/<회사>/screens.tsx)가 SCREENS를 내놓고, 공통 화면은 로그인 정보의
// company_code로 그 회사 것만 읽는다. 공통 화면 코드에는 회사 이름도 회사 전용 문구도 적지 않는다.
// 이 폴더에 없는 회사는 빈 값이다(끼울 화면 없음).
import type { ComponentType, ReactNode } from 'react'
import type { RuleQuote } from '../api/types'

// 견적 구조 원가(QTE-03)의 회사 화면
export interface QuoteStructureScreens {
  // 원가 줄 종류 가운데 이 회사만 쓰는 이름
  kindLabels: Partial<Record<string, string>>
  // 견적별 입력(다시 계산)
  InputsForm: ComponentType<{ quote: RuleQuote }>
  // 원가 계산 화면을 감싸 이 회사의 기준 탭을 더한다
  CostTabs: ComponentType<{ costTab: ReactNode; canWrite: boolean }>
}

// 회사 전용 양식 가져오기 탭(HUB-01). form = 서버 회사 프로필의 import_forms 값
export interface ImportFormScreen {
  form: string
  key: string
  label: string
  Page: ComponentType
}

export interface CompanyScreens {
  quoteStructure?: QuoteStructureScreens
  importForms?: ImportFormScreen[]
}

const modules = import.meta.glob<{ SCREENS: CompanyScreens }>('./*/screens.tsx', { eager: true })

export function companyScreens(code: string): CompanyScreens {
  return modules[`./${code}/screens.tsx`]?.SCREENS ?? {}
}
