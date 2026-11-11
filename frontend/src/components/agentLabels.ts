// AGT-01·AGT-05 질문 상태 표시 이름(백엔드 app/models.py AGENT_QUESTION_STATUSES와 같은 값)
import type { AgentQuestionStatus } from '../api/types'

export const QUESTION_STATUS: Record<AgentQuestionStatus, { text: string; color: string }> = {
  running: { text: '진행 중', color: 'processing' },
  completed: { text: '답변 완료', color: 'green' },
  failed: { text: '실패', color: 'red' },
  aborted: { text: '중단', color: 'orange' },
}
