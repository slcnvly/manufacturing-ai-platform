// ADM-02 로그 관리: 감사 로그 조회(기간·사용자·action 필터, 서버 페이지네이션). 조회 전용.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Alert, DatePicker, Descriptions, Select, Space, Table, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useState } from 'react'
import { accountName } from '../api/account'
import { apiFetch, errorMessage } from '../api/client'
import type { AuditLog, AuditLogPage, UserRow } from '../api/types'
import { PageTitle } from '../components/PageTitle'
import { AUDIT_ACTION_LABELS, auditActionLabel, auditTargetLabel } from './auditActions'

type DateRange = [Dayjs | null, Dayjs | null] | null

interface Filters {
  range: DateRange
  actorUserId: number | undefined
  action: string | undefined
}

const DEFAULT_PAGE_SIZE = 20

function formatJson(value: Record<string, unknown> | null): string {
  return value === null ? '-' : JSON.stringify(value, null, 2)
}

export function AuditLogsPage() {
  const [filters, setFilters] = useState<Filters>({ range: null, actorUserId: undefined, action: undefined })
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE)

  const updateFilters = (next: Partial<Filters>) => {
    setFilters((prev) => ({ ...prev, ...next }))
    setPage(1)
  }

  // 기간은 선택한 시작일 0시 이상, 종료일 다음 날 0시 미만(브라우저 시간대 기준)
  const from = filters.range?.[0]?.startOf('day').toISOString()
  const to = filters.range?.[1]?.add(1, 'day').startOf('day').toISOString()
  const query = { from, to, actor_user_id: filters.actorUserId, action: filters.action, page, page_size: pageSize }

  const logs = useQuery({
    queryKey: ['admin', 'audit-logs', query],
    queryFn: () => apiFetch<AuditLogPage>('/admin/audit-logs', { query }),
    placeholderData: keepPreviousData,
  })
  const users = useQuery({ queryKey: ['admin', 'users'], queryFn: () => apiFetch<UserRow[]>('/admin/users') })

  const columns: TableColumnsType<AuditLog> = [
    {
      title: '시각',
      dataIndex: 'occurred_at',
      width: 170,
      render: (value: string) => dayjs(value).format('YYYY-MM-DD HH:mm:ss'),
    },
    {
      title: '사용자',
      dataIndex: 'actor_login_id',
      render: (value: string | null) => (value ? accountName(value) : <Typography.Text type="secondary">(없음)</Typography.Text>),
    },
    { title: '동작', dataIndex: 'action', render: (value: string) => auditActionLabel(value) },
    {
      title: '대상',
      key: 'target',
      render: (_, log) => auditTargetLabel(log.target_type, log.target_id),
    },
    { title: 'IP', dataIndex: 'client_ip', render: (value: string | null) => value ?? '-' },
  ]

  return (
    <>
      <PageTitle spaced />
      <Space wrap style={{ marginBottom: 16 }}>
        <DatePicker.RangePicker value={filters.range} onChange={(range) => updateFilters({ range })} />
        <Select
          allowClear
          placeholder="사용자"
          style={{ width: 200 }}
          value={filters.actorUserId}
          onChange={(actorUserId?: number) => updateFilters({ actorUserId })}
          options={(users.data ?? []).map((u) => ({ value: u.id, label: `${u.display_name} (${accountName(u.login_id)})` }))}
          showSearch={{ optionFilterProp: 'label' }}
        />
        <Select
          allowClear
          placeholder="동작"
          style={{ width: 200 }}
          value={filters.action}
          onChange={(action?: string) => updateFilters({ action })}
          options={Object.keys(AUDIT_ACTION_LABELS).map((value) => ({ value, label: auditActionLabel(value) }))}
        />
      </Space>
      {logs.isError && <Alert type="error" showIcon title={errorMessage(logs.error)} />}
      <Table<AuditLog>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={logs.data?.items}
        loading={logs.isFetching}
        pagination={{
          current: page,
          pageSize,
          total: logs.data?.total ?? 0,
          showSizeChanger: true,
          pageSizeOptions: [20, 50, 100],
          showTotal: (total) => `총 ${total}건`,
          onChange: (nextPage, nextSize) => {
            setPage(nextSize === pageSize ? nextPage : 1)
            setPageSize(nextSize)
          },
        }}
        expandable={{
          expandedRowRender: (log) => (
            <Descriptions
              size="small"
              column={1}
              bordered
              items={[
                { key: 'before', label: '변경 전', children: <pre style={{ margin: 0 }}>{formatJson(log.before)}</pre> },
                { key: 'after', label: '변경 후', children: <pre style={{ margin: 0 }}>{formatJson(log.after)}</pre> },
                { key: 'request', label: '요청 ID', children: log.request_id },
                // 표에는 우리말 이름만 보인다. 기록에 남은 코드는 펼쳤을 때만 보여 준다(문의·추적용)
                { key: 'code', label: '기록 코드', children: `${log.action} · ${log.target_type}` },
              ]}
            />
          ),
        }}
      />
    </>
  )
}
