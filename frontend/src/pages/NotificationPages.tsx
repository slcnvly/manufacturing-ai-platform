// ADM-03 알림 설정(규칙의 켜기·끄기와 받는 역할, 관리자) + 내 알림 목록.
// AGT-04 알림 및 추천(내 알림 목록 + Agent에게 설명 요청 연결).
// 알림은 화면 안에만 보인다. 메일·메신저로 보내는 기능은 없다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Card, Flex, Select, Spin, Switch, Table, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { apiFetch, errorMessage } from '../api/client'
import type { NotificationRule, NotificationRuleList } from '../api/types'
import { useMe } from '../auth/context'
import { HelpNote } from '../components/HelpNote'
import { NotificationList } from '../components/NotificationList'
import { PageTitle } from '../components/PageTitle'

export function NotificationSettingsPage() {
  const me = useMe()
  const canWrite = me.permissions.ADM === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const rules = useQuery({
    queryKey: ['adm', 'notification-rules'],
    queryFn: () => apiFetch<NotificationRuleList>('/adm/notification-rules'),
  })
  const update = useMutation({
    mutationFn: (change: { code: string; body: { enabled?: boolean; roles?: string[] } }) =>
      apiFetch<NotificationRule>(`/adm/notification-rules/${change.code}`, { method: 'PATCH', body: change.body }),
    onSuccess: (rule) => {
      message.success(`저장했습니다. ${rule.name}`)
      void queryClient.invalidateQueries({ queryKey: ['adm', 'notification-rules'] })
    },
    onError: (error) => message.error(errorMessage(error)),
  })
  const data = rules.data
  const columns: TableColumnsType<NotificationRule> = [
    { title: '알림 규칙', dataIndex: 'name' },
    // 세로 패드에서도 켜고 끄는 칸이 보이게 긴 설명은 줄을 바꾼다
    {
      title: '언제 알리나',
      dataIndex: 'description',
      render: (text: string) => <div style={{ width: 'clamp(200px, 26vw, 520px)', whiteSpace: 'normal', wordBreak: 'keep-all' }}>{text}</div>,
    },
    {
      title: '사용',
      render: (_, r) => (
        <Switch
          checked={r.enabled}
          disabled={!canWrite || update.isPending}
          checkedChildren="켜짐"
          unCheckedChildren="꺼짐"
          aria-label={`${r.name} 사용`}
          onChange={(enabled) => update.mutate({ code: r.code, body: { enabled } })}
        />
      ),
    },
    {
      title: '받는 역할',
      render: (_, r) => (
        <Select
          mode="multiple"
          style={{ minWidth: 260 }}
          value={r.roles}
          disabled={!canWrite || update.isPending}
          options={(data?.role_options ?? []).map((o) => ({ value: o.value, label: o.label }))}
          onChange={(roles: string[]) => update.mutate({ code: r.code, body: { roles } })}
          placeholder="받는 역할 없음"
        />
      ),
    },
  ]
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <HelpNote>
        [가정] 알림은 화면 안에서만 보입니다(메일·메신저로 보내지 않습니다). 알림 목록을 열 때 규칙을 점검해 새 알림을 만들고, 같은 일은 한
        번만 알립니다. 규칙을 끄거나 받는 역할을 바꿔도 이미 만든 알림은 그대로입니다.
      </HelpNote>
      {rules.isPending && <Spin />}
      {rules.isError && <Alert type="error" showIcon title={errorMessage(rules.error)} />}
      {data && (
        <Card size="small" title="알림 규칙">
          <Table<NotificationRule> rowKey="code" size="small" pagination={false} dataSource={data.rules} columns={columns} scroll={{ x: 'max-content' }} />
        </Card>
      )}
      <NotificationList />
    </Flex>
  )
}

export function NotificationInboxPage() {
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <Typography.Text type="secondary">
        내 역할이 받는 알림입니다(납기 위험, 검사 불합격, 설비 수신 끊김, 클레임 등록, 출하가 막힌 건). "Agent에게 설명 요청"을 누르면 통합
        AI질의 화면에 질문이 채워집니다(보내기는 직접 누릅니다. 질문마다 비용이 듭니다). 개선 조건을 스스로 추천하는 기능은 없습니다.
      </Typography.Text>
      <NotificationList withAgent />
    </Flex>
  )
}
