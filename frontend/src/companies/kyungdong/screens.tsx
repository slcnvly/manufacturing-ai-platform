// 이 회사만 쓰는 화면(공통 화면이 src/companies/index.ts로 읽는다).
// QTE-03 견적 구조 원가: 견적별 입력, 옵션·제어반 가격 기준 탭, 작업량 기준 탭. HUB-01 자료 요청 표 가져오기.
import type { CompanyScreens } from '../index'
import { CostTabs } from './CostTabs'
import { QuoteInputsForm } from './QuoteInputsForm'
import { RequestImportPage } from './RequestImportPage'

export const SCREENS: CompanyScreens = {
  quoteStructure: {
    kindLabels: { control_panel: '제어반' },
    InputsForm: QuoteInputsForm,
    CostTabs,
  },
  importForms: [{ form: 'request_table', key: 'request', label: '자료 요청 표 가져오기', Page: RequestImportPage }],
}
