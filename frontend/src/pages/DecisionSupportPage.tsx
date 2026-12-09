// AGT-03 의사결정 지원: 납기 위험이 있는 미출하 제작 건과 그 근거(규칙 판정). 읽기 전용, 금액 없음.
// Agent의 납기 위험 도구·출하현황 분석 화면과 같은 계산이다. 설비 셋업값 추천은 범위 밖이다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Flex, InputNumber, Spin, Statistic, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { Link } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import type { DeliveryRiskRow, DeliveryRisks } from '../api/types'
import { finalStageLabel, manyWorkOrders, orderRowKey, word } from '../auth/companyWords'
import { SyntheticNote } from '../components/SyntheticNote'

const COLUMNS: TableColumnsType<DeliveryRiskRow> = [
  { title: '수주번호', dataIndex: 'order_no' },
  { title: '고객사', dataIndex: 'customer_name' },
  { title: '제품', dataIndex: 'product_name' },
  { title: '납기', dataIndex: 'due_date' },
  {
    title: '남은 날',
    align: 'right',
    render: (_, r) => (r.days_to_due < 0 ? <Tag color="red">{`${-r.days_to_due}일 지남`}</Tag> : `${r.days_to_due}일`),
  },
  { title: '위험 사유', render: (_, r) => <Tag color={r.reason === 'overdue' ? 'red' : 'orange'}>{r.reason_text}</Tag> },
  { title: '지금 공정', render: (_, r) => (r.no_process_records ? '공정 실적 없음' : (r.current_process_name ?? '진행 중인 공정 없음')) },
  { title: '남은 공정', align: 'right', render: (_, r) => (r.remaining_process_count === null ? '알 수 없음' : `${r.remaining_process_count}개`) },
  {
    title: '합격하지 않은 필수 검사(참고)',
    render: (_, r) => (r.not_passed_inspections.length === 0 ? '없음' : r.not_passed_inspections.join(', ')),
  },
]

export function DecisionSupportPage() {
  const [days, setDays] = useState<number | null>(null)
  const query = useQuery({
    queryKey: ['agt', 'delivery-risks', days],
    queryFn: () => apiFetch<DeliveryRisks>('/agt/delivery-risks', { query: days === null ? {} : { soon_days: days } }),
  })
  const data = query.data
  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        의사결정 지원 — 납기 위험
      </Typography.Title>
      {data?.data_source === 'synthetic' && (
        <SyntheticNote text={`이 화면의 ${word('production_order')}과 납기는 가상 데이터입니다.`} />
      )}
      <Typography.Text type="secondary">
        [가정] 먼저 손봐야 할 {word('production_order')}을 규칙으로 골라 근거와 함께 보여 줍니다. 위험 = 납기가 지난 미출하 건 + 납기까지 정한 일수 이내인데
        마지막 공정({data?.packing_process_name ?? finalStageLabel()})이 끝나지 않은 건. 남은 공정 수와 검사는 참고 정보이며 위험 판정에는 쓰지 않습니다.
        예측 모델이 아니고, 설비 셋업값 추천은 이 화면에 없습니다.
      </Typography.Text>
      <Typography.Text type="secondary">
        건별 공정 진행은 <Link to="/prc-04">공정이력조회</Link>, 출하 예정은 <Link to="/shp-01">출하관리</Link>에서 수주번호로 찾아봅니다.
      </Typography.Text>
      <Flex gap={8} align="center" wrap>
        <Typography.Text>납기까지</Typography.Text>
        <InputNumber<number> min={0} max={365} precision={0} placeholder="기본값" value={days} onChange={(value) => setDays(value)} aria-label="납기 임박 일수" />
        <Typography.Text>일 이내 (비우면 시스템 설정의 값{data ? `, 지금 ${data.soon_days}일` : ''})</Typography.Text>
      </Flex>
      {query.isPending && <Spin />}
      {query.isError && <Alert type="error" showIcon title={errorMessage(query.error)} />}
      {data && (
        <>
          <Card size="small">
            <Flex gap={32} wrap>
              <Statistic title="납기 위험" value={data.count} suffix="건" />
              <Statistic title="납기 지남" value={data.overdue_count} suffix="건" />
              <Statistic title="납기 임박 · 마지막 공정 전" value={data.due_soon_unfinished_count} suffix="건" />
              <Statistic title="납기일 없음(판단 안 함)" value={data.no_due_date_count} suffix="건" />
              <Statistic title="기준일 ~ 본 기간의 끝" value={`${data.today} ~ ${data.period_end}`} />
            </Flex>
          </Card>
          <Table<DeliveryRiskRow>
            rowKey={orderRowKey}
            size="small"
            dataSource={data.rows}
            columns={
              // 수주 1건에 만드는 일이 여러 건인 회사만 작업지시번호 열을 보인다
              manyWorkOrders()
                ? [COLUMNS[0], { title: '작업지시', render: (_, r) => r.work_order_no ?? '없음' }, ...COLUMNS.slice(1)]
                : COLUMNS
            }
            pagination={{ pageSize: 20, showSizeChanger: false, showTotal: (total) => `총 ${total}건` }}
            scroll={{ x: 'max-content' }}
            locale={{ emptyText: '납기 위험이 있는 미출하 건이 없습니다.' }}
          />
          {data.truncated && <Typography.Text type="secondary">납기 이른 순으로 {data.rows.length}건만 보여 줍니다(전체 {data.count}건).</Typography.Text>}
        </>
      )}
    </Flex>
  )
}
