// HUB-05 AI학습 데이터관리: 학습 데이터 종류별 현황(확정·미확정, 빠진 칸 비율)과 내보내기(버전 기록).
// "사람이 확정한 값이 쌓여 학습 데이터가 된다"를 보여 주는 화면이다. 금액이 든 종류는 금액 권한 역할만 내보낸다.
import { DownloadOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Card, Flex, Progress, Spin, Table, Tag, Tooltip, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import { apiFetch, apiFetchBlob, errorMessage } from '../api/client'
import type { TrainingData, TrainingExportRecord, TrainingKind } from '../api/types'
import { HelpNote } from '../components/HelpNote'
import { PageTitle } from '../components/PageTitle'
import { SyntheticNote } from '../components/SyntheticNote'

function saveFile(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  URL.revokeObjectURL(url)
}

function when(value: string | null): string {
  return value === null ? '-' : new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
}

const HISTORY_COLUMNS: TableColumnsType<TrainingExportRecord> = [
  { title: '종류', dataIndex: 'dataset_name' },
  { title: '버전', render: (_, r) => `v${r.version_no}` },
  { title: '행 수', dataIndex: 'row_count', align: 'right' },
  { title: '내보낸 시각', render: (_, r) => when(r.exported_at) },
  { title: '내보낸 사람', render: (_, r) => r.exported_by ?? '-' },
  { title: '파일 확인값(SHA-256 앞 12자)', render: (_, r) => r.content_sha256.slice(0, 12) },
]

export function TrainingDataPage() {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ['hub', 'training-data'],
    queryFn: () => apiFetch<TrainingData>('/hub/training-data'),
  })
  const exportFile = useMutation({
    mutationFn: async (kind: TrainingKind) => {
      const blob = await apiFetchBlob(`/hub/training-data/${encodeURIComponent(kind.key)}/export`)
      const version = (kind.last_export?.version_no ?? 0) + 1
      // 파일 이름의 날짜는 쓰는 사람의 오늘이다(toISOString은 UTC 날짜라 새벽에는 하루 전이 된다)
      const today = dayjs().format('YYYYMMDD')
      saveFile(blob, `training_${kind.key}_v${version}_${today}.xlsx`)
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['hub', 'training-data'] }),
  })
  const data = query.data
  const columns: TableColumnsType<TrainingKind> = [
    {
      title: '학습 데이터 종류',
      render: (_, r) => (
        <Flex vertical>
          <Flex gap={6} align="center">
            <Typography.Text strong>{r.name}</Typography.Text>
            {!r.available && <Tag>받을 표 없음</Tag>}
            {r.has_price && <Tag color="gold">금액 포함</Tag>}
          </Flex>
          <Typography.Text type="secondary">{r.description}</Typography.Text>
        </Flex>
      ),
    },
    {
      title: '학습에 쓸 수 있는 건',
      align: 'right',
      render: (_, r) => (r.available ? `${r.ready_label} ${r.ready_count}` : '-'),
    },
    { title: '아직 아닌 건', align: 'right', render: (_, r) => (r.available ? `${r.pending_label} ${r.pending_count}` : '-') },
    {
      title: '확정 비율',
      width: 160,
      render: (_, r) => {
        const total = r.ready_count + r.pending_count
        return total === 0 ? '값 없음' : <Progress percent={Math.round((r.ready_count * 100) / total)} size="small" />
      },
    },
    {
      title: '빠진 칸 비율',
      align: 'right',
      render: (_, r) =>
        r.missing_percent === null ? (
          '값 없음'
        ) : (
          <Tooltip title={`${r.missing_definition} (${r.missing_cells} / ${r.cell_count}칸)`}>{`${r.missing_percent}%`}</Tooltip>
        ),
    },
    { title: '사람이 고친 횟수', align: 'right', render: (_, r) => r.edit_count ?? '-' },
    { title: '마지막 변경', render: (_, r) => when(r.last_changed_at) },
    {
      title: '마지막 내보내기',
      render: (_, r) => (r.last_export === null ? '없음' : `v${r.last_export.version_no} · ${r.last_export.row_count}행 · ${when(r.last_export.exported_at)}`),
    },
    {
      title: '',
      render: (_, r) => (
        <Tooltip title={r.blocked_reason ?? '엑셀로 내보내고 버전을 기록합니다.'}>
          <Button
            size="small"
            icon={<DownloadOutlined />}
            disabled={!r.exportable}
            loading={exportFile.isPending && exportFile.variables?.key === r.key}
            onClick={() => exportFile.mutate(r)}
          >
            내보내기
          </Button>
        </Tooltip>
      ),
    },
  ]
  return (
    <Flex vertical gap={12}>
      <PageTitle />
      {data?.data_kind === 'synthetic' && (
        <SyntheticNote text="이 환경의 학습 데이터는 가상 데이터로 만든 것입니다. 실제 성능을 뜻하지 않습니다." />
      )}
      <HelpNote>
        [가정] 사람이 확정하거나 고친 값이 쌓여 학습 데이터가 됩니다. 도면 값은 "객체 인식 결과 관리"에서 확정·수정한 칸, 견적·원가 짝은 실제 원가가
        들어온 견적 이력입니다. 내보낼 때마다 종류별 버전 번호가 1씩 늘고 행 수와 파일 확인값이 기록됩니다(파일은 서버에 보관하지 않습니다).
      </HelpNote>
      {query.isPending && <Spin />}
      {query.isError && <Alert type="error" showIcon title={errorMessage(query.error)} />}
      {exportFile.isError && <Alert type="error" showIcon title={errorMessage(exportFile.error)} />}
      {data && (
        <>
          <Table<TrainingKind> rowKey="key" size="small" pagination={false} dataSource={data.kinds} columns={columns} scroll={{ x: 'max-content' }} />
          <Card size="small" title="내보내기 기록(최근 30건)">
            <Table<TrainingExportRecord>
              rowKey="id"
              size="small"
              pagination={false}
              dataSource={data.exports}
              columns={HISTORY_COLUMNS}
              scroll={{ x: 'max-content' }}
              locale={{ emptyText: '아직 내보낸 적이 없습니다.' }}
            />
          </Card>
        </>
      )}
    </Flex>
  )
}
