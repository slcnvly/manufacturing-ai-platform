// AGT-01 통합 AI질의(V0.5): 질문 하나씩 독립 처리(이전 대화를 이어받지 않음). 읽기 전용 조회 도구만 쓴다.
// 상태: 비활성(503) / 진행 중 / 시간 초과·오류(서버 안내 문구) / 답변. 답변에는 "가상 데이터", "근거 확인 필요" 표시.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Flex, Input, Spin, Typography } from 'antd'
import { useState } from 'react'
import { ApiError, apiFetch, errorMessage } from '../api/client'
import type { AgentDisabledReason, AgentQuestion, AgentStatus } from '../api/types'
import { AgentAnswer } from '../components/AgentAnswer'

const QUESTION_MAX_CHARS = 1000

const DISABLED_REASONS: Record<AgentDisabledReason, string> = {
  disabled: 'Agent 기능이 꺼져 있습니다(AGENT_ENABLED).',
  no_key: 'OpenAI API 키가 설정되지 않았습니다.',
  no_model: '사용할 모델이 설정되지 않았습니다.',
  environment: '현재 데이터 환경에서는 Agent를 사용할 수 없습니다.',
}

const EXAMPLES = ['거래처 0071의 확정 수주 라인은 몇 건이야?', '월별 수주 라인 수는?', '미리보기 상태인 업로드 배치의 오류 행은 몇 건이야?']

function DisabledNotice({ reason }: { reason: AgentDisabledReason | null }) {
  return (
    <Alert
      type="info"
      showIcon
      title="Agent 비활성"
      description={`${reason ? DISABLED_REASONS[reason] : ''} 다른 메뉴(데이터조회 등)는 정상적으로 사용할 수 있습니다. 관리자에게 문의해 주세요.`}
    />
  )
}

export function AgentQueryPage() {
  const queryClient = useQueryClient()
  const [question, setQuestion] = useState('')
  const status = useQuery({
    queryKey: ['agt', 'status'],
    queryFn: () => apiFetch<AgentStatus>('/agt/status'),
  })
  const ask = useMutation({
    mutationFn: (text: string) => apiFetch<AgentQuestion>('/agt/questions', { method: 'POST', body: { question: text } }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['agt', 'questions'] }),
  })

  const trimmed = question.trim()
  const disabledByServer = ask.error instanceof ApiError && ask.error.status === 503
  const enabled = status.data?.enabled === true && !disabledByServer

  return (
    <>
      <Typography.Title level={4}>통합 AI질의</Typography.Title>
      <Flex vertical gap={12} style={{ maxWidth: 960 }}>
        <Typography.Text type="secondary">
          확정 수주, 수주 업로드 이력·오류, 품목·거래처를 조회해 답합니다. 질문은 하나씩 따로 처리되며 이전 질문 내용을 기억하지
          않습니다. 조회만 할 수 있고 데이터를 바꾸지 않습니다.
        </Typography.Text>
        {status.isError && <Alert type="error" showIcon title={errorMessage(status.error)} />}
        {status.data && !status.data.enabled && <DisabledNotice reason={status.data.reason} />}
        {disabledByServer && status.data?.enabled && <DisabledNotice reason={null} />}
        <Card size="small">
          <Flex vertical gap={8}>
            <Input.TextArea
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="예: 거래처 0071의 이번 달 수주 수량 합계는?"
              autoSize={{ minRows: 2, maxRows: 6 }}
              maxLength={QUESTION_MAX_CHARS}
              showCount
              disabled={!enabled || ask.isPending}
            />
            <Flex gap={8} wrap align="center">
              <Button
                type="primary"
                loading={ask.isPending}
                disabled={!enabled || trimmed.length === 0}
                onClick={() => ask.mutate(trimmed)}
              >
                질문하기
              </Button>
              {EXAMPLES.map((example) => (
                <Button key={example} size="small" disabled={!enabled || ask.isPending} onClick={() => setQuestion(example)}>
                  {example}
                </Button>
              ))}
            </Flex>
          </Flex>
        </Card>
        {ask.isPending && (
          <Card size="small">
            <Flex gap={8} align="center">
              <Spin />
              <Typography.Text>답변을 만드는 중입니다. 최대 1분 정도 걸릴 수 있습니다.</Typography.Text>
            </Flex>
          </Card>
        )}
        {ask.isError && !disabledByServer && <Alert type="error" showIcon title={errorMessage(ask.error)} />}
        {ask.data && !ask.isPending && (
          <Card size="small" title={`질문: ${ask.data.question}`}>
            <AgentAnswer question={ask.data} />
          </Card>
        )}
      </Flex>
    </>
  )
}
