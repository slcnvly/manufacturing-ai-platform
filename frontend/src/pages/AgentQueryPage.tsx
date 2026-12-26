// AGT-01 통합 AI질의: 질문 하나씩 독립 처리(이전 대화를 이어받지 않음). 읽기 전용 조회 도구 전체를 쓴다.
// 다른 화면(현황·KPI의 "AI에게 물어보기", 알림 및 추천)에서 "?q=질문"으로 넘어오면 그 질문을 입력 칸에 채워 둔다
// (자동으로 보내지 않는다). 추천 질문은 서버가 회사 설정에서 보낸다(시험에서 맞게 답한 것만 넣어 둔다).
import { Flex, Typography } from 'antd'
import { useSearchParams } from 'react-router'
import { AgentAsk } from '../components/AgentAsk'
import { PageTitle } from '../components/PageTitle'

export function AgentQueryPage() {
  const [params] = useSearchParams()
  const question = params.get('q') ?? undefined
  return (
    <>
      <PageTitle spaced />
      <Flex vertical gap={12} style={{ maxWidth: 960 }}>
        <Typography.Text type="secondary">
          이 시스템에 들어 있는 자료를 조회해 답합니다. 질문은 하나씩 따로 처리되며 이전 질문 내용을 기억하지 않습니다. 조회만 할 수 있고
          데이터를 바꾸지 않습니다.
        </Typography.Text>
        <AgentAsk key={question} placeholder="예: 최근 30일 동안 몇 건을 출하했어?" initialQuestion={question} />
      </Flex>
    </>
  )
}
