// 한 회사만 쓰는 화면을 공통 화면에 끼우는 자리.
// 회사 폴더(src/companies/<회사>/screens.tsx)가 SCREENS를 내놓고, 공통 화면은 로그인 정보의
// company_code로 그 회사 것만 읽는다. 공통 화면 코드에는 회사 이름도 회사 전용 문구도 적지 않는다.
// 이 폴더에 없는 회사는 빈 값이다(끼울 화면 없음).
import type { ComponentType, ReactNode } from 'react'
import type { RuleQuote } from '../api/types'
import type { FieldSetup, JobDetail } from '../field/types'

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

// 회사 표시: 로고 그림(회사 폴더에 둔 파일을 screens.tsx가 import해서 내놓는다).
// 회사 이름은 여기 두지 않는다(서버의 회사 프로필 값을 쓴다).
export interface CompanyBrand {
  logo?: string
  // 로고 그림 안에 회사 이름이 들어 있는가. 그러면 이름 글자를 따로 적지 않는다
  logoIncludesName?: boolean
}

// 현장 화면(/pop)의 회사 부분: 색, 부르는 말, 작업 한 건의 화면 셋(시작 전 확인, 작업 기록, 마감·검사).
// 오늘 작업 화면과 창·숫자판·저장은 공통이다(src/field).
export interface JobPageProps {
  job: JobDetail
  setup: FieldSetup
}

export interface CompanyFieldScreens {
  colors: { main: string; panel: string; disabled: string; disabledText: string; title: string; text: string }
  words: {
    // 작업지시 번호를 부르는 말
    jobNo: string
    // 번호 찾기 단추(오늘 작업 화면의 위쪽과 아래쪽)
    search: string
    find: string
  }
  PrepPage: ComponentType<JobPageProps>
  WorkPage: ComponentType<JobPageProps>
  FinishPage: ComponentType<JobPageProps>
}

export interface CompanyScreens {
  brand?: CompanyBrand
  field?: CompanyFieldScreens
  quoteStructure?: QuoteStructureScreens
  importForms?: ImportFormScreen[]
  // 주문 한 건을 단계별로 크게 보여 주는 화면(보기만 한다). 메뉴 맨 위와 첫 화면의 단추로 연다
  orderStory?: { label: string; Page: ComponentType }
}

export const ORDER_STORY_PATH = '/story'

const modules = import.meta.glob<{ SCREENS: CompanyScreens }>('./*/screens.tsx', { eager: true })

export function companyScreens(code: string): CompanyScreens {
  return modules[`./${code}/screens.tsx`]?.SCREENS ?? {}
}

// 현장 단위 견적 구조를 쓰고 그 화면이 있는 회사에서, 주문 흐름을 볼 수 있는 역할에게만 있다
export function orderStoryFor(me: { company_code: string; site_quotes: boolean; permissions: Partial<Record<string, unknown>> }) {
  return me.site_quotes && me.permissions.PRC !== undefined ? companyScreens(me.company_code).orderStory : undefined
}

// 회사 표시. 로그인 전에는 회사 코드를 모른다(공개 응답은 회사 이름·데이터 종류뿐이다).
// 한 배포본에는 한 회사 폴더만 들어 있으므로, 코드가 없으면 하나뿐인 회사 폴더의 것을 쓴다.
// 회사 폴더가 없거나 둘 이상이면 로고 없이 이름만 나온다.
export function companyBrand(code?: string): CompanyBrand | undefined {
  if (code) return companyScreens(code).brand
  const all = Object.values(modules)
  return all.length === 1 ? all[0].SCREENS.brand : undefined
}
