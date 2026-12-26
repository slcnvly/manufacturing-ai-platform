// Agent 질문 입력과 답변 표시(통합 AI질의와 메뉴별 Agent 화면이 함께 쓴다).
// scope를 주면 서버가 그 화면의 도구 묶음만 쓴다. 질문은 하나씩 독립 처리된다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Flex, Input, Spin, Typography } from 'antd'
import { useEffect, useRef, useState } from 'react'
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

// 서버의 제한 시간이 지나도 응답이 없을 때 화면이 더 기다리는 시간(초)과, 늦다고 알리기 시작하는 시간(초)
const GRACE_SECONDS = 15
const SLOW_SECONDS = 20

// 화면이 그만 기다린 까닭. 서버의 답이 아니므로 ApiError와 구분한다
class StoppedWaiting extends Error {
  readonly byUser: boolean

  constructor(byUser: boolean) {
    super('stopped waiting')
    this.byUser = byUser
  }
}

function AskError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  if (error instanceof StoppedWaiting && error.byUser) {
    return <Alert type="info" showIcon title="기다리기를 멈췄습니다. 질문은 그대로 남아 있습니다." />
  }
  const slow = error instanceof StoppedWaiting
  // 연결이 끊겼거나, 앞단이 서버의 답을 받지 못했다(502·504)
  const offline = !slow && (!(error instanceof ApiError) || error.status === 502 || error.status === 504)
  return (
    <Alert
      type="error"
      showIcon
      data-testid="agent-error"
      title={slow ? '제한 시간 안에 답을 받지 못했습니다.' : errorMessage(error)}
      description={
        slow || offline
          ? '인터넷 연결을 확인하고 잠시 뒤 다시 물어 주세요. 다른 메뉴의 숫자와 그래프는 AI 없이도 볼 수 있습니다.'
          : undefined
      }
      action={<Button onClick={onRetry}>다시 묻기</Button>}
    />
  )
}

function Waiting({ onStop }: { onStop: () => void }) {
  const [waited, setWaited] = useState(0)
  useEffect(() => {
    const timer = setInterval(() => setWaited((n) => n + 1), 1000)
    return () => clearInterval(timer)
  }, [])
  return (
    <Card size="small" data-testid="agent-waiting">
      <Flex gap={12} align="center" wrap>
        <Spin />
        <Typography.Text>
          {waited < SLOW_SECONDS
            ? '답변을 만드는 중입니다. 최대 1분 정도 걸릴 수 있습니다.'
            : `평소보다 오래 걸리고 있습니다(${waited}초). 조금 더 기다리거나 멈출 수 있습니다.`}
        </Typography.Text>
        <Button size="small" onClick={onStop}>
          그만 기다리기
        </Button>
      </Flex>
    </Card>
  )
}

interface Props {
  // 추천 질문. 없으면 서버가 회사 설정에서 보내는 것을 쓴다
  examples?: string[]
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
  const waiting = useRef<AbortController | null>(null)
  const ask = useMutation({
    mutationFn: async (text: string) => {
      const controller = new AbortController()
      waiting.current = controller
      const limit = ((status.data?.timeout_seconds ?? 60) + GRACE_SECONDS) * 1000
      const timer = setTimeout(() => controller.abort(new StoppedWaiting(false)), limit)
      try {
        return await apiFetch<AgentQuestion>('/agt/questions', {
          method: 'POST',
          body: scope ? { question: text, scope } : { question: text },
          signal: controller.signal,
        })
      } catch (error) {
        throw controller.signal.aborted ? controller.signal.reason : error
      } finally {
        clearTimeout(timer)
      }
    },
    // 인터넷이 끊겨 있어도 멈춰 있지 않고 바로 실패를 알린다
    networkMode: 'always',
    // 기록 목록을 다시 읽는 일은 기다리지 않는다(연결이 끊기면 답변 칸이 계속 "만드는 중"으로 남는다)
    onSettled: () => void queryClient.invalidateQueries({ queryKey: ['agt', 'questions'] }),
  })
  const shownExamples = examples ?? status.data?.examples ?? []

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
            {shownExamples.map((example) => (
              <Button
                key={example}
                size="small"
                style={{ whiteSpace: 'normal', height: 'auto', textAlign: 'left' }}
                disabled={!enabled || ask.isPending}
                onClick={() => setQuestion(example)}
              >
                {example}
              </Button>
            ))}
          </Flex>
        </Flex>
      </Card>
      {ask.isPending && <Waiting onStop={() => waiting.current?.abort(new StoppedWaiting(true))} />}
      {ask.isError && !disabledByServer && <AskError error={ask.error} onRetry={() => ask.mutate(ask.variables)} />}
      {ask.data && !ask.isPending && (
        <Card size="small" title={`질문: ${ask.data.question}`}>
          <AgentAnswer question={ask.data} />
        </Card>
      )}
    </Flex>
  )
}
