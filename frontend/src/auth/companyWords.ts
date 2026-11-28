// 회사별 말(서버의 회사 프로필 → /auth/me). 화면 코드는 회사 고유의 말을 직접 적지 않고 여기서 읽는다.
// 값은 로그인 정보(me)를 받을 때 한 번 넣는다(AuthProvider). 한 실행 환경에는 한 회사만 있다.
import type { Me } from '../api/types'

export type CompanyWordKey = 'production_order' | 'product_model' | 'ml_input_examples' | 'shipping_document_examples'

interface CompanyWords {
  terms: Partial<Record<string, string>>
  finalProcessName: string
  finalStageLabel: string
  undecided: string
  importForms: string[]
}

const EMPTY: CompanyWords = { terms: {}, finalProcessName: '', finalStageLabel: '', undecided: '', importForms: [] }
let current: CompanyWords = EMPTY

export function setCompanyWords(me: Me | null): void {
  current =
    me === null
      ? EMPTY
      : {
          terms: me.terms,
          finalProcessName: me.final_process_name,
          finalStageLabel: me.final_stage_label,
          undecided: me.undecided_label,
          importForms: me.import_forms,
        }
}

// 회사별 말 하나. 회사 프로필에 없으면 서버가 "… 계획서 기준 미정"을 준다.
export function word(key: CompanyWordKey): string {
  return current.terms[key] ?? current.undecided
}

// 마지막 공정(이 공정이 끝나면 만든 것으로 본다)의 이름. 공정 목록이 없으면 미정 문구.
export function finalProcessName(): string {
  return current.finalProcessName
}

// 화면에서 마지막 단계를 부르는 짧은 말(열 이름, "… 완료 / … 전" 꼬리표). 회사 프로필에 없으면 마지막 공정 이름.
export function finalStageLabel(): string {
  return current.finalStageLabel
}

export function undecidedLabel(): string {
  return current.undecided
}

// 이 회사가 쓰는 양식 가져오기(HUB-01 탭)
export function hasImportForm(form: string): boolean {
  return current.importForms.includes(form)
}
