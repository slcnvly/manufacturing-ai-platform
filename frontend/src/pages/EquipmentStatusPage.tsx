// DSH-03 설비상태 모니터링(KD-IOT-01): 설비별 가동상태, 가동률, 마지막 수신 시각, 수신 끊김 경고.
// 읽기 전용. 계산은 서버가 한다(설비 시각 순서, 가정은 backend/app/iot/monitoring.py).
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Col, Empty, Flex, Row, Segmented, Spin, Statistic, Tag, Typography } from 'antd'
import { apiFetch, errorMessage } from '../api/client'
import type { EquipmentState, EquipmentStatus, EquipmentStatusPage as PageData } from '../api/types'
import { EquipmentChartsView } from '../components/EquipmentCharts'
import { ExtStatusPanel } from '../components/ExtStatusPanel'
import { HelpNote } from '../components/HelpNote'
import { PageTitle } from '../components/PageTitle'
import { StateTag } from './equipmentCommon'
import { REFRESH_MS, formatDuration, formatTime } from './equipmentFormat'

const WINDOWS = [
  { label: '최근 10분', value: 10 },
  { label: '최근 1시간', value: 60 },
  { label: '최근 8시간', value: 480 },
  { label: '최근 24시간', value: 1440 },
]
const STATE_ORDER: { key: EquipmentState; label: string; color: string }[] = [
  { key: 'RUN', label: '가동', color: '#389e0d' },
  { key: 'IDLE', label: '대기', color: '#4f93e0' },
  { key: 'STOP', label: '정지', color: '#8c8c8c' },
  { key: 'ALARM', label: '알람', color: '#cf1322' },
]

// 상태별 시간 비율 막대. 색과 함께 아래에 글자로 시간을 적는다.
function StateBar({ status }: { status: EquipmentStatus }) {
  const total = status.observed_seconds
  if (total === 0) {
    return <Typography.Text type="secondary">이 기간에 받은 데이터가 없습니다.</Typography.Text>
  }
  return (
    <div>
      <div
        role="img"
        aria-label="상태별 시간 비율"
        style={{ display: 'flex', height: 14, borderRadius: 4, overflow: 'hidden', gap: 2 }}
      >
        {STATE_ORDER.filter((s) => status.state_seconds[s.key] > 0).map((s) => (
          <div
            key={s.key}
            title={`${s.label} ${formatDuration(status.state_seconds[s.key])}`}
            style={{ flex: status.state_seconds[s.key], background: s.color }}
          />
        ))}
      </div>
      <Flex gap={12} wrap style={{ marginTop: 6 }}>
        {STATE_ORDER.map((s) => (
          <Typography.Text key={s.key} type="secondary" style={{ fontSize: 12 }}>
            <span
              aria-hidden
              style={{ display: 'inline-block', width: 8, height: 8, background: s.color, marginRight: 4 }}
            />
            {s.label} {formatDuration(status.state_seconds[s.key])}
          </Typography.Text>
        ))}
      </Flex>
    </div>
  )
}

function EquipmentCard({ status, staleAfter }: { status: EquipmentStatus; staleAfter: number }) {
  return (
    <Card
      data-testid={`equipment-${status.equipment_code}`}
      title={
        <Flex gap={8} align="center">
          <span>{status.equipment_code}</span>
          {status.equipment_name !== null && <span style={{ fontWeight: 400 }}>{status.equipment_name}</span>}
          <StateTag state={status.state} label={status.state_label} />
          {status.stale && <Tag color="volcano">수신 끊김</Tag>}
        </Flex>
      }
    >
      {status.stale && (
        <Alert
          type="error"
          showIcon
          style={{ marginBottom: 12 }}
          title={`${formatDuration(status.seconds_since_received)} 동안 데이터를 받지 못했습니다.`}
          description={`마지막 수신 뒤 ${staleAfter}초가 지나면 경고합니다. 위의 가동상태는 마지막으로 받은 값입니다.`}
        />
      )}
      <Row gutter={[16, 16]}>
        <Col xs={12} md={6}>
          <Statistic
            title="가동률"
            value={status.availability_percent ?? '-'}
            suffix={status.availability_percent === null ? undefined : '%'}
          />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="알람 횟수" value={status.alarm_count} suffix="회" />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="현재 작업 생산 수량" value={status.produced_count} suffix="개" />
        </Col>
        <Col xs={12} md={6}>
          <Statistic title="현재 작업" value={status.job_no ?? '-'} styles={{ content: { fontSize: 16 } }} />
        </Col>
      </Row>
      {status.signals.length > 0 && (
        // 가장 최근 측정값(측정값을 읽는 설비만). 신호의 말은 회사 프로필에서 온다
        <Flex gap={8} wrap style={{ marginTop: 16 }} data-testid={`signals-${status.equipment_code}`}>
          {status.signals.map((signal) => (
            <Tag key={signal.key}>
              {signal.label} {signal.value}
            </Tag>
          ))}
        </Flex>
      )}
      <div style={{ marginTop: 16 }}>
        <StateBar status={status} />
      </div>
      <Typography.Paragraph type="secondary" style={{ marginTop: 12, marginBottom: 0, fontSize: 12 }}>
        마지막 수신 {formatTime(status.last_received_at)} · 설비 시각 {formatTime(status.equipment_time)}
        {status.no_data_seconds > 0 && ` · 수신 없음 ${formatDuration(status.no_data_seconds)}(가동률 계산에서 제외)`}
      </Typography.Paragraph>
    </Card>
  )
}

export function EquipmentStatusPage() {
  const [windowMinutes, setWindowMinutes] = useState(480)
  const query = useQuery({
    queryKey: ['dsh', 'equipment-status', windowMinutes],
    queryFn: () => apiFetch<PageData>(`/dsh/equipment-status?window_minutes=${windowMinutes}`),
    refetchInterval: REFRESH_MS,
  })
  if (query.isPending) {
    return <Spin />
  }
  if (query.isError) {
    return <Alert type="error" showIcon title="설비 상태를 불러오지 못했습니다." description={errorMessage(query.error)} />
  }
  const page = query.data
  return (
    <Flex vertical gap={16}>
      <PageTitle />
      <Flex gap={12} align="center" wrap>
        <HelpNote>[가정] 가동률 = 가동 시간 ÷ 관측 시간(근무 시간 기준 아님, 확인 필요). 통신이 끊긴 시간은 넣지 않습니다.</HelpNote>
        <Typography.Text type="secondary">{REFRESH_MS / 1000}초마다 새로 고침</Typography.Text>
      </Flex>
      {/* 라인 카드는 바깥 상태 서버에서 라인 상태를 읽는 회사에서만 보인다(값을 받은 라인이 있으면 맨 위) */}
      <ExtStatusPanel
        noData={
          page.equipment.length === 0 && (
            <Empty description="수집된 설비 데이터가 없습니다. 수집 서비스가 실행 중인지 확인하세요." />
          )
        }
      >
        <EquipmentChartsView
          windowMinutes={windowMinutes}
          controls={
            <Segmented
              options={WINDOWS}
              value={windowMinutes}
              onChange={(value) => setWindowMinutes(Number(value))}
              aria-label="집계 기간"
            />
          }
        />
        {page.equipment.map((status) => (
          <EquipmentCard key={status.equipment_code} status={status} staleAfter={page.stale_after_seconds} />
        ))}
      </ExtStatusPanel>
    </Flex>
  )
}
