// 현장 화면(/pop)의 이 회사 부분. 색과 배치는 PM이 준 시안(2026-12-25)을 따른다.
import type { CompanyFieldScreens } from '../../index'
import { FinishPage } from './FinishPage'
import { PrepPage } from './PrepPage'
import { WorkPage } from './WorkPage'

export const FIELD: CompanyFieldScreens = {
  colors: { main: '#234A5C', panel: '#E1ECF0', disabled: '#DBE4E9', disabledText: '#5B6A73', title: '#1C3543', text: '#57707C' },
  words: { jobNo: '제작번호', search: '작업 검색', find: '제작번호 찾기' },
  PrepPage,
  WorkPage,
  FinishPage,
}
