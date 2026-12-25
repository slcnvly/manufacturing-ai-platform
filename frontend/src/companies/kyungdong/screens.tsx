// 이 회사만 쓰는 화면(공통 화면이 src/companies/index.ts로 읽는다).
// QTE-03 견적 구조 원가: 견적별 입력, 옵션·제어반 가격 기준 탭, 작업량 기준 탭. HUB-01 자료 요청 표 가져오기.
import type { CompanyScreens } from '../index'
import { CostTabs } from './CostTabs'
import { FIELD } from './field'
// 회사 문양(사용자가 회사 자료에서 받아 준 파일, 2026-12-23). 이름은 그림이 아니라 글자로 쓴다
import logo from './logo.png'
import { QuoteInputsForm } from './QuoteInputsForm'
import { RequestImportPage } from './RequestImportPage'

export const SCREENS: CompanyScreens = {
  brand: { logo },
  field: FIELD,
  quoteStructure: {
    kindLabels: { control_panel: '제어반' },
    InputsForm: QuoteInputsForm,
    CostTabs,
  },
  importForms: [{ form: 'request_table', key: 'request', label: '자료 요청 표 가져오기', Page: RequestImportPage }],
}
