// QTE-02 "Autodesk 비교" 탭: 지금 방식(규칙)과 Autodesk가 읽은 값을 항목별로 나란히 본다. 읽기 전용.
// Autodesk가 연결되지 않은 환경에서는 "아직 연결되지 않음"만 보이고, 전에 읽어 둔 값은 그대로 보인다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Flex, Table, Tag, Typography } from 'antd'
import dayjs from 'dayjs'
import type { ReactNode } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { AutodeskCompare, AutodeskRow, AutodeskStatus, AutodeskSummary, AutodeskSummaryRow } from '../api/types'

const KEY = ['qte', 'autodesk'] as const

const MATCH: Record<string, { text: string; color: string }> = {
  agree: { text: '같음', color: 'green' },
  differ: { text: '다름', color: 'red' },
  current_only: { text: '지금 방식만 찾음', color: 'orange' },
  autodesk_only: { text: 'Autodesk만 찾음', color: 'blue' },
  none: { text: '둘 다 없음', color: 'default' },
}
const RUN_STATUS: Record<string, { text: string; color: string }> = {
  queued: { text: '기다리는 중', color: 'default' },
  running: { text: '읽는 중', color: 'processing' },
  ok: { text: '읽음', color: 'green' },
  error: { text: '실패', color: 'red' },
  skipped: { text: '읽지 않음', color: 'orange' },
}
const REASON: Record<string, string> = {
  quota: '이번 달에 쓸 수 있는 무료 처리 시간을 다 썼습니다',
  auth: '키가 맞지 않습니다',
  rate_limited: 'Autodesk가 요청이 많다며 거절했습니다',
  timeout: '정해진 시간 안에 끝나지 않았습니다',
  stale: '처리 도중에 멈췄습니다',
  connect: 'Autodesk 서버에 닿지 않았습니다',
}

function minutes(seconds: string): string {
  return `${Math.round(Number(seconds) / 60)}분`
}

function percent(part: number, whole: number): string {
  return whole === 0 ? '-' : `${part} / ${whole} (${Math.round((part / whole) * 100)}%)`
}

function Summary() {
  const summary = useQuery({
    queryKey: [...KEY, 'summary'],
    queryFn: () => apiFetch<AutodeskSummary>('/qte/autodesk/summary'),
  })
  const data = summary.data
  return (
    <Card size="small" title="전체 요약" loading={summary.isPending}>
      {summary.isError && <Alert type="error" showIcon title={errorMessage(summary.error)} />}
      {data && (
        <Table<AutodeskSummaryRow>
          rowKey="name"
          size="small"
          pagination={false}
          dataSource={data.rows}
          title={() => `Autodesk로 읽어 본 도면 ${data.files}개, 그중 읽기에 성공한 도면 ${data.succeeded}개`}
          columns={[
            { title: '항목', dataIndex: 'label' },
            { title: '지금 방식이 찾음', key: 'current', render: (_, r) => percent(r.current_found, data.files) },
            { title: 'Autodesk가 찾음', key: 'autodesk', render: (_, r) => percent(r.autodesk_found, data.files) },
            { title: '둘 다 찾은 것 중 같음', key: 'agree', render: (_, r) => percent(r.agree, r.both_found) },
          ]}
        />
      )}
    </Card>
  )
}

export function AutodeskCompareTab({ fileId, canWrite, preview }: { fileId: number; canWrite: boolean; preview: ReactNode }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const status = useQuery({ queryKey: [...KEY, 'status'], queryFn: () => apiFetch<AutodeskStatus>('/qte/autodesk/status') })
  const compare = useQuery({
    queryKey: [...KEY, 'file', fileId],
    queryFn: () => apiFetch<AutodeskCompare>(`/qte/cad-files/${fileId}/autodesk`),
    refetchInterval: (query) => {
      const run = query.state.data?.run?.status
      return run === 'queued' || run === 'running' ? 3000 : false
    },
  })
  const read = useMutation({
    mutationFn: () => apiFetch<AutodeskCompare>(`/qte/cad-files/${fileId}/autodesk`, { method: 'POST' }),
    onSuccess: (body) => {
      queryClient.setQueryData([...KEY, 'file', fileId], body)
      message.success('Autodesk로 읽도록 대기열에 넣었습니다.')
      void queryClient.invalidateQueries({ queryKey: [...KEY, 'summary'] })
      void queryClient.invalidateQueries({ queryKey: [...KEY, 'status'] })
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  const data = compare.data
  const run = data?.run ?? null
  const connected = status.data?.connected === true
  const busy = run?.status === 'queued' || run?.status === 'running'

  return (
    <Flex vertical gap={16}>
      {status.isError && <Alert type="error" showIcon title={errorMessage(status.error)} />}
      {status.data && !connected && (
        <Alert
          type="info"
          showIcon
          data-testid="autodesk-not-connected"
          title="아직 연결되지 않음"
          description="Autodesk 계정이 연결되면 같은 도면을 Autodesk로도 읽어 지금 방식과 견줄 수 있습니다."
        />
      )}
      {status.data && connected && (
        <Typography.Text type="secondary">
          이번 달 처리 시간 {minutes(status.data.used_seconds)} 사용. {minutes(status.data.stop_seconds)}이 되면 멈춥니다(무료 한도{' '}
          {minutes(status.data.free_seconds)}).
        </Typography.Text>
      )}
      {compare.isError && <Alert type="error" showIcon title={errorMessage(compare.error)} />}
      <Flex gap={16} wrap align="flex-start">
        <Card size="small" title="미리보기" style={{ flex: '1 1 420px', minWidth: 320 }}>
          {preview}
        </Card>
        <Card
          size="small"
          title="항목별 두 값"
          loading={compare.isPending}
          style={{ flex: '2 1 560px', minWidth: 320 }}
          extra={
            canWrite &&
            connected && (
              <Button
                type="primary"
                disabled={busy || data?.readable !== true}
                loading={read.isPending}
                onClick={() => read.mutate()}
              >
                Autodesk로 읽기
              </Button>
            )
          }
        >
          {data && !data.readable && <Alert type="info" showIcon title="DWG 도면만 Autodesk로 읽을 수 있습니다." />}
          {run && (
            <Flex gap={8} wrap align="center" style={{ marginBottom: 8 }}>
              <Tag color={RUN_STATUS[run.status].color}>{RUN_STATUS[run.status].text}</Tag>
              {run.reason && <span>{REASON[run.reason] ?? `읽지 못했습니다(${run.reason})`}</span>}
              {run.finished_at && <Typography.Text type="secondary">{dayjs(run.finished_at).format('YYYY-MM-DD HH:mm')}</Typography.Text>}
              {(run.status === 'ok' || run.status === 'error') && (
                <Typography.Text type={run.uploads_deleted ? 'secondary' : 'danger'}>
                  {run.uploads_deleted ? '올린 도면을 지웠습니다' : '올린 도면을 지우지 못했습니다(24시간 안에 저장소에서 스스로 지워집니다)'}
                </Typography.Text>
              )}
            </Flex>
          )}
          <Table<AutodeskRow>
            rowKey="name"
            size="small"
            pagination={false}
            dataSource={data?.rows}
            columns={[
              { title: '항목', key: 'label', render: (_, r) => (r.unit ? `${r.label} (${r.unit})` : r.label) },
              { title: '지금 방식', key: 'current', render: (_, r) => r.current_value ?? '-' },
              { title: 'Autodesk', key: 'autodesk', render: (_, r) => r.autodesk_value ?? '-' },
              {
                title: '견준 결과',
                key: 'match',
                render: (_, r) => (r.match === null ? '-' : <Tag color={MATCH[r.match].color}>{MATCH[r.match].text}</Tag>),
              },
            ]}
          />
        </Card>
      </Flex>
      <Summary />
      <Typography.Text type="secondary">
        두 방식은 원본 도면을 여는 프로그램만 다르고, 값을 고르는 규칙은 같습니다. 같은 값이라고 해서 맞는 값이라는 뜻은 아닙니다. 유무
        항목은 도면에 낱말이 없으면 N으로 읽으므로 늘 찾은 것으로 셉니다.
      </Typography.Text>
    </Flex>
  )
}
