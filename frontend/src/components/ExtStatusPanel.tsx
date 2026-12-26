// DSH-03 "라인 상태" 묶음(REQ-IOT): 바깥 상태 서버에서 읽은 라인별 상태와 알람 이력. 읽기 전용.
// 이 기능이 없는 회사(me.ext_status가 거짓)에서는 아무것도 그리지 않는다(null, 감싸는 요소도 없다).
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Col, Collapse, Descriptions, Flex, Row, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { apiFetch, errorMessage } from '../api/client'
import type {
  ExtLineState,
  ExtStatusAlarm,
  ExtStatusAlarmsPage,
  ExtStatusLine,
  ExtStatusLinesPage,
} from '../api/types'
import { useMe } from '../auth/context'
import { formatDuration, formatTime } from '../pages/equipmentFormat'

// 5초마다 다시 읽는다(수집 주기와 같다)
const EXT_REFRESH_MS = 5000

// 상태는 색만으로 구분하지 않고 항상 글자를 함께 보여 준다
const STATE_TAG: Record<ExtLineState, { color: string; label: string }> = {
  running: { color: 'green', label: '가동' },
  idle: { color: 'blue', label: '대기' },
  alarm: { color: 'red', label: '알람' },
  disconnected: { color: 'volcano', label: '통신 끊김' },
  unknown: { color: 'default', label: '확인 안 됨' },
}

const ALARM_COLUMNS: TableColumnsType<ExtStatusAlarm> = [
  { title: '라인', dataIndex: 'line_code' },
  {
    title: '알람',
    dataIndex: 'code_name',
    render: (_: string | null, row) => row.code_name ?? `${row.word} 비트 ${row.bit}`,
  },
  { title: '설명', dataIndex: 'description', render: (value: string | null) => value || '-' },
  { title: '시작', dataIndex: 'started_at', render: (value: string) => formatTime(value) },
  {
    title: '끝',
    dataIndex: 'ended_at',
    render: (value: string | null) => (value ? formatTime(value) : <Tag color="red">켜져 있음</Tag>),
  },
  { title: '길이', dataIndex: 'duration_seconds', render: (value: number) => formatDuration(value) },
]

function linked(value: string | null, link: string | null): string {
  if (value === null) return '-'
  return link === null ? value : `${value} (${link})`
}

function LineCard({ line }: { line: ExtStatusLine }) {
  const tag = STATE_TAG[line.status]
  const order = line.order_no === null ? null : [line.order_no, line.product_name].filter(Boolean).join(' · ')
  return (
    <Card
      size="small"
      data-testid={`ext-line-${line.line_code}`}
      title={
        <Flex gap={8} align="center">
          <span>{line.line_name ?? line.line_code}</span>
          <Tag color={tag.color}>{tag.label}</Tag>
        </Flex>
      }
    >
      <Descriptions
        size="small"
        column={2}
        items={[
          { key: 'file', label: '가공 중인 파일', children: line.file_name ?? '-', span: 2 },
          { key: 'length', label: '제품 길이', children: line.length_mm ?? '-' },
          { key: 'quantity', label: '제품 수량', children: line.quantity ?? '-' },
          { key: 'speed', label: '생산 속도', children: line.speed ?? '-' },
          { key: 'job', label: '작업지시서 번호', children: linked(line.job_no, order) },
          { key: 'coil', label: '코일 코드', children: linked(line.coil_code, line.material_lot_no) },
          { key: 'time', label: '수집 시각', children: formatTime(line.collected_at) },
        ]}
      />
    </Card>
  )
}

export function ExtStatusPanel() {
  const enabled = useMe().ext_status
  const lines = useQuery({
    queryKey: ['dsh', 'ext-status', 'lines'],
    queryFn: () => apiFetch<ExtStatusLinesPage>('/dsh/ext-status/lines'),
    refetchInterval: EXT_REFRESH_MS,
    enabled,
  })
  const alarms = useQuery({
    queryKey: ['dsh', 'ext-status', 'alarms'],
    queryFn: () => apiFetch<ExtStatusAlarmsPage>('/dsh/ext-status/alarms?limit=20'),
    refetchInterval: EXT_REFRESH_MS,
    enabled,
  })
  if (!enabled) {
    return null
  }
  // 연결 전에는 빈 라인 카드와 알람 표 대신 안내 한 줄만 보여 준다
  const connected = lines.data?.connected === true
  // 한 번도 신호가 없던 라인은 접어 둔다
  const seen = lines.data?.lines.filter((line) => line.collected_at !== null) ?? []
  const never = lines.data?.lines.filter((line) => line.collected_at === null) ?? []
  return (
    <Flex vertical gap={12} data-testid="ext-status-panel">
      <Typography.Title level={5} style={{ margin: 0 }}>
        라인 상태
      </Typography.Title>
      {lines.isError && (
        <Alert type="error" showIcon title="라인 상태를 불러오지 못했습니다." description={errorMessage(lines.error)} />
      )}
      {lines.data && !lines.data.connected && (
        <Alert
          type="info"
          showIcon
          data-testid="ext-status-not-connected"
          title="아직 연결되지 않음"
          description="설비와 연결되면 라인별 상태와 알람 이력이 여기에 나옵니다."
        />
      )}
      {connected && lines.data?.halted && (
        <Alert
          type="warning"
          showIcon
          title="라인 상태 수집이 멈춰 있습니다."
          description={lines.data.halt_reason ?? undefined}
        />
      )}
      {connected && lines.data && (
        <Row gutter={[12, 12]}>
          {seen.map((line) => (
            <Col key={line.line_code} xs={24} lg={12}>
              <LineCard line={line} />
            </Col>
          ))}
        </Row>
      )}
      {connected && never.length > 0 && (
        <Collapse
          size="small"
          data-testid="ext-lines-never"
          items={[
            {
              key: 'never',
              label: `아직 신호가 없는 라인 ${never.length}대`,
              children: (
                <Row gutter={[12, 12]}>
                  {never.map((line) => (
                    <Col key={line.line_code} xs={24} lg={12}>
                      <LineCard line={line} />
                    </Col>
                  ))}
                </Row>
              ),
            },
          ]}
        />
      )}
      {connected && alarms.data && (
        <Card size="small" title="알람 이력(최근 20건)">
          <Table
            rowKey="id"
            columns={ALARM_COLUMNS}
            dataSource={alarms.data.alarms}
            pagination={false}
            size="small"
            locale={{ emptyText: '기록된 알람이 없습니다.' }}
          />
        </Card>
      )}
    </Flex>
  )
}
