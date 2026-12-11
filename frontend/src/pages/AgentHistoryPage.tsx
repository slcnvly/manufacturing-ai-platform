// AGT-05 사용자 질문이력(V0.5): 일반 사용자는 본인 질문만, admin은 "전체" 보기 가능(서버가 감사 로그에 남긴다).
// 실패·중단한 질문도 상태와 함께 보인다. 행을 펼치면 답변과 근거를 서버에서 다시 읽어 보여준다.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Alert, Segmented, Spin, Table, Tag } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { AgentQuestion, AgentQuestionSummary, Page } from '../api/types'
import { useMe } from '../auth/context'
import { AgentAnswer } from '../components/AgentAnswer'
import { DataSourceTag } from '../components/DataSourceTag'
import { PageTitle } from '../components/PageTitle'
import { QUESTION_STATUS } from '../components/agentLabels'

type Scope = 'mine' | 'all'

function QuestionDetail({ id }: { id: number }) {
  const detail = useQuery({
    queryKey: ['agt', 'questions', 'detail', id],
    queryFn: () => apiFetch<AgentQuestion>(`/agt/questions/${id}`),
  })
  if (detail.isPending) {
    return <Spin />
  }
  if (detail.isError) {
    return <Alert type="error" showIcon title={errorMessage(detail.error)} />
  }
  return <AgentAnswer question={detail.data} />
}

export function AgentHistoryPage() {
  const me = useMe()
  const isAdmin = me.role === 'admin'
  const [scope, setScope] = useState<Scope>('mine')
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(20)
  const query = { scope, page, page_size: pageSize }
  const history = useQuery({
    queryKey: ['agt', 'questions', query],
    queryFn: () => apiFetch<Page<AgentQuestionSummary>>('/agt/questions', { query }),
    placeholderData: keepPreviousData,
  })

  const columns: TableColumnsType<AgentQuestionSummary> = [
    { title: '질문 시각', dataIndex: 'asked_at', render: (v: string) => dayjs(v).format('YYYY-MM-DD HH:mm:ss') },
    ...(scope === 'all'
      ? [{ title: '사용자', key: 'user', render: (_: unknown, r: AgentQuestionSummary) => `${r.user_display_name} (${r.user_login_id})` }]
      : []),
    { title: '질문', dataIndex: 'question', ellipsis: true },
    {
      title: '상태',
      key: 'status',
      render: (_, r) => (
        <>
          <Tag color={QUESTION_STATUS[r.status].color}>{QUESTION_STATUS[r.status].text}</Tag>
          {r.needs_evidence_check && <Tag color="red">근거 확인 필요</Tag>}
        </>
      ),
    },
    { title: '소요 시간', dataIndex: 'duration_ms', render: (v: number | null) => (v === null ? '-' : `${(v / 1000).toFixed(1)}초`) },
    { title: '출처', dataIndex: 'data_source', render: (_, r) => <DataSourceTag source={r.data_source} /> },
  ]

  return (
    <>
      <PageTitle spaced />
      {isAdmin && (
        <Segmented<Scope>
          style={{ marginBottom: 12 }}
          value={scope}
          onChange={(value) => {
            setScope(value)
            setPage(1)
          }}
          options={[
            { label: '내 질문', value: 'mine' },
            { label: '전체 사용자(열람 기록이 남습니다)', value: 'all' },
          ]}
        />
      )}
      {history.isError && <Alert type="error" showIcon title={errorMessage(history.error)} />}
      <Table<AgentQuestionSummary>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={history.data?.items}
        loading={history.isFetching}
        scroll={{ x: 'max-content' }}
        expandable={{ expandedRowRender: (r) => <QuestionDetail id={r.id} /> }}
        locale={{ emptyText: '질문 이력이 없습니다. 통합 AI질의에서 질문해 보세요.' }}
        pagination={{
          current: page,
          pageSize,
          total: history.data?.total ?? 0,
          showSizeChanger: true,
          pageSizeOptions: [20, 50, 100],
          showTotal: (total) => `총 ${total}건`,
          onChange: (nextPage, nextSize) => {
            setPage(nextSize === pageSize ? nextPage : 1)
            setPageSize(nextSize)
          },
        }}
      />
    </>
  )
}
