// QTE-02 현장의 부재 목록을 지금 방식과 Autodesk로 읽어 견준다. 정답은 최종 견적서의 부재 줄이다.
// 이 기능을 쓰지 않는 회사에서는 아무것도 보이지 않고, 연결되지 않았으면 "아직 연결되지 않음"이 보인다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Checkbox, Collapse, Flex, Table, Tag, Typography } from 'antd'
import { apiFetch, errorMessage } from '../api/client'
import type {
  AutodeskStatus,
  MemberCompareRow,
  MemberCompareSide,
  MethodScore,
  SiteAutodeskCompare,
  SiteAutodeskGroup,
  SiteAutodeskSummary,
  SiteCompareState,
} from '../api/types'
import { AUTODESK_KEY, RUN_STATUS, minutes, percent, runReason } from './autodeskLabels'
import { JOB_STATUS } from './CadAnalysisPage'

const STATE: Record<SiteCompareState, string> = {
  ready: '견줄 수 있음',
  no_quote: '최종 견적서 없음',
  no_drawing: '도면 없음',
  not_dwg: 'DWG가 아닌 도면이 있음',
  processing: '도면 처리 중',
  not_read: 'Autodesk로 읽지 않은 도면이 있음',
  rule_version: '부재 규칙 버전이 다름(도면을 다시 읽어야 함)',
}
const SHAPE: Record<string, string> = { square_tube: '각관', c_channel: 'C형강' }

const shown = (value: string) => Number(value).toLocaleString('ko-KR')

function side(value: MemberCompareSide | null) {
  if (!value) return '-'
  return (
    <Flex gap={6} align="center">
      <span>
        {value.name || '(이름 없음)'} · {shown(value.quantity)}개
      </span>
      {typeof value.matches === 'boolean' && (
        <Tag color={value.matches ? 'green' : 'red'}>{value.matches ? '맞음' : '수량 다름'}</Tag>
      )}
    </Flex>
  )
}

interface ScoreRow {
  key: string
  label: string
  whole: number
  current: MethodScore
  autodesk: MethodScore
}

function ScoreTable({ rows, testId }: { rows: ScoreRow[]; testId: string }) {
  const cells = (score: MethodScore, whole: number) => (
    <Flex vertical>
      <Typography.Text strong>{percent(score.matched, whole)}</Typography.Text>
      <Typography.Text type="secondary">두께를 빼고 보면 {percent(score.matched_any_thickness, whole)}</Typography.Text>
      <Typography.Text type="secondary">견적서에 없는 묶음 {percent(score.extra_groups, score.found_groups)}</Typography.Text>
      {score.unknown_lines > 0 && (
        <Typography.Text type="secondary">종류를 알 수 없어 뺀 줄 {score.unknown_lines}개</Typography.Text>
      )}
      {score.failed_drawings > 0 && <Typography.Text type="danger">읽지 못한 도면 {score.failed_drawings}개</Typography.Text>}
    </Flex>
  )
  return (
    <Table<ScoreRow>
      rowKey="key"
      size="small"
      pagination={false}
      data-testid={testId}
      scroll={{ x: 640 }}
      dataSource={rows}
      columns={[
        { title: '묶음', dataIndex: 'label' },
        { title: '견적서 부재 줄', dataIndex: 'whole', width: 130 },
        { title: '지금 방식이 맞힌 줄', key: 'current', render: (_, r) => cells(r.current, r.whole) },
        { title: 'Autodesk가 맞힌 줄', key: 'autodesk', render: (_, r) => cells(r.autodesk, r.whole) },
      ]}
    />
  )
}

function Summary() {
  const summary = useQuery({
    queryKey: [...AUTODESK_KEY, 'sites', 'summary'],
    queryFn: () => apiFetch<SiteAutodeskSummary>('/qte/site-autodesk/summary'),
  })
  const data = summary.data
  const row = (key: string, label: string, group: SiteAutodeskGroup): ScoreRow => ({
    key,
    label: `${label} · 현장 ${group.sites}곳`,
    whole: group.quote_lines,
    current: group.current,
    autodesk: group.autodesk,
  })
  return (
    <Card size="small" title="현장 전체 요약" loading={summary.isPending}>
      {summary.isError && <Alert type="error" showIcon title={errorMessage(summary.error)} />}
      {data && (
        <Flex vertical gap={12}>
          <ScoreTable
            testId="site-autodesk-summary"
            rows={[
              row('all', '전체', data.all),
              row('without', '도면에 길이·수량이 없는 현장을 뺀 결과', data.without_lacking),
            ]}
          />
          <Table<SiteAutodeskSummary['sites'][number]>
            rowKey="site_id"
            size="small"
            aria-label="견준 현장"
            scroll={{ x: 640 }}
            pagination={{ pageSize: 10, showSizeChanger: false, hideOnSinglePage: true }}
            dataSource={data.sites}
            locale={{ emptyText: 'Autodesk로 읽어 본 현장이 없습니다.' }}
            columns={[
              { title: '현장번호', dataIndex: 'site_no' },
              { title: '현장', dataIndex: 'name' },
              {
                title: '상태',
                key: 'state',
                render: (_, s) => (
                  <Flex gap={4} wrap>
                    <Tag color={s.state === 'ready' ? 'green' : 'default'}>{STATE[s.state]}</Tag>
                    {s.lacks_values && <Tag color="orange">도면에 길이·수량 없음</Tag>}
                  </Flex>
                ),
              },
              {
                title: '지금 방식',
                key: 'current',
                render: (_, s) => (s.current_matched === null ? '-' : percent(s.current_matched, s.quote_lines)),
              },
              {
                title: 'Autodesk',
                key: 'autodesk',
                render: (_, s) => (s.autodesk_matched === null ? '-' : percent(s.autodesk_matched, s.quote_lines)),
              },
            ]}
          />
        </Flex>
      )}
    </Card>
  )
}

function SiteCompare({ siteId, canWrite, status }: { siteId: number; canWrite: boolean; status: AutodeskStatus }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const key = [...AUTODESK_KEY, 'sites', siteId]
  const compare = useQuery({
    queryKey: key,
    queryFn: () => apiFetch<SiteAutodeskCompare>(`/qte/sites/${siteId}/autodesk`),
    refetchInterval: (query) =>
      query.state.data?.drawings.some(
        (d) => d.run?.status === 'queued' || d.run?.status === 'running' || d.job_status === 'queued' || d.job_status === 'running',
      )
        ? 3000
        : false,
  })
  const changed = (body: SiteAutodeskCompare) => {
    queryClient.setQueryData(key, body)
    void queryClient.invalidateQueries({ queryKey: [...AUTODESK_KEY, 'sites', 'summary'] })
    void queryClient.invalidateQueries({ queryKey: [...AUTODESK_KEY, 'status'] })
  }
  const read = useMutation({
    mutationFn: () => apiFetch<SiteAutodeskCompare>(`/qte/sites/${siteId}/autodesk`, { method: 'POST' }),
    onSuccess: (body) => {
      changed(body)
      message.success('이 현장의 도면을 Autodesk로 읽도록 대기열에 넣었습니다.')
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  const mark = useMutation({
    mutationFn: (lacks: boolean) =>
      apiFetch<SiteAutodeskCompare>(`/qte/sites/${siteId}/drawing-values`, { method: 'PUT', body: { lacks_values: lacks } }),
    onSuccess: changed,
    onError: (e) => message.error(errorMessage(e)),
  })
  const data = compare.data
  const busy = data?.drawings.some((d) => d.run?.status === 'queued' || d.run?.status === 'running') === true
  return (
    <Card
      size="small"
      title="이 현장의 부재 목록 비교"
      loading={compare.isPending}
      extra={
        canWrite &&
        status.connected && (
          <Button
            type="primary"
            loading={read.isPending}
            disabled={busy || !data?.drawings.some((d) => d.readable)}
            onClick={() => read.mutate()}
          >
            이 현장을 Autodesk로 읽기
          </Button>
        )
      }
    >
      {compare.isError && <Alert type="error" showIcon title={errorMessage(compare.error)} />}
      {data && (
        <Flex vertical gap={12}>
          {data.drawings.map((d) => (
            <Flex key={d.cad_file_id} gap={8} wrap align="center">
              <span>{d.file_name}</span>
              <Tag color={JOB_STATUS[d.job_status].color}>지금 방식: {JOB_STATUS[d.job_status].text}</Tag>
              {!d.readable && <Tag>DWG가 아니어서 Autodesk로 읽을 수 없음</Tag>}
              {d.run && <Tag color={RUN_STATUS[d.run.status].color}>Autodesk: {RUN_STATUS[d.run.status].text}</Tag>}
              {d.run?.reason && <span>{runReason(d.run.reason)}</span>}
              {d.run && (d.run.status === 'ok' || d.run.status === 'error') && !d.run.uploads_deleted && (
                <Typography.Text type="danger">
                  올린 도면을 지우지 못했습니다(24시간 안에 저장소에서 스스로 지워집니다)
                </Typography.Text>
              )}
            </Flex>
          ))}
          <Checkbox
            checked={data.lacks_values}
            disabled={!canWrite || mark.isPending}
            onChange={(e) => mark.mutate(e.target.checked)}
          >
            도면에 길이나 수량이 적혀 있지 않은 현장
          </Checkbox>
          {data.current && data.autodesk ? (
            <ScoreTable
              testId="site-autodesk-score"
              rows={[{ key: 'site', label: '이 현장', whole: data.quote_lines, current: data.current, autodesk: data.autodesk }]}
            />
          ) : (
            <Alert type="info" showIcon title={`아직 견줄 수 없습니다: ${STATE[data.state]}`} />
          )}
          <Table<MemberCompareRow>
            rowKey={(r) => [r.shape, r.height, r.width, r.thickness, r.length_mm, r.quote ? 'quote' : 'extra'].join('/')}
            size="small"
            aria-label="부재 목록 비교"
            scroll={{ x: 820 }}
            pagination={{ pageSize: 20, showSizeChanger: false, hideOnSinglePage: true }}
            dataSource={data.rows}
            locale={{ emptyText: '견줄 부재 줄이 없습니다.' }}
            columns={[
              {
                title: '규격',
                key: 'spec',
                render: (_, r) => `${SHAPE[r.shape] ?? r.shape} ${shown(r.height)}×${shown(r.width)}×${shown(r.thickness)}`,
              },
              { title: '길이(mm)', dataIndex: 'length_mm', align: 'right', render: shown },
              { title: '견적서(이름 · 수량)', key: 'quote', render: (_, r) => side(r.quote) },
              { title: '지금 방식(이름 · 수량)', key: 'current', render: (_, r) => side(r.current) },
              { title: 'Autodesk(이름 · 수량)', key: 'autodesk', render: (_, r) => side(r.autodesk) },
            ]}
          />
        </Flex>
      )}
    </Card>
  )
}

export function SiteAutodeskPanel({ siteId, canWrite }: { siteId: number | null; canWrite: boolean }) {
  const status = useQuery({
    queryKey: [...AUTODESK_KEY, 'status'],
    queryFn: () => apiFetch<AutodeskStatus>('/qte/autodesk/status'),
  })
  if (status.isError) return <Alert type="error" showIcon title={errorMessage(status.error)} />
  if (!status.data || status.data.reason === 'not_offered') return null
  // 부재 목록을 검토하는 화면이라 접어 두고, 펼칠 때 불러온다
  const body = (
    <Flex vertical gap={16}>
      {status.data.connected ? (
        <Typography.Text type="secondary">
          이번 달 처리 시간 {minutes(status.data.used_seconds)} 사용. {minutes(status.data.stop_seconds)}이 되면 멈춥니다(무료 한도{' '}
          {minutes(status.data.free_seconds)}).
        </Typography.Text>
      ) : (
        <Alert
          type="info"
          showIcon
          data-testid="autodesk-not-connected"
          title="아직 연결되지 않음"
          description="Autodesk 계정이 연결되면 같은 도면을 Autodesk로도 읽어 지금 방식과 견줄 수 있습니다."
        />
      )}
      {siteId !== null && <SiteCompare siteId={siteId} canWrite={canWrite} status={status.data} />}
      <Summary />
      <Typography.Text type="secondary">
        두 방식은 도면에서 글자·표·치수를 꺼내는 프로그램만 다르고, 부재로 해석하는 규칙과 정답(최종 견적서의 부재 줄)은 같습니다.
        규격(두께까지)·길이·수량이 모두 같아야 맞은 줄로 셉니다. 이름은 도면의 기호와 견적서의 품명이 달라서 함께 보여 주기만 합니다.
      </Typography.Text>
    </Flex>
  )
  return (
    <Collapse
      data-testid="site-autodesk"
      items={[{ key: 'compare', label: '도면 인식 비교 (지금 방식 · Autodesk)', children: body }]}
    />
  )
}
