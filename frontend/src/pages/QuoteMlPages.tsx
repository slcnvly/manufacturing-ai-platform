// QTE-05 ML분석(도면 값 → 원가 예측, 규칙 원가와 나란히), QTE-06 영향요인분석(입력별 비중과 예측별 기여도).
// 가상 데이터로 학습한 모델이며 실제 정확도가 아니다. 규칙 원가와 견적서 금액을 대체하지 않는다.
// 금액(예측값·기여도·규칙 원가)은 서버가 금액 열람 권한 역할에게만 보낸다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Flex, Select, Spin, Statistic, Table, Tabs, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import { QuoteAccuracyTab, QuoteHistoryTab } from './QuoteHistoryTabs'
import type { MlContribution, MlInputImportance, MlModelInfo, MlPrediction, MlPredictionList } from '../api/types'
import { word } from '../auth/companyWords'

function won(value: string | null): string {
  return value === null ? '-' : `${Number(value).toLocaleString('ko-KR')}원`
}

function useModel() {
  return useQuery({ queryKey: ['qte', 'ml', 'model'], queryFn: () => apiFetch<MlModelInfo>('/qte/ml/model') })
}

function usePredictions() {
  return useQuery({ queryKey: ['qte', 'ml', 'predictions'], queryFn: () => apiFetch<MlPredictionList>('/qte/ml/predictions') })
}

function ModelNotice({ model }: { model: MlModelInfo }) {
  if (!model.available) {
    return <Alert type="info" showIcon title={model.reason ?? '학습한 모델 없음'} description="학습 데이터가 없어 예측하지 않습니다. 규칙 원가(견적자동산출)는 그대로 쓸 수 있습니다." />
  }
  return (
    <Alert
      type={model.trained_on === 'synthetic' ? 'warning' : 'info'}
      showIcon
      title={model.trained_on === 'synthetic' ? '가상 데이터 학습 — 실제 정확도 아님' : '규칙 원가를 대체하지 않습니다'}
      description={model.notice}
      style={model.trained_on === 'synthetic' ? { fontSize: 16 } : undefined}
    />
  )
}

function ModelCard({ model }: { model: MlModelInfo }) {
  if (!model.available) return null
  return (
    <Card size="small" title="모델과 검증 결과">
      <Flex gap={32} wrap>
        <Statistic title="평균 오차율(검증)" value={model.mape_percent === null ? '값 없음' : `${model.mape_percent}%`} />
        <Statistic title="±5% 안에 든 비율(검증)" value={model.within_5_percent === null ? '값 없음' : `${model.within_5_percent}%`} />
        <Statistic title="학습 건수" value={model.rows_train ?? 0} suffix="건" />
        <Statistic title="검증 건수" value={model.rows_valid ?? 0} suffix="건" />
        <Statistic title="학습 시각" value={model.trained_at ? new Date(model.trained_at).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' }) : '-'} />
      </Flex>
      <Typography.Paragraph type="secondary" style={{ margin: '8px 0 0' }}>
        학습 데이터: {model.source ?? '-'}. 학습·검증은 고정 시드로 8:2로 나눕니다. 평균 오차율 = 검증 건의 |예측 − 정답| ÷ 정답의 평균.
      </Typography.Paragraph>
    </Card>
  )
}

export function QuoteMlPage() {
  const model = useModel()
  const predictions = usePredictions()
  const hidden = predictions.data?.prices_hidden === true
  const columns: TableColumnsType<MlPrediction> = [
    { title: '도면', render: (_, r) => r.drawing_no ?? r.file_name },
    { title: '파일', dataIndex: 'file_name' },
    ...(hidden
      ? []
      : [
          { title: '예측 원가(모델)', align: 'right' as const, render: (_: unknown, r: MlPrediction) => won(r.predicted_amount) },
          { title: '규칙 원가', align: 'right' as const, render: (_: unknown, r: MlPrediction) => (r.rule_amount === null ? '없음' : won(r.rule_amount)) },
          {
            title: '예측 − 규칙',
            align: 'right' as const,
            render: (_: unknown, r: MlPrediction) =>
              r.difference_percent === null ? '-' : `${r.difference_percent.startsWith('-') ? '' : '+'}${r.difference_percent}%`,
          },
        ]),
    {
      title: '빠진 입력',
      render: (_, r) =>
        r.missing_input_count === 0 ? (
          '없음'
        ) : (
          <Tag color="orange">{r.inputs.filter((i) => i.missing).map((i) => i.label).join(', ')}</Tag>
        ),
    },
  ]
  const predictionTab = (
    <Flex vertical gap={12}>
      {(model.isPending || predictions.isPending) && <Spin />}
      {model.isError && <Alert type="error" showIcon title={errorMessage(model.error)} />}
      {predictions.isError && <Alert type="error" showIcon title={errorMessage(predictions.error)} />}
      {model.data && <ModelNotice model={model.data} />}
      <Typography.Text type="secondary">
        [가정] 도면 값({word('ml_input_examples')} 등)에서 원가를 예측하는 구조를 보이는 화면입니다. 견적서에는 규칙 원가가 들어가며 이 예측값은 쓰이지
        않습니다. 값이 없는 입력은 0으로 넣지 않고 "없음"으로 넣습니다.
      </Typography.Text>
      {model.data && <ModelCard model={model.data} />}
      {predictions.data?.available && (
        <Card size="small" title="도면별 예측(최근 도면 50개)">
          {hidden && <Alert type="info" showIcon title="금액은 권한이 있는 역할에만 보입니다." style={{ marginBottom: 8 }} />}
          <Table<MlPrediction>
            rowKey="file_id"
            size="small"
            pagination={{ pageSize: 10, showSizeChanger: false }}
            dataSource={predictions.data.items}
            columns={columns}
            scroll={{ x: 'max-content' }}
            locale={{ emptyText: '값을 추출한 도면이 없습니다.' }}
          />
        </Card>
      )}
    </Flex>
  )
  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        ML분석 — 원가 예측
      </Typography.Title>
      <Tabs
        items={[
          { key: 'prediction', label: '원가 예측', children: predictionTab },
          { key: 'history', label: '견적 이력', children: <QuoteHistoryTab /> },
          { key: 'accuracy', label: '시스템 계산 vs 최종 견적', children: <QuoteAccuracyTab /> },
        ]}
      />
    </Flex>
  )
}

const IMPORTANCE_COLUMNS: TableColumnsType<MlInputImportance> = [
  { title: '입력(도면 값)', dataIndex: 'label' },
  { title: '모델 전체에서의 비중', align: 'right', render: (_, r) => `${r.importance_percent}%` },
]

const CONTRIBUTION_COLUMNS: TableColumnsType<MlContribution> = [
  { title: '입력', dataIndex: 'label' },
  { title: '이 도면의 값', render: (_, r) => r.value ?? <Tag color="orange">없음</Tag> },
  {
    title: '예측을 올리거나 내린 금액',
    align: 'right',
    render: (_, r) => <Tag color={r.amount.startsWith('-') ? 'blue' : 'red'}>{`${r.amount.startsWith('-') ? '' : '+'}${Number(r.amount).toLocaleString('ko-KR')}원`}</Tag>,
  },
]

export function QuoteFactorsPage() {
  const model = useModel()
  const predictions = usePredictions()
  const [selected, setSelected] = useState<number | undefined>(undefined)
  const items = predictions.data?.items ?? []
  const current = items.find((i) => i.file_id === selected) ?? items[0]
  const hidden = predictions.data?.prices_hidden === true
  return (
    <Flex vertical gap={12}>
      <Typography.Title level={4} style={{ margin: 0 }}>
        영향요인분석
      </Typography.Title>
      {(model.isPending || predictions.isPending) && <Spin />}
      {model.isError && <Alert type="error" showIcon title={errorMessage(model.error)} />}
      {predictions.isError && <Alert type="error" showIcon title={errorMessage(predictions.error)} />}
      {model.data && <ModelNotice model={model.data} />}
      <Typography.Text type="secondary">
        [가정] 예측값이 어떤 입력 때문에 올라가거나 내려갔는지를 보여 줍니다. 예측값 = 기준값 + 입력별 기여의 합(LightGBM의 내장 계산). 모델이
        그렇게 계산했다는 뜻이며, 실제 원가의 원인이라는 뜻은 아닙니다.
      </Typography.Text>
      {model.data?.available && (
        <Card size="small" title="입력별 비중(모델 전체)">
          <Table<MlInputImportance> rowKey="name" size="small" pagination={false} dataSource={model.data.inputs} columns={IMPORTANCE_COLUMNS} />
        </Card>
      )}
      {predictions.data?.available && (
        <Card size="small" title="도면별 상위 기여 입력 5개">
          {hidden ? (
            <Alert type="info" showIcon title="금액은 권한이 있는 역할에만 보입니다." description="기여도는 금액이므로 표시하지 않습니다." />
          ) : items.length === 0 ? (
            <Typography.Text type="secondary">값을 추출한 도면이 없습니다.</Typography.Text>
          ) : (
            <Flex vertical gap={8}>
              <Select
                style={{ maxWidth: 420 }}
                value={current?.file_id}
                onChange={(value) => setSelected(value)}
                options={items.map((i) => ({ value: i.file_id, label: `${i.drawing_no ?? '-'} · ${i.file_name}` }))}
                aria-label="도면 선택"
              />
              {current && (
                <>
                  <Flex gap={32} wrap>
                    <Statistic title="예측 원가(모델)" value={won(current.predicted_amount)} />
                    <Statistic title="기준값(모든 도면의 출발점)" value={won(current.base_amount)} />
                    <Statistic title="규칙 원가" value={current.rule_amount === null ? '없음' : won(current.rule_amount)} />
                  </Flex>
                  <Table<MlContribution> rowKey="name" size="small" pagination={false} dataSource={current.top_contributions} columns={CONTRIBUTION_COLUMNS} />
                </>
              )}
            </Flex>
          )}
        </Card>
      )}
    </Flex>
  )
}
