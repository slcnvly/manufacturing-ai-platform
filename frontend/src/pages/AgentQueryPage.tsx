// AGT-01 통합 AI질의: 질문 하나씩 독립 처리(이전 대화를 이어받지 않음). 읽기 전용 조회 도구 전체를 쓴다.
// 다른 화면(알림 및 추천)에서 "?q=질문"으로 넘어오면 그 질문을 입력 칸에 채워 둔다(자동으로 보내지 않는다).
import { Flex, Typography } from 'antd'
import { useSearchParams } from 'react-router'
import { AgentAsk } from '../components/AgentAsk'
import { PageTitle } from '../components/PageTitle'

const EXAMPLES = ['거래처 0071의 확정 수주 라인은 몇 건이야?', '월별 수주 라인 수는?', '미리보기 상태인 업로드 배치의 오류 행은 몇 건이야?']

export function AgentQueryPage() {
  const [params] = useSearchParams()
  return (
    <>
      <PageTitle spaced />
      <Flex vertical gap={12} style={{ maxWidth: 960 }}>
        <Typography.Text type="secondary">
          확정 수주, 수주 업로드 이력·오류, 품목·거래처, 클레임, LOT 추적, 리드타임, 견적 원가 구성, 납기 위험을 조회해 답합니다. 질문은 하나씩
          따로 처리되며 이전 질문 내용을 기억하지 않습니다. 조회만 할 수 있고 데이터를 바꾸지 않습니다.
        </Typography.Text>
        <AgentAsk examples={EXAMPLES} placeholder="예: 거래처 0071의 이번 달 수주 수량 합계는?" initialQuestion={params.get('q') ?? undefined} />
      </Flex>
    </>
  )
}
