// Agent 질문 입력과 답변 표시(통합 AI질의와 메뉴별 Agent 화면이 함께 쓴다).
// scope를 주면 서버가 그 화면의 도구 묶음만 쓴다. 질문은 하나씩 독립 처리된다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Flex, Input, Spin, Typography } from 'antd'
import { useState } from 'react'
import { ApiError, apiFetch, errorMessage } from '../api/client'
import type { AgentDisabledReason, AgentQuestion, AgentStatus } from '../api/types'
import { AgentAnswer } from './AgentAnswer'

const QUESTION_MAX_CHARS = 1000

const DISABLED_REASONS: Record<AgentDisabledReason, string> = {
  disabled: 'Agent 기능이 꺼져 있습니다(AGENT_ENABLED).',
  no_key: 'OpenAI API 키가 설정되지 않았습니다.',
  no_model: '사용할 모델이 설정되지 않았습니다.',
  environment: '현재 데이터 환경에서는 Agent를 사용할 수 없습니다.',
}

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

interface Props {
  examples: string[]
  placeholder: string
  // 메뉴별 Agent 화면의 코드(INB-05 등). 없으면 전체 도구
  scope?: string
  // 처음에 채워 둘 질문(다른 화면에서 넘어온 경우). 자동으로 보내지는 않는다
  initialQuestion?: string
}

export function AgentAsk({ examples, placeholder, scope, initialQuestion }: Props) {
  const queryClient = useQueryClient()
  const [question, setQuestion] = useState(initialQuestion ?? '')
  const status = useQuery({
    queryKey: ['agt', 'status'],
    queryFn: () => apiFetch<AgentStatus>('/agt/status'),
  })
  const ask = useMutation({
    mutationFn: (text: string) =>
      apiFetch<AgentQuestion>('/agt/questions', { method: 'POST', body: scope ? { question: text, scope } : { question: text } }),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['agt', 'questions'] }),
  })

  const trimmed = question.trim()
  const disabledByServer = ask.error instanceof ApiError && ask.error.status === 503
  const enabled = status.data?.enabled === true && !disabledByServer

  return (
    <Flex vertical gap={12}>
      {status.isError && <Alert type="error" showIcon title={errorMessage(status.error)} />}
      {status.data && !status.data.enabled && <DisabledNotice reason={status.data.reason} />}
      {disabledByServer && status.data?.enabled && <DisabledNotice reason={null} />}
      <Card size="small">
        <Flex vertical gap={8}>
          <Input.TextArea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={placeholder}
            autoSize={{ minRows: 2, maxRows: 6 }}
            maxLength={QUESTION_MAX_CHARS}
            showCount
            disabled={!enabled || ask.isPending}
          />
          <Flex gap={8} wrap align="center">
            <Button type="primary" loading={ask.isPending} disabled={!enabled || trimmed.length === 0} onClick={() => ask.mutate(trimmed)}>
              질문하기
            </Button>
            {examples.map((example) => (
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
  )
}
