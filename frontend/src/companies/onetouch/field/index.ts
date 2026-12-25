// 현장 화면(/pop)의 이 회사 부분. 색과 배치는 PM이 준 시안(2026-12-25)을 따른다.
import type { CompanyFieldScreens } from '../../index'
import { FinishPage } from './FinishPage'
import { PrepPage } from './PrepPage'
import { WorkPage } from './WorkPage'

export const FIELD: CompanyFieldScreens = {
  colors: { main: '#24466A', panel: '#E3EAF3', disabled: '#DCE3EA', disabledText: '#566676', title: '#1D3045', text: '#566879' },
  words: { jobNo: '작업지시', search: 'LOT 스캔', find: 'LOT 찾기' },
  PrepPage,
  WorkPage,
  FinishPage,
}
