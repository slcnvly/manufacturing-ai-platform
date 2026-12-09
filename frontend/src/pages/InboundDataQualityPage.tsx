// INB-03 입고 데이터관리: 입고 LOT 기록의 정합성 점검 결과와 재질 표기 표준화 후보. 읽기 전용.
// 고치는 일은 입고관리(INB-01)·검사결과관리(SHP-03)에서 한다. 단가는 이 화면에 없다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Collapse, Flex, Spin, Statistic, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { Link } from 'react-router'
import { apiFetch, errorMessage } from '../api/client'
import type { InboundCheck, InboundCheckLot, InboundDataQuality, InboundGradeGroup } from '../api/types'
import { SyntheticNote } from '../components/SyntheticNote'

const LOT_COLUMNS: TableColumnsType<InboundCheckLot> = [
  { title: '입고일', dataIndex: 'received_on' },
  {
    title: '원자재 LOT',
    render: (_, r) => <Link to={`/inb-02?lot=${encodeURIComponent(r.lot_no)}`}>{r.lot_no}</Link>,
  },
  { title: '공급처', dataIndex: 'supplier_name' },
  { title: '재질', dataIndex: 'material_grade' },
  { title: '규격', dataIndex: 'spec' },
  { title: '확인할 내용', dataIndex: 'detail' },
]

const GRADE_COLUMNS: TableColumnsType<InboundGradeGroup> = [
  { title: '묶는 기준(대소문자·빈칸·하이픈 제외)', dataIndex: 'normalized' },
  {
    title: '쓰인 표기와 LOT 수',
    render: (_, r) => (
      <Flex gap={4} wrap>
        {r.variants.map((v) => (
          <Tag key={v.text}>
            {`"${v.text}" ${v.lot_count}건`}
          </Tag>
        ))}
      </Flex>
    ),
  },
]

function label(check: InboundCheck) {
  return (
    <Flex gap={8} align="center" wrap>
      {check.count === 0 ? (
        <Tag color="green">없음</Tag>
      ) : (
        <Tag color={check.severity === 'error' ? 'red' : 'orange'}>{check.count}건</Tag>
      )}
      <Typography.Text strong>{check.name}</Typography.Text>
      <Typography.Text type="secondary">{check.description}</Typography.Text>
    </Flex>
  )
}

export function InboundDataQualityPage() {
  const query = useQuery({
    queryKey: ['inb', 'data-quality'],
    queryFn: () => apiFetch<InboundDataQuality>('/inb/data-quality'),
  })
  const data = query.data
  const errors = data?.checks.filter((c) => c.severity === 'error').reduce((sum, c) => sum + c.count, 0)
  const warnings = data?.checks.filter((c) => c.severity === 'warning').reduce((sum, c) => sum + c.count, 0)
  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        입고 데이터관리
      </Typography.Title>
      {data?.data_kind === 'synthetic' && (
        <SyntheticNote text="이 화면의 LOT과 점검 결과는 가상 데이터 기준입니다." />
      )}
      <Typography.Text type="secondary">
        [가정] 입고 LOT의 기록이 서로 맞는지 규칙 6개로 점검합니다. 이 화면은 확인할 LOT을 찾아 주기만 하고, 고치는 일은{' '}
        <Link to="/inb-01">입고관리</Link>와 <Link to="/shp-03">검사결과관리</Link>에서 합니다. ERP 자동 동기화는 아직 없습니다(연계할 ERP가
        정해지지 않았습니다).
      </Typography.Text>
      {query.isError && <Alert type="error" showIcon title={errorMessage(query.error)} />}
      {query.isPending && <Spin />}
      {data && (
        <>
          <Card size="small">
            <Flex gap={32} wrap>
              <Statistic title="입고 LOT" value={data.lot_count} suffix="건" />
              <Statistic title="걸린 점검이 없는 LOT" value={data.clean_lot_count} suffix="건" />
              <Statistic title="기록이 어긋난 항목" value={errors ?? 0} suffix="건" />
              <Statistic title="빠졌거나 확인할 항목" value={warnings ?? 0} suffix="건" />
            </Flex>
          </Card>
          {data.lot_count === 0 ? (
            <Alert type="info" showIcon title="입고 내역이 없습니다." />
          ) : (
            <Collapse
              defaultActiveKey={data.checks.filter((c) => c.severity === 'error' && c.count > 0).map((c) => c.code)}
              items={data.checks.map((check) => ({
                key: check.code,
                label: label(check),
                children:
                  check.count === 0 ? (
                    <Typography.Text type="secondary">해당하는 LOT이 없습니다.</Typography.Text>
                  ) : (
                    <>
                      <Table<InboundCheckLot>
                        rowKey="lot_id"
                        size="small"
                        pagination={{ pageSize: 10, showSizeChanger: false }}
                        dataSource={check.lots}
                        columns={LOT_COLUMNS}
                        scroll={{ x: 'max-content' }}
                      />
                      {check.truncated && (
                        <Typography.Text type="secondary">
                          입고일이 최근인 {check.lots.length}건만 보여 줍니다(전체 {check.count}건).
                        </Typography.Text>
                      )}
                    </>
                  ),
              }))}
            />
          )}
          <Card size="small" title="재질 표기 표준화 후보">
            <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
              대소문자·빈칸·하이픈만 다른 재질 표기를 묶었습니다. 어느 표기가 맞는지는 정하지 않았습니다(표기별 LOT 수만 보여 줍니다).
            </Typography.Paragraph>
            <Table<InboundGradeGroup>
              rowKey="normalized"
              size="small"
              pagination={false}
              dataSource={data.grade_groups}
              columns={GRADE_COLUMNS}
              locale={{ emptyText: '표기가 갈리는 재질이 없습니다.' }}
            />
          </Card>
        </>
      )}
    </Flex>
  )
}
