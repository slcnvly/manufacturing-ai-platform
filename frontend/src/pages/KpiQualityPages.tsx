// KPI-02 품질 KPI 조회(읽기 전용), KPI-03 KPI 관리(기준값·목표값 설정과 이력).
// 비율은 서버가 계산한 값만 쓴다. 분모가 0이면 "값 없음"이고 기준·목표와 비교하지 않는다.
import { EditOutlined, HistoryOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Col, DatePicker, Flex, Form, Input, Modal, Row, Spin, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import type { Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { KpiTargetHistoryRow, KpiTargetItem, KpiTargets, QualityKpis, RateKpi } from '../api/types'
import { SummaryBar } from '../components/charts'
import { HelpNote } from '../components/HelpNote'
import { KpiCompare } from '../components/KpiCompare'
import { kpiSummary, monthBasis } from '../components/kpiText'
import { PageTitle } from '../components/PageTitle'

const DECIMAL = /^\d+(\.\d{1,2})?$/
type Range = [Dayjs | null, Dayjs | null] | null

function shown(value: string | null, unit: string): string {
  return value === null ? '없음' : `${value}${unit}`
}

// 표시용 판단. 값이 없거나 기준·목표가 없으면 판단하지 않는다.
function Verdict({ kpi }: { kpi: RateKpi }) {
  if (kpi.value === null) return <Tag>값 없음</Tag>
  const value = Number(kpi.value)
  const better = (limit: string) => (kpi.direction === 'lower' ? value <= Number(limit) : value >= Number(limit))
  if (kpi.target !== null && better(kpi.target)) return <Tag color="green">목표 달성</Tag>
  if (kpi.baseline !== null) return better(kpi.baseline) ? <Tag color="blue">기준 이내</Tag> : <Tag color="red">기준 미달</Tag>
  return kpi.target === null ? <Tag>기준·목표 없음</Tag> : <Tag color="blue">목표 미달</Tag>
}

const RATE_COLUMNS: TableColumnsType<RateKpi> = [
  { title: 'KPI', dataIndex: 'name' },
  { title: '현재값', align: 'right', render: (_, r) => (r.value === null ? '값 없음' : `${r.value}%`) },
  { title: '계산', render: (_, r) => `${r.numerator} ÷ ${r.denominator}` },
  { title: '기준', align: 'right', render: (_, r) => shown(r.baseline, '%') },
  { title: '목표', align: 'right', render: (_, r) => shown(r.target, '%') },
  { title: '방향', render: (_, r) => (r.direction === 'lower' ? '낮을수록 좋음' : '높을수록 좋음') },
  { title: '판단', render: (_, r) => <Verdict kpi={r} /> },
]

export function QualityKpiPage() {
  const [range, setRange] = useState<Range>(null)
  const dateFrom = range?.[0]?.format('YYYY-MM-DD')
  const dateTo = range?.[1]?.format('YYYY-MM-DD')
  const query = useQuery({
    queryKey: ['kpi', 'quality', dateFrom, dateTo],
    queryFn: () =>
      apiFetch<QualityKpis>('/kpi/quality', {
        query: { ...(dateFrom ? { date_from: dateFrom } : {}), ...(dateTo ? { date_to: dateTo } : {}) },
      }),
  })
  const data = query.data
  const rates = data ? [...data.inspections.flatMap((i) => [i.fail_rate, i.first_pass_rate]), data.claim_rate] : []
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <Flex gap={8} align="center" wrap>
        <Typography.Text>기간(검사일·클레임 접수일·출하 완료일)</Typography.Text>
        <DatePicker.RangePicker allowEmpty={[true, true]} value={range} onChange={(value) => setRange(value)} />
        <Typography.Text type="secondary">비워 두면 전체 기간입니다.</Typography.Text>
      </Flex>
      <HelpNote>
        [가정] 불량률 = 불합격 검사 ÷ 검사 건수(재검사도 1건). 첫 검사 합격률 = 첫 검사에서 합격한 대상 ÷ 검사받은 대상(출하검사의 이 값을
        "출하 품질 합격률"로 봅니다). 클레임 발생률 = 클레임이 있는 출하 ÷ 출하 완료. 기준·목표는 "KPI 관리"에서 정합니다.
      </HelpNote>
      {query.isError && <Alert type="error" showIcon title={errorMessage(query.error)} />}
      {query.isPending && <Spin />}
      {data && (
        <>
          <SummaryBar
            summary={kpiSummary(rates.map((r) => ({ name: r.name, current: r.value, target: r.target, direction: r.direction })))}
            question="품질 KPI의 기준값, 현재값, 목표값을 비교해 줘."
          />
          <Row gutter={[12, 12]}>
            {rates
              .filter((r) => r.value !== null)
              .map((r) => (
                <Col key={r.code} xs={24} xxl={12}>
                  <KpiCompare
                    name={r.name}
                    currentLabel="현재값"
                    unit="%"
                    current={r.value}
                    baseline={r.baseline}
                    target={r.target}
                    direction={r.direction}
                    monthly={r.monthly}
                    note={`계산 ${r.numerator.toLocaleString()} ÷ ${r.denominator.toLocaleString()}건 · ${r.direction === 'lower' ? '낮을수록 좋음' : '높을수록 좋음'}`}
                    basis={monthBasis(r.monthly, r.denominator)}
                  />
                </Col>
              ))}
          </Row>
          {rates.some((r) => r.value === null) && (
            <Typography.Text type="secondary">
              자료 없음: {rates.filter((r) => r.value === null).map((r) => r.name).join(', ')}
            </Typography.Text>
          )}
          <Card size="small" title="품질 KPI">
            <Table<RateKpi> rowKey="code" size="small" pagination={false} dataSource={rates} columns={RATE_COLUMNS} scroll={{ x: 'max-content' }} />
          </Card>
          <Card size="small" title={`클레임의 원인 공정 × 유형 (클레임 ${data.claim_count}건)`}>
            {!data.defect_types_available && (
              <Alert
                type="info"
                showIcon
                style={{ marginBottom: 12 }}
                title="공정별 불량 유형은 계산하지 않습니다"
                description="검사 기록에 불량 유형과 발생 공정이 없습니다(0건이 아니라 자료 없음). 대신 클레임에 적힌 원인 공정과 유형의 건수를 보여 줍니다."
              />
            )}
            <Table
              rowKey={(r) => `${r.process_name}-${r.claim_type_name}`}
              size="small"
              pagination={false}
              dataSource={data.claims_by_cause}
              locale={{ emptyText: '클레임이 없습니다.' }}
              columns={[
                { title: '원인 공정', dataIndex: 'process_name' },
                { title: '클레임 유형', dataIndex: 'claim_type_name' },
                { title: '건수', dataIndex: 'count', align: 'right' },
              ]}
            />
          </Card>
        </>
      )}
    </Flex>
  )
}

const GROUP_LABEL: Record<KpiTargetItem['group'], string> = { lead_time: '리드타임', quality: '품질', delivery: '납기' }

interface TargetForm {
  baseline?: string
  target?: string
  note?: string
}

export function KpiTargetsPage() {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [editing, setEditing] = useState<KpiTargetItem | null>(null)
  const [historyOf, setHistoryOf] = useState<KpiTargetItem | null>(null)
  const targets = useQuery({ queryKey: ['kpi', 'targets'], queryFn: () => apiFetch<KpiTargets>('/kpi/targets') })
  const history = useQuery({
    queryKey: ['kpi', 'target-history', historyOf?.code],
    queryFn: () => apiFetch<KpiTargetHistoryRow[]>(`/kpi/targets/${encodeURIComponent(historyOf?.code ?? '')}/history`),
    enabled: historyOf !== null,
  })
  const save = useMutation({
    mutationFn: (values: TargetForm) =>
      apiFetch<KpiTargetItem>(`/kpi/targets/${encodeURIComponent(editing?.code ?? '')}`, {
        method: 'PUT',
        body: {
          baseline: values.baseline?.trim() ? values.baseline.trim() : null,
          target: values.target?.trim() ? values.target.trim() : null,
          note: values.note?.trim() ? values.note.trim() : null,
        },
      }),
    onSuccess: (item) => {
      message.success(`저장했습니다. ${item.name}`)
      setEditing(null)
      void queryClient.invalidateQueries({ queryKey: ['kpi'] })
      void queryClient.invalidateQueries({ queryKey: ['hub', 'dashboard'] })
    },
  })
  const data = targets.data
  const unit = (item: KpiTargetItem) => (item.unit === 'hours' ? '시간' : '%')
  const time = (value: string) => new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
  const columns: TableColumnsType<KpiTargetItem> = [
    { title: '구분', render: (_, r) => GROUP_LABEL[r.group] },
    { title: 'KPI', dataIndex: 'name' },
    { title: '기준값', align: 'right', render: (_, r) => shown(r.baseline, unit(r)) },
    { title: '목표값', align: 'right', render: (_, r) => shown(r.target, unit(r)) },
    { title: '방향', render: (_, r) => (r.direction === 'lower' ? '낮을수록 좋음' : '높을수록 좋음') },
    {
      title: '정한 때',
      render: (_, r) => (r.set_at === null ? <Tag>회사 설정의 기본값</Tag> : `${time(r.set_at)} ${r.set_by ?? ''}`),
    },
    { title: '메모', render: (_, r) => r.note ?? '-' },
    {
      title: '',
      render: (_, r) => (
        <Flex gap={4}>
          {data?.can_edit && (
            <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
              설정
            </Button>
          )}
          <Button size="small" icon={<HistoryOutlined />} onClick={() => setHistoryOf(r)}>
            이력
          </Button>
        </Flex>
      ),
    },
  ]
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <Typography.Text type="secondary">
        KPI의 기준값과 목표값을 정합니다. 정한 값은 생산성 KPI·품질 KPI·데이터시각화 화면에 바로 쓰입니다. 값을 비우면 "정하지 않음"입니다(0이
        아닙니다). 고치면 이력에 줄이 하나 더해집니다. 설정은 관리자만 할 수 있습니다.
      </Typography.Text>
      {targets.isError && <Alert type="error" showIcon title={errorMessage(targets.error)} />}
      <Table<KpiTargetItem>
        rowKey="code"
        size="small"
        pagination={false}
        loading={targets.isFetching}
        dataSource={data?.items}
        columns={columns}
        scroll={{ x: 'max-content' }}
      />
      <Modal open={editing !== null} title={`${editing?.name ?? ''} — 기준값·목표값`} footer={null} onCancel={() => setEditing(null)} destroyOnHidden afterClose={() => save.reset()}>
        {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />}
        <Form<TargetForm>
          layout="vertical"
          initialValues={{ baseline: editing?.baseline ?? undefined, target: editing?.target ?? undefined }}
          onFinish={(values) => save.mutate(values)}
        >
          <Form.Item label={`기준값(${editing ? unit(editing) : ''})`} name="baseline" rules={[{ pattern: DECIMAL, message: '0 이상의 숫자(소수 둘째 자리까지)' }]} extra="비우면 정하지 않음">
            <Input inputMode="decimal" />
          </Form.Item>
          <Form.Item label={`목표값(${editing ? unit(editing) : ''})`} name="target" rules={[{ pattern: DECIMAL, message: '0 이상의 숫자(소수 둘째 자리까지)' }]} extra="비우면 정하지 않음">
            <Input inputMode="decimal" />
          </Form.Item>
          <Form.Item label="메모" name="note" rules={[{ max: 500 }]}>
            <Input.TextArea rows={2} placeholder="근거(예: 2027년 사업 목표)" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            저장
          </Button>
        </Form>
      </Modal>
      <Modal open={historyOf !== null} title={`${historyOf?.name ?? ''} — 설정 이력`} footer={null} onCancel={() => setHistoryOf(null)} width={720}>
        {history.isError && <Alert type="error" showIcon title={errorMessage(history.error)} />}
        <Table<KpiTargetHistoryRow>
          rowKey="set_at"
          size="small"
          pagination={false}
          loading={history.isFetching}
          dataSource={history.data}
          locale={{ emptyText: '화면에서 정한 적이 없습니다(회사 설정의 기본값을 쓰는 중).' }}
          columns={[
            { title: '정한 때', render: (_, r) => time(r.set_at) },
            { title: '정한 사람', render: (_, r) => r.set_by ?? '-' },
            { title: '기준값', align: 'right', render: (_, r) => r.baseline ?? '없음' },
            { title: '목표값', align: 'right', render: (_, r) => r.target ?? '없음' },
            { title: '메모', render: (_, r) => r.note ?? '-' },
          ]}
        />
      </Modal>
    </Flex>
  )
}
