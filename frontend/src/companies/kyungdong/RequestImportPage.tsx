// HUB-01 자료 요청 표 가져오기(이 회사 전용 양식). 화면의 틀은 공통 양식 가져오기 화면을 쓴다.
import { ImportPage } from '../../pages/BaselineImportPage'
import type { ImportVariant } from '../../pages/BaselineImportPage'

const REQUEST: ImportVariant = {
  key: ['hub', 'request-imports'],
  path: '/hub/request-imports',
  title: '자료 요청 표 가져오기',
  intro:
    '회사가 ✎ 칸을 채워 돌려준 자료 요청 표(.xlsx, 시트 6개)를 올립니다. ① 견적-도면 짝·⑤ 실제 원가 → 견적 이력, ② 구매 단가 → 단가 기준, ③ 제작 작업량 → 작업량 기준의 후보 줄(쓰지 않음 상태), ④ 옵션·제어반 → 가격 기준, ⑥ 도면 확인 → 도면 확인표 정답. ✎ 칸이 빈 줄은 답 없음으로 보고 아무것도 바꾸지 않습니다. 보낸 표를 함께 올리면 미리 채운 칸이 바뀐 줄에 경고를 답니다. 줄인 표(3장: ① 견적과 도면 짝 → 견적 이력, ② 제작 작업량 기준 → 작업량 기준과 임률, ③ 단가 없는 구매품·제어반 → 단가 기준)도 같은 곳에 올립니다.',
  historyTitle: '자료 요청 표 업로드 이력',
  sentFile: true,
  alwaysExclude: true,
}

export function RequestImportPage() {
  return <ImportPage variant={REQUEST} />
}
