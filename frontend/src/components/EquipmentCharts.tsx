// 설비상태의 윗부분: 핵심 숫자, 한 줄 요약, 라인별 상태 띠, 생산속도 추이 (DSH-03).
// 상태 구간은 서버가 나눈다(backend/app/dsh_timeline.py). 상태는 색과 함께 늘 글자로 적고, 통신 끊김은 빗금이다.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { Alert, Card, Col, Collapse, Empty, Flex, Row, Spin, Table, Tag, Typography } from 'antd'
import type { ReactNode } from 'react'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { EquipmentCharts, EquipmentTimeline, TimelineState } from '../api/types'
import { REFRESH_MS, clock, formatDuration, formatTime, stripPieces } from '../pages/equipmentFormat'
import { STATE_COLORS } from './chartFormat'
import { ChartCard, KpiTiles, PickedTag, SummaryBar, TrendLine } from './charts'

const STATES: { key: TimelineState; name: string; tag: string }[] = [
  { key: 'RUN', name: '가동', tag: 'green' },
  { key: 'IDLE', name: '대기', tag: 'blue' },
  { key: 'STOP', name: '정지', tag: 'default' },
  { key: 'ALARM', name: '알람', tag: 'red' },
  { key: 'DISCONNECTED', name: '통신 끊김', tag: 'volcano' },
  { key: 'NO_RECORD', name: '기록 없음', tag: 'default' },
]
const TAG_COLOR = Object.fromEntries(STATES.map((s) => [s.key, s.tag]))

function seconds(from: string, to: string): number {
  return Math.round((Date.parse(to) - Date.parse(from)) / 1000)
}

interface Selection {
  code: string
  name: string
  // null = 그 라인의 모든 상태
  state: TimelineState | null
}

function Strip({ line, from, to, onPick }: { line: EquipmentTimeline; from: number; to: number; onPick: (s: Selection) => void }) {
  const width = to - from
  return (
    <div style={{ position: 'relative', height: 26, background: '#f5f5f5', borderRadius: 4, overflow: 'hidden' }}>
      {stripPieces(line.segments, width).map((s) => {
        const length = formatDuration(Math.round((s.end - s.start) / 1000))
        const many = s.count > 1 ? `, 이 사이 상태 기록 ${s.count}건` : ''
        const text = `${line.name} ${s.state_name} ${clock(s.start)}~${clock(s.end)} (${length}${many})`
        return (
          <button
            key={`${s.state}-${s.start}`}
            type="button"
            title={text}
            aria-label={text}
            onClick={() => onPick({ code: line.equipment_code, name: line.name, state: s.state })}
            style={{
              position: 'absolute',
              top: 0,
              bottom: 0,
              left: `${((s.start - from) * 100) / width}%`,
              width: `${((s.end - s.start) * 100) / width}%`,
              minWidth: 2,
              border: 0,
              padding: 0,
              background: STATE_COLORS[s.state],
              cursor: 'pointer',
            }}
          />
        )
      })}
    </div>
  )
}

function Legend({ lines }: { lines: EquipmentTimeline[] }) {
  // 값이 없는 시간은 설비에 따라 "통신 끊김"이거나 "기록 없음"이다. "기록 없음"은 띠에 있을 때만 적는다
  const used = new Set(lines.flatMap((l) => l.segments.map((s) => s.state)))
  const hidden: TimelineState | null = !used.has('NO_RECORD') ? 'NO_RECORD' : used.has('DISCONNECTED') ? null : 'DISCONNECTED'
  return (
    <Flex gap={16} wrap>
      {STATES.filter((s) => s.key !== hidden).map((s) => (
        <Flex key={s.key} gap={6} align="center">
          <span
            aria-hidden
            style={{ width: 14, height: 14, borderRadius: 2, background: STATE_COLORS[s.key], border: '1px solid #d9d9d9', display: 'inline-block' }}
          />
          <Typography.Text>{s.name}</Typography.Text>
        </Flex>
      ))}
    </Flex>
  )
}

function SegmentTable({ lines, selection, onClear }: { lines: EquipmentTimeline[]; selection: Selection | null; onClear: () => void }) {
  const rows = lines
    .filter((l) => selection === null || l.equipment_code === selection.code)
    .flatMap((l) => l.segments.map((s) => ({ ...s, key: `${l.equipment_code}-${s.started_at}`, name: l.name })))
    .filter((s) => selection === null || selection.state === null || s.state === selection.state)
    .sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at))
  const label =
    selection === null ? null : `${selection.name}${selection.state === null ? '' : ` ${STATES.find((s) => s.key === selection.state)?.name ?? ''}`}`
  return (
    <Card
      size="small"
      data-testid="picked-list"
      title={
        <Flex gap={12} align="center" wrap>
          <span>{`상태가 바뀐 기록 ${rows.length.toLocaleString()}건`}</span>
          <PickedTag label={label} onClear={onClear} />
        </Flex>
      }
    >
      <Table
        key={label ?? 'all'}
        rowKey="key"
        size="small"
        dataSource={rows}
        scroll={{ x: 'max-content' }}
        pagination={{ pageSize: 10, showSizeChanger: false, hideOnSinglePage: true }}
        locale={{ emptyText: '이 기간의 기록이 없습니다.' }}
        columns={[
          { title: '라인', dataIndex: 'name' },
          { title: '상태', render: (_, r) => <Tag color={TAG_COLOR[r.state]}>{r.state_name}</Tag> },
          { title: '시작', render: (_, r) => formatTime(r.started_at) },
          { title: '끝', render: (_, r) => formatTime(r.ended_at) },
          { title: '길이', render: (_, r) => formatDuration(seconds(r.started_at, r.ended_at)) },
        ]}
      />
    </Card>
  )
}

export function EquipmentChartsView({ windowMinutes, controls }: { windowMinutes: number; controls: ReactNode }) {
  const [selection, setSelection] = useState<Selection | null>(null)
  const query = useQuery({
    queryKey: ['dsh', 'equipment-charts', windowMinutes],
    queryFn: () => apiFetch<EquipmentCharts>('/dsh/equipment-charts', { query: { window_minutes: windowMinutes } }),
    refetchInterval: REFRESH_MS,
    placeholderData: keepPreviousData,
  })
  const data = query.data
  if (!data) return query.isError ? <Alert type="error" showIcon title={errorMessage(query.error)} /> : <Spin />
  const from = Date.parse(data.started_at)
  const to = Date.parse(data.ended_at)
  const none = data.lines.length === 0
  const withSpeed = data.lines.filter((l) => l.speeds.length > 0)
  const noRecord = data.lines.some((l) => l.segments.some((s) => s.state === 'NO_RECORD'))
  const speedCard = (
    <Card size="small" title="생산속도 추이">
      {withSpeed.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="자료 없음" />
      ) : (
        <Row gutter={[16, 16]}>
          {withSpeed.map((line) => (
            <Col key={line.equipment_code} xs={24} md={12} xl={8}>
              <Typography.Text strong>{line.name}</Typography.Text>
              <TrendLine
                rows={line.speeds}
                label={(p) => clock(p.at)}
                value={(p) => Number(p.speed)}
                name="생산속도"
                unit=""
                dots={false}
                height={170}
              />
            </Col>
          ))}
        </Row>
      )}
    </Card>
  )
  return (
    <Flex vertical gap={12}>
      <KpiTiles
        tiles={[
          { title: '가동 중', value: none ? null : data.running_count, suffix: `/ ${data.lines.length}대` },
          { title: '평균 가동률', value: data.availability_percent, suffix: '%' },
          { title: '알람', value: none ? null : data.alarm_count, suffix: '회' },
          { title: '통신 끊김', value: none ? null : data.disconnected_count, suffix: '대' },
        ]}
      />
      {/* 새로 고침이 실패하면 앞의 값이 남아 있으므로, 지금 값이 아니라는 것을 알린다 */}
      {query.isError && (
        <Alert type="warning" showIcon title={`새 값을 받지 못했습니다. 아래는 ${formatTime(data.ended_at)}에 받은 값입니다.`} />
      )}
      <SummaryBar summary={data.summary} question="지금 설비 상태를 알려 줘. 멈췄거나 알람이 난 라인이 있어?">
        {controls}
      </SummaryBar>
      <ChartCard
        title="라인별 상태(시간대별)"
        empty={none}
        hint={`띠를 누르면 그 라인의 같은 상태만 아래 기록에 나옵니다. ${noRecord ? '기록 없음' : '통신 끊김'}은 설비가 멈춘 것이 아니라 값을 받지 못한 시간입니다.`}
      >
        <Flex vertical gap={12} data-testid="state-strips">
          <Legend lines={data.lines} />
          {data.lines.map((line) => (
            <Row key={line.equipment_code} gutter={[12, 4]} align="middle">
              <Col xs={24} md={6} xl={4}>
                <Flex gap={8} align="center" justify="space-between" wrap>
                  <Typography.Link onClick={() => setSelection({ code: line.equipment_code, name: line.name, state: null })}>
                    {line.name}
                  </Typography.Link>
                  <Tag color={TAG_COLOR[line.state]} style={{ marginInlineEnd: 0 }}>
                    지금 {line.state_name}
                  </Tag>
                </Flex>
              </Col>
              <Col xs={24} md={18} xl={17}>
                <Strip line={line} from={from} to={to} onPick={setSelection} />
              </Col>
              <Col xs={24} xl={3}>
                <Typography.Text type="secondary">
                  가동률 {line.availability_percent === null ? '자료 없음' : `${line.availability_percent}%`}
                </Typography.Text>
              </Col>
            </Row>
          ))}
          <Row gutter={12}>
            <Col xs={0} md={6} xl={4} />
            <Col xs={24} md={18} xl={17}>
              <Flex justify="space-between">
                {[0, 0.25, 0.5, 0.75, 1].map((part) => (
                  <Typography.Text key={part} type="secondary" style={{ fontSize: 12 }}>
                    {clock(from + (to - from) * part)}
                  </Typography.Text>
                ))}
              </Flex>
            </Col>
          </Row>
        </Flex>
      </ChartCard>
      {withSpeed.length > 0 && speedCard}
      {!none && <SegmentTable lines={data.lines} selection={selection} onClear={() => setSelection(null)} />}
      {/* 자료가 없는 칸은 자료가 있는 칸 아래로 내린다 */}
      {withSpeed.length === 0 && speedCard}
      {data.never_connected.length > 0 && (
        <Collapse
          size="small"
          items={[
            {
              key: 'never',
              label: `아직 신호가 없는 라인 ${data.never_connected.length}대`,
              children: <Typography.Text>{data.never_connected.join(', ')}</Typography.Text>,
            },
          ]}
        />
      )}
    </Flex>
  )
}
