// INB-05 입고 AI Agent, SHP-05 출하 AI Agent, AGT-02 생산/품질 분석.
// 통합 AI질의와 같은 엔진을 쓰되 화면마다 쓸 수 있는 조회 도구를 좁힌다. 화면 설명·도구·예시 질문은 서버에서 받는다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Flex, Spin, Typography } from 'antd'
import { apiFetch, errorMessage } from '../api/client'
import type { AgentScope } from '../api/types'
import { AgentAsk } from '../components/AgentAsk'
import { SyntheticNote } from '../components/SyntheticNote'

// 서버의 문서 검색 도구 이름(backend/app/agent_tools_docs.py)
const DOCUMENT_SEARCH_TOOL = 'search_documents'

function ScopedAgentPage({ code }: { code: string }) {
  const scope = useQuery({
    queryKey: ['agt', 'scope', code],
    queryFn: () => apiFetch<AgentScope>(`/agt/scopes/${code}`),
  })
  const data = scope.data
  return (
    <Flex vertical gap={12} style={{ maxWidth: 960 }}>
      {scope.isPending && <Spin />}
      {scope.isError && <Alert type="error" showIcon title={errorMessage(scope.error)} />}
      {data && (
        <>
          <Typography.Title level={4} style={{ margin: 0 }}>
            {data.title}
          </Typography.Title>
          {data.data_kind === 'synthetic' && (
            <SyntheticNote text="이 환경의 답은 가상 데이터를 조회한 결과입니다." />
          )}
          <Typography.Text type="secondary">
            {data.description} 질문은 하나씩 따로 처리되며 조회만 합니다.
            {/* 문서 검색 도구가 이 화면의 묶음에 없을 때만 알린다(입고·출하 화면에는 문서 검색이 있다) */}
            {!data.tools.some((tool) => tool.name === DOCUMENT_SEARCH_TOOL) &&
              ' 이 화면에서는 기준서·매뉴얼 같은 문서를 검색하지 않습니다(문서 검색은 입고·출하 AI Agent 화면에서 합니다).'}
          </Typography.Text>
          {/* 도구의 영문 이름은 화면에 쓰지 않는다(일하는 사람이 읽을 글이 아니다). 무엇을 찾아보는지만 적는다 */}
          <Card size="small" title="이 화면에서 찾아볼 수 있는 것">
            <ul style={{ margin: 0, paddingInlineStart: 20 }}>
              {data.tools.map((tool) => (
                <li key={tool.name} data-tool={tool.name}>
                  <Typography.Text type="secondary">{tool.label}</Typography.Text>
                </li>
              ))}
            </ul>
          </Card>
          <AgentAsk scope={code} examples={data.examples} placeholder="질문을 입력하거나 아래 예시를 누르세요." />
        </>
      )}
    </Flex>
  )
}

export function InboundAgentPage() {
  return <ScopedAgentPage code="INB-05" />
}

export function ShippingAgentPage() {
  return <ScopedAgentPage code="SHP-05" />
}

export function AnalysisAgentPage() {
  return <ScopedAgentPage code="AGT-02" />
}
