// KPI-01 생산성 KPI 조회: 리드타임 KPI(기준·목표·현재값, 대상 건수, 빠진 건수)와 납기 준수율. 읽기 전용.
// KPI 이름·정의·기준값·목표값은 서버가 회사 설정에서 보낸다. 시각이 빠진 건은 평균에 넣지 않는다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Col, DatePicker, Flex, Row, Spin, Statistic, Table, Typography } from 'antd'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { LeadTimeKpi, LeadTimesData } from '../api/types'
import { undecidedLabel } from '../auth/companyWords'
import { HelpNote } from '../components/HelpNote'
import { LeadTimeTile } from '../components/LeadTimeTile'
import { PageTitle } from '../components/PageTitle'
import { SyntheticNote } from '../components/SyntheticNote'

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
  const synthetic = data?.data_kind === 'synthetic'
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <Typography.Text type="secondary">리드타임</Typography.Text>
      {synthetic && (
        <SyntheticNote
          text={`이 화면의 현재값은 가상 데이터로 계산한 값이며 실제 실적이 아닙니다. ${
            data.lead_times.some((kpi) => kpi.baseline_hours !== null || kpi.target_hours !== null)
              ? '기준값·목표값은 사업계획서의 값입니다.'
              : `기준값·목표값: ${undecidedLabel()}.`
          }`}
        />
      )}
      <Flex gap={8} align="center" wrap>
        <Typography.Text>기간(끝난 날짜 기준)</Typography.Text>
        <DatePicker.RangePicker allowEmpty={[true, true]} value={range} onChange={(value) => setRange(value)} />
        <Typography.Text type="secondary">비워 두면 전체 기간입니다.</Typography.Text>
      </Flex>
      {kpis.isError && <Alert type="error" showIcon title={errorMessage(kpis.error)} />}
      {kpis.isPending && <Spin />}
      {data && (
        <>
          <Row gutter={[12, 12]}>
            {data.lead_times.map((kpi) => (
              <Col key={kpi.code} xs={24} md={12} lg={8}>
                <LeadTimeTile
                  name={kpi.name}
                  averageHours={kpi.average_hours}
                  baselineHours={kpi.baseline_hours}
                  targetHours={kpi.target_hours}
                  count={kpi.count}
                  excludedCount={kpi.excluded_missing + kpi.excluded_invalid}
                  synthetic={synthetic}
                />
              </Col>
            ))}
            <Col xs={24} md={12} lg={8}>
              <Card
                size="small"
                title={
                  <>
                    납기 준수율{' '}
                    <HelpNote label="">
                      납기 준수율 = 출하 완료일이 납기일 이내인 비율(납기일이 없는 건은 뺍니다). 계산식은 [가정]입니다. 실제 정의가 확정되면 바뀝니다.
                    </HelpNote>
                  </>
                }
              >
                <Flex vertical gap={8}>
                  <Statistic
                    title="출하 완료일이 납기일 이내인 비율"
                    value={data.delivery.on_time_rate ?? '값 없음'}
                    suffix={data.delivery.on_time_rate === null ? undefined : '%'}
                  />
                  <Typography.Text>
                    납기 안 {data.delivery.on_time_count}건 · 납기 넘김 {data.delivery.late_count}건
                  </Typography.Text>
                  <Typography.Text type="secondary">
                    출하 완료 {data.delivery.shipped_count}건 · 납기일이 없어 뺀 건 {data.delivery.no_due_date_count}건
                  </Typography.Text>
                </Flex>
              </Card>
            </Col>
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
