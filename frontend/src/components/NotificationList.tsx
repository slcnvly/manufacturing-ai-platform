// 화면 안 알림 목록(내 역할이 받는 알림)과 읽음 표시. 알림 설정(ADM-03)과 알림 및 추천(AGT-04)이 함께 쓴다.
// withAgent를 켜면 알림마다 "Agent에게 설명 요청" 연결을 보여 준다(통합 AI질의에 질문을 채워 넘긴다).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Flex, Spin, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { Link } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import type { NotificationItem, NotificationPage } from '../api/types'

function explainLink(item: NotificationItem): string {
  const question = `다음 알림을 설명해 줘. 관련 자료를 조회해서 지금 상태를 알려줘: ${item.title}. ${item.body}`
  return `/agt-01?q=${encodeURIComponent(question.slice(0, 900))}`
}

export function NotificationList({ withAgent = false }: { withAgent?: boolean }) {
  const queryClient = useQueryClient()
  const list = useQuery({
    queryKey: ['notifications'],
    queryFn: () => apiFetch<NotificationPage>('/notifications'),
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['notifications'] })
  const read = useMutation({
    mutationFn: (id: number) => apiFetch<void>(`/notifications/${id}/read`, { method: 'POST' }),
    onSuccess: refresh,
  })
  const readAll = useMutation({
    mutationFn: () => apiFetch<void>('/notifications/read-all', { method: 'POST' }),
    onSuccess: refresh,
  })
  const data = list.data
  const columns: TableColumnsType<NotificationItem> = [
    { title: '', width: 70, render: (_, r) => (r.read ? <Tag>읽음</Tag> : <Tag color="blue">새 알림</Tag>) },
    { title: '종류', dataIndex: 'rule_name' },
    {
      title: '알림',
      render: (_, r) => (
        <Flex vertical>
          <Typography.Text strong={!r.read}>{r.title}</Typography.Text>
          <Typography.Text type="secondary">{r.body}</Typography.Text>
          {/* 단추는 글 아래에 둔다. 오른쪽 끝 열에 두면 글이 긴 줄에서 화면 밖으로 밀려 잘린다 */}
          <Flex gap={12} wrap align="center">
            {r.link_path && <Link to={r.link_path}>관련 화면</Link>}
            {withAgent && <Link to={explainLink(r)}>Agent에게 설명 요청</Link>}
            {!r.read && (
              <Button size="small" loading={read.isPending && read.variables === r.id} onClick={() => read.mutate(r.id)}>
                읽음
              </Button>
            )}
          </Flex>
        </Flex>
      ),
    },
    { title: '만든 시각', width: 140, render: (_, r) => new Date(r.created_at).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' }) },
  ]
  return (
    <Card
      size="small"
      title={data ? `내 알림 (읽지 않음 ${data.unread_count}건 / 전체 ${data.total}건)` : '내 알림'}
      extra={
        <Button size="small" disabled={!data || data.unread_count === 0} loading={readAll.isPending} onClick={() => readAll.mutate()}>
          모두 읽음
        </Button>
      }
    >
      {list.isPending && <Spin />}
      {list.isError && <Alert type="error" showIcon title={errorMessage(list.error)} />}
      {(read.isError || readAll.isError) && <Alert type="error" showIcon title={errorMessage(read.error ?? readAll.error)} />}
      {data && (
        <Table<NotificationItem>
          rowKey="id"
          size="small"
          dataSource={data.items}
          columns={columns}
          pagination={{ pageSize: 10, showSizeChanger: false }}
          scroll={{ x: 'max-content' }}
          locale={{ emptyText: '받은 알림이 없습니다.' }}
        />
      )}
    </Card>
  )
}
