// PRC-02 공정 데이터 모니터링(KD-IOT-01): 설비에서 수집한 작업(시작·종료·수량)과 최근 수집 값.
// 읽기 전용. 형식이 틀려 저장하지 못한 메시지는 건수와 사유만 보여준다(본문은 받지 않는다).
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Empty, Flex, Spin, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { apiFetch, errorMessage } from '../api/client'
import type { ProcessDataPage as PageData, ProcessJob, ProcessSample, RejectedMessage } from '../api/types'
import { DataSourceTag } from '../components/DataSourceTag'
import { StateTag, SyntheticNotice } from './equipmentCommon'
import { REFRESH_MS, formatDuration, formatTime } from './equipmentFormat'

const JOB_COLUMNS: TableColumnsType<ProcessJob> = [
  { title: '설비', dataIndex: 'equipment_code' },
  { title: '작업 번호', dataIndex: 'job_no' },
  { title: '작업 시작', dataIndex: 'started_at', render: (value: string | null) => formatTime(value) },
  {
    title: '작업 종료',
    dataIndex: 'ended_at',
    render: (value: string | null) => (value ? formatTime(value) : <Tag color="green">진행 중</Tag>),
  },
  { title: '작업 시간', dataIndex: 'duration_seconds', render: (value: number | null) => formatDuration(value) },
  { title: '생산 수량', dataIndex: 'produced_count', align: 'right' },
  {
    title: '알람',
    dataIndex: 'alarm_samples',
    render: (value: number) => (value > 0 ? <Tag color="red">있음</Tag> : '-'),
  },
]

const SAMPLE_COLUMNS: TableColumnsType<ProcessSample> = [
  { title: '설비 시각', dataIndex: 'equipment_time', render: (value: string) => formatTime(value) },
  { title: '설비', dataIndex: 'equipment_code' },
  {
    title: '가동상태',
    dataIndex: 'state',
    render: (_: string, row) => <StateTag state={row.state} label={row.state_label} />,
  },
  { title: '작업 번호', dataIndex: 'job_no', render: (value: string | null) => value ?? '-' },
  { title: '생산 수량', dataIndex: 'produced_count', align: 'right' },
  { title: '받은 시각', dataIndex: 'received_at', render: (value: string) => formatTime(value) },
  { title: '출처', dataIndex: 'data_source', render: (_: string, row) => <DataSourceTag source={row.data_source} /> },
]

// 측정값 열은 측정값이 있는 표본이 하나라도 있을 때만 보인다(측정값을 읽지 않는 회사의 화면은 그대로다).
const SIGNALS_AFTER = 5 // "생산 수량" 다음
function sampleColumns(samples: ProcessSample[]): TableColumnsType<ProcessSample> {
  if (!samples.some((sample) => sample.signals !== null)) return SAMPLE_COLUMNS
  return [
    ...SAMPLE_COLUMNS.slice(0, SIGNALS_AFTER),
    {
      title: '측정값',
      dataIndex: 'signals',
      render: (value: Record<string, number> | null) =>
        value === null
          ? '-'
          : Object.entries(value)
              .map(([key, number]) => `${key} ${number}`)
              .join(' · '),
    },
    ...SAMPLE_COLUMNS.slice(SIGNALS_AFTER),
  ]
}

const REJECTED_COLUMNS: TableColumnsType<RejectedMessage> = [
  { title: '받은 시각', dataIndex: 'received_at', render: (value: string) => formatTime(value) },
  { title: '사유', dataIndex: 'reason_label' },
  { title: '보낸 경로', dataIndex: 'topic' },
  { title: '자료 크기', dataIndex: 'payload_bytes', align: 'right' },
]

export function ProcessDataPage() {
  const query = useQuery({
    queryKey: ['prc', 'process-data'],
    queryFn: () => apiFetch<PageData>('/prc/process-data'),
    refetchInterval: REFRESH_MS,
  })
  if (query.isPending) {
    return <Spin />
  }
  if (query.isError) {
    return <Alert type="error" showIcon title="공정 데이터를 불러오지 못했습니다." description={errorMessage(query.error)} />
  }
  const page = query.data
  const empty = page.jobs.length === 0 && page.samples.length === 0
  return (
    <Flex vertical gap={16}>
      <Typography.Title level={3} style={{ margin: 0 }}>
        공정 데이터 모니터링
      </Typography.Title>
      <SyntheticNotice kind={page.data_kind} />
      <Typography.Text type="secondary">
        설비에서 수집한 작업 시간·수량·가동상태입니다. {REFRESH_MS / 1000}초마다 새로 고칩니다.
      </Typography.Text>
      {page.rejected_total > 0 && (
        <Alert
          type="warning"
          showIcon
          title={`형식이 맞지 않아 저장하지 못한 메시지 ${page.rejected_total}건`}
          description="버리지 않고 따로 기록했습니다. 아래 목록에서 사유를 확인하세요."
        />
      )}
      {empty ? (
        <Empty description="수집된 공정 데이터가 없습니다. 수집 서비스가 실행 중인지 확인하세요." />
      ) : (
        <>
          <Card title="작업(최근 20건)">
            <Table
              rowKey={(row) => `${row.equipment_code}/${row.job_no}`}
              columns={JOB_COLUMNS}
              dataSource={page.jobs}
              pagination={false}
              size="small"
              locale={{ emptyText: '작업 번호가 있는 데이터가 없습니다.' }}
            />
          </Card>
          <Card title="최근 수집 값(최근 60건)">
            <Table
              rowKey={(row) => `${row.equipment_code}/${row.seq}`}
              columns={sampleColumns(page.samples)}
              dataSource={page.samples}
              pagination={{ pageSize: 20, showSizeChanger: false }}
              size="small"
            />
          </Card>
        </>
      )}
      {page.rejected.length > 0 && (
        <Card title="형식 오류 메시지(최근 20건)">
          <Table
            rowKey="id"
            columns={REJECTED_COLUMNS}
            dataSource={page.rejected}
            pagination={false}
            size="small"
          />
        </Card>
      )}
    </Flex>
  )
}
