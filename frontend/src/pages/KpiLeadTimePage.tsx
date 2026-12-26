// KPI-01 생산성 KPI 조회: 리드타임 KPI(기준·목표·현재값, 대상 건수, 빠진 건수)와 납기 준수율. 읽기 전용.
// KPI 이름·정의·기준값·목표값은 서버가 회사 설정에서 보낸다. 시각이 빠진 건은 평균에 넣지 않는다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Col, DatePicker, Flex, Row, Spin, Table, Typography } from 'antd'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { LeadTimeKpi, LeadTimesData } from '../api/types'
import { SummaryBar } from '../components/charts'
import { HelpNote } from '../components/HelpNote'
import { KpiCompare } from '../components/KpiCompare'
import { kpiSummary, monthBasis } from '../components/kpiText'
import { PageTitle } from '../components/PageTitle'

type Range = [Dayjs | null, Dayjs | null] | null

function MonthlyTable({ kpi }: { kpi: LeadTimeKpi }) {
  return (
    <Table
      rowKey="month"
      size="small"
      pagination={false}
      dataSource={kpi.monthly}
      locale={{ emptyText: '대상 건이 없습니다.' }}
      columns={[
        { title: '끝난 달', dataIndex: 'month' },
        { title: '대상 건수', dataIndex: 'count', align: 'right' },
        { title: '평균(시간)', dataIndex: 'average_hours', align: 'right' },
      ]}
    />
  )
}

export function KpiLeadTimePage() {
  const [range, setRange] = useState<Range>(null)
  const dateFrom = range?.[0]?.format('YYYY-MM-DD')
  const dateTo = range?.[1]?.format('YYYY-MM-DD')
  const kpis = useQuery({
    queryKey: ['kpi', 'lead-times', dateFrom, dateTo],
    queryFn: () =>
      apiFetch<LeadTimesData>('/kpi/lead-times', {
        query: { ...(dateFrom ? { date_from: dateFrom } : {}), ...(dateTo ? { date_to: dateTo } : {}) },
      }),
  })
  const data = kpis.data
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <Typography.Text type="secondary">리드타임</Typography.Text>
      <Flex gap={8} align="center" wrap>
        <Typography.Text>기간(끝난 날짜 기준)</Typography.Text>
        <DatePicker.RangePicker allowEmpty={[true, true]} value={range} onChange={(value) => setRange(value)} />
        <Typography.Text type="secondary">비워 두면 전체 기간입니다.</Typography.Text>
      </Flex>
      {kpis.isError && <Alert type="error" showIcon title={errorMessage(kpis.error)} />}
      {kpis.isPending && <Spin />}
      {data && (
        <>
          <SummaryBar
            summary={kpiSummary([
              ...data.lead_times.map((k) => ({ name: k.name, current: k.average_hours, target: k.target_hours, direction: 'lower' as const })),
              ...(data.delivery.visible
                ? [{ name: '납기 준수율', current: data.delivery.on_time_rate, target: data.delivery.target, direction: 'higher' as const }]
                : []),
            ])}
            question="생산성 KPI의 기준값, 현재값, 목표값을 비교해 줘."
          />
          <Row gutter={[12, 12]}>
            {data.lead_times.map((kpi) => (
              <Col key={kpi.code} span={24}>
                <KpiCompare
                  name={kpi.name}
                  currentLabel="현재값(평균)"
                  unit="시간"
                  current={kpi.average_hours}
                  baseline={kpi.baseline_hours}
                  target={kpi.target_hours}
                  direction="lower"
                  monthly={kpi.monthly.map((m) => ({ month: m.month, value: m.average_hours }))}
                  note={`대상 ${kpi.count}건 · 시각 누락 등으로 빠진 건 ${kpi.excluded_missing + kpi.excluded_invalid}건`}
                  basis={monthBasis(kpi.monthly, kpi.count)}
                />
              </Col>
            ))}
            {data.delivery.visible && (
              <Col span={24}>
                <KpiCompare
                  name="납기 준수율"
                  title={
                    <>
                      납기 준수율{' '}
                      <HelpNote label="">
                        납기 준수율 = 출하 완료일이 납기일 이내인 비율(납기일이 없는 건은 뺍니다). 계산식은 [가정]입니다. 실제 정의가 확정되면 바뀝니다.
                      </HelpNote>
                    </>
                  }
                  currentLabel="현재값(비율)"
                  unit="%"
                  current={data.delivery.on_time_rate}
                  baseline={data.delivery.baseline}
                  target={data.delivery.target}
                  direction="higher"
                  monthly={data.delivery.monthly.map((m) => ({ month: m.month, value: m.on_time_rate }))}
                  note={`납기 안 ${data.delivery.on_time_count ?? 0}건 · 납기 넘김 ${data.delivery.late_count ?? 0}건 · 납기일이 없어 뺀 건 ${data.delivery.no_due_date_count}건`}
                  basis={monthBasis(data.delivery.monthly, (data.delivery.on_time_count ?? 0) + (data.delivery.late_count ?? 0))}
                />
              </Col>
            )}
          </Row>
          {data.lead_times.map((kpi) => (
            <Card key={kpi.code} size="small" title={`${kpi.name} — 정의와 월별 값`}>
              <Flex vertical gap={8}>
                <Typography.Text>{kpi.definition}</Typography.Text>
                <Typography.Text type="secondary">
                  평균에서 뺀 건: 시각 누락 {kpi.excluded_missing}건, 끝 시각이 시작보다 앞선 건 {kpi.excluded_invalid}건
                  (0시간으로 계산하지 않습니다).
                </Typography.Text>
                <MonthlyTable kpi={kpi} />
              </Flex>
            </Card>
          ))}
        </>
      )}
    </Flex>
  )
}
