// AGT-01·AGT-05 공통: Agent 답변, 상태, "근거 확인 필요", 데이터 종류 표시(실제 데이터일 때만), 근거(호출한 도구·조건·건수·근거 행) 펼치기.
import { Alert, Collapse, Descriptions, Flex, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { AgentQuestion, AgentToolCall } from '../api/types'
import { DataSourceTag } from './DataSourceTag'
import { QUESTION_STATUS } from './agentLabels'

const TOOL_LABELS: Record<string, string> = {
  search_sales_orders: '수주 조회',
  summarize_sales_orders: '수주 집계',
  list_import_batches: '업로드 배치 목록',
  get_import_batch_errors: '업로드 오류 요약',
  lookup_master: '기준정보 조회',
  search_documents: '문서 검색',
  search_claims: '클레임 조회',
  summarize_claims: '클레임 집계',
  trace_lot: '제품 LOT 추적',
  trace_material_lot: '자재 LOT 추적',
  list_delivery_risks: '납기 위험 조회',
  get_quote_breakdown: '견적 구성 조회',
  get_lead_time_kpis: '걸린 시간 KPI 조회',
  get_production_status: '생산현황 조회',
  get_quality_status: '품질현황 조회',
  get_equipment_status: '설비상태 조회',
  get_shipping_status: '출하현황 조회',
  list_estimates: '견적 목록 조회',
  get_order_status: '주문 한 건의 상태 조회',
}

const TOOL_STATUS: Record<string, { text: string; color: string }> = {
  ok: { text: '성공', color: 'green' },
  forbidden: { text: '권한 없음', color: 'red' },
  invalid_arguments: { text: '인자 오류(실행 안 함)', color: 'orange' },
  unknown_tool: { text: '없는 도구(실행 안 함)', color: 'orange' },
  limit_exceeded: { text: '한도 초과(실행 안 함)', color: 'orange' },
  error: { text: '조회 오류', color: 'red' },
}

const EVIDENCE_KINDS: Record<string, string> = {
  sales_order: '수주 라인 ID',
  import_batch: '업로드 배치 ID',
  import_row: '오류 행 번호',
  item: '품목 ID',
  customer: '거래처 ID',
  document: '문서 부분 ID',
  claim: '클레임',
  production_order: '작업지시',
  material_lot: '자재 LOT',
  quote_document: '견적번호',
}

const ARG_LABELS: Record<string, string> = {
  order_date_from: '수주일자 시작',
  order_date_to: '수주일자 끝',
  customer_code: '거래처코드',
  item_code: '품목코드',
  batch_id: '배치 ID',
  group_by: '묶음 기준',
  uploaded_date_from: '업로드일 시작',
  uploaded_date_to: '업로드일 끝',
  status: '상태',
  kind: '종류',
  query: '검색어',
  include_previous_month: '직전 월 포함',
  days: '최근 며칠',
  window_minutes: '최근 몇 분',
  date_from: '기간 시작',
  date_to: '기간 끝',
  number: '번호',
}

function conditions(args: Record<string, unknown> | null): string {
  if (args === null) {
    return '-'
  }
  const parts = Object.entries(args)
    .filter(([, value]) => value !== null && value !== '' && value !== false)
    .map(([key, value]) => (value === true ? (ARG_LABELS[key] ?? key) : `${ARG_LABELS[key] ?? key}: ${String(value)}`))
  return parts.length > 0 ? parts.join(', ') : '조건 없음(전체)'
}

function counts(call: AgentToolCall): string {
  if (call.result_count === null) {
    return '-'
  }
  const total = call.total_count !== null && call.total_count !== call.result_count ? ` / 전체 ${call.total_count}` : ''
  return `${call.result_count}${total}${call.truncated ? ' (일부만 조회)' : ''}`
}

function evidence(call: AgentToolCall): string {
  if (call.evidence === null) {
    return '-'
  }
  // 집계 도구는 행 번호 없이 어느 집계인지만 준다
  if (call.evidence.ids === undefined) {
    return `${TOOL_LABELS[call.tool_name] ?? call.tool_name} 결과(집계)`
  }
  const label = EVIDENCE_KINDS[call.evidence.kind] ?? call.evidence.kind
  const batch = typeof call.evidence.batch_id === 'number' ? `배치 #${call.evidence.batch_id} ` : ''
  const ids = call.evidence.ids.length > 0 ? call.evidence.ids.join(', ') : '없음'
  return `${batch}${label}: ${ids}`
}

const TOOL_COLUMNS: TableColumnsType<AgentToolCall> = [
  { title: '순서', dataIndex: 'seq', width: 56 },
  { title: '도구', dataIndex: 'tool_name', render: (name: string) => TOOL_LABELS[name] ?? name },
  {
    title: '결과',
    dataIndex: 'status',
    render: (status: string) => {
      const label = TOOL_STATUS[status] ?? { text: status, color: 'default' }
      return <Tag color={label.color}>{label.text}</Tag>
    },
  },
  { title: '적용한 조건', key: 'args', render: (_, call) => conditions(call.arguments) },
  { title: '건수', key: 'counts', render: (_, call) => counts(call) },
  { title: '근거 행(최대 20개)', key: 'evidence', render: (_, call) => evidence(call) },
]

// 모델이 강조로 쓴 **글자**를 별표 대신 굵은 글자로 보여 준다. 다른 꾸밈은 그대로 둔다
function withBold(answer: string) {
  return answer
    .split(/\*\*([^*\n]+)\*\*/)
    .map((part, index) => (index % 2 === 1 ? <strong key={index}>{part}</strong> : part))
}

export function AgentAnswer({ question }: { question: AgentQuestion }) {
  const status = QUESTION_STATUS[question.status]
  return (
    <Flex vertical gap={12}>
      <Flex gap={8} wrap align="center">
        <Tag color={status.color}>{status.text}</Tag>
        <DataSourceTag source={question.data_source} />
        {question.needs_evidence_check && <Tag color="red">근거 확인 필요</Tag>}
      </Flex>
      {question.status === 'completed' && (
        <Typography.Paragraph style={{ whiteSpace: 'pre-wrap', marginBottom: 0 }}>
          {withBold(question.answer ?? '')}
        </Typography.Paragraph>
      )}
      {question.status !== 'completed' && question.message && (
        <Alert type={question.status === 'failed' ? 'error' : 'warning'} showIcon title={question.message} />
      )}
      {question.needs_evidence_check && (
        <Alert
          type="warning"
          showIcon
          title="근거 확인 필요"
          description={`답변의 숫자 중 이번 조회 결과에 없는 값이 있습니다: ${question.unverified_numbers.join(', ')}. 아래 근거와 원본 화면(데이터조회)에서 확인해 주세요.`}
        />
      )}
      {question.document_sources.length > 0 && (
        <Flex vertical gap={4}>
          <Typography.Text strong>근거 문서</Typography.Text>
          {question.document_sources.map((source) => (
            <Typography.Text key={`${source.doc_no}-${source.revision}-${source.chunk_seq}`}>
              {source.doc_no} 개정 {source.revision} · {source.title} › {source.section || '(제목 없는 부분)'}
              {source.numbers.length > 0 && (
                <Typography.Text type="secondary"> — 답의 숫자 {source.numbers.join(', ')}이(가) 이 부분에 있습니다</Typography.Text>
              )}
            </Typography.Text>
          ))}
        </Flex>
      )}
      <Collapse
        size="small"
        items={[
          {
            key: 'evidence',
            label: `근거 (도구 호출 ${question.tool_calls.length}회)`,
            children: (
              <Flex vertical gap={8}>
                <Table<AgentToolCall>
                  rowKey="seq"
                  size="small"
                  pagination={false}
                  columns={TOOL_COLUMNS}
                  dataSource={question.tool_calls}
                  scroll={{ x: 'max-content' }}
                  locale={{ emptyText: '도구를 호출하지 않았습니다(조회 없이 답변).' }}
                />
                <Descriptions
                  size="small"
                  column={{ xs: 1, sm: 2, md: 4 }}
                  items={[
                    { key: 'model', label: '모델', children: question.model },
                    { key: 'requests', label: '모델 요청', children: `${question.usage.model_requests}회` },
                    {
                      key: 'tokens',
                      label: '토큰(입력/출력)',
                      children: `${question.usage.input_tokens} / ${question.usage.output_tokens}`,
                    },
                    { key: 'cost', label: '서버 계산 비용(USD)', children: question.usage.cost_usd ?? '-' },
                  ]}
                />
              </Flex>
            ),
          },
        ]}
      />
    </Flex>
  )
}
