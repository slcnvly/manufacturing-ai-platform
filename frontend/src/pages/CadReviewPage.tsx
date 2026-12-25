// QTE-02 객체 인식 결과 관리: 도면 미리보기(SVG) + 추출 Feature 검토·수정·확정, 수정 이력.
// 수정 이력은 골든 데이터 후보다. 사람이 고친·확정한 값은 재처리해도 바뀌지 않는다.
// BOM 생성(QTE-04)에 필요한 Feature를 모두 확정해야 "BOM 준비 완료"가 된다.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  Alert,
  App,
  Button,
  Card,
  Descriptions,
  Empty,
  Flex,
  Input,
  Modal,
  Popover,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
  Typography,
} from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs from 'dayjs'
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'
import { accountName } from '../api/account'
import { apiFetch, apiFetchBlob, errorMessage } from '../api/client'
import type { AutodeskStatus, CadFeature, CadFeatureEdit, CadFileDetail, CadFileSummary, CadMethodChoice, Page } from '../api/types'
import { useMe } from '../auth/context'
import { PageTitle } from '../components/PageTitle'
import { AutodeskCompareTab } from './AutodeskCompareTab'
import { autodeskShown } from './autodeskLabels'
import { CAD_KEY, JOB_STATUS } from './CadAnalysisPage'

const STATUS: Record<string, { text: string; color: string }> = {
  suggested: { text: '제안', color: 'blue' },
  missing: { text: '없음', color: 'default' },
  edited: { text: '수정', color: 'gold' },
  confirmed: { text: '확정', color: 'green' },
  not_applicable: { text: '해당 없음', color: 'default' },
}
const AGREEMENT: Record<string, { text: string; color: string }> = {
  agree: { text: '두 값 같음', color: 'green' },
  differ: { text: '두 값 다름', color: 'red' },
  rule_only: { text: '규칙만 찾음', color: 'default' },
  vision_only: { text: 'Vision만 찾음', color: 'default' },
  none: { text: '둘 다 없음', color: 'default' },
}
const METHOD_OPTIONS = [
  { value: 'rule', label: '규칙이 맞음' },
  { value: 'vision', label: 'Vision이 맞음' },
  { value: 'both', label: '둘 다 맞음' },
  { value: 'neither', label: '둘 다 틀림' },
]
const VISION_REASONS: Record<string, string> = {
  disabled: 'Vision이 꺼져 있습니다',
  no_key: 'OpenAI API 키가 없습니다',
  no_model: 'Vision 모델이 설정되지 않았습니다',
  environment: '이 데이터 환경에서는 Vision을 부르지 않습니다',
  daily_limit: '오늘의 Vision 호출 한도에 도달했습니다',
  no_images: '도면을 그림으로 그리지 못했습니다',
}

function visionSummary(vision: CadFileDetail['vision']): string {
  if (vision === null) {
    return '기록 없음(규칙 결과만 있습니다)'
  }
  if (vision.status === 'ok') {
    const cost = vision.cost_usd === null ? '' : ` · 비용 ${Number(vision.cost_usd).toFixed(4)} USD`
    return `${vision.model} · 그림 ${vision.image_count}장${cost} · ${dayjs(vision.created_at).format('YYYY-MM-DD HH:mm')}`
  }
  if (vision.status === 'skipped') {
    return `부르지 않음: ${VISION_REASONS[vision.reason ?? ''] ?? vision.reason ?? ''}(규칙 결과만 있습니다)`
  }
  return `호출 실패(${vision.reason ?? ''}). 규칙 결과만 있습니다. "다시 처리"를 누르면 다시 부릅니다.`
}
const SOURCE: Record<string, string> = {
  dxf_attrib: '블록 속성',
  table_cell: '표 칸',
  dimension: '치수',
  text_rule: '텍스트 규칙',
  filename: '파일명',
  mapping: '20 도면 매핑',
  manual: '사람 입력',
  vision: 'Vision(그림 읽기)',
}
const CONFIDENCE: Record<string, { text: string; color: string }> = {
  high: { text: '높음', color: 'green' },
  medium: { text: '중간', color: 'blue' },
  low: { text: '낮음', color: 'orange' },
  none: { text: '-', color: 'default' },
}

function Preview({ file }: { file: CadFileDetail }) {
  const [url, setUrl] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const hasPreview = file.extraction?.has_preview === true
  useEffect(() => {
    if (!hasPreview) {
      return undefined
    }
    let objectUrl: string | null = null
    let alive = true
    apiFetchBlob(`/qte/cad-files/${file.id}/preview`)
      .then((blob) => {
        objectUrl = URL.createObjectURL(blob)
        if (alive) setUrl(objectUrl)
      })
      .catch((e: unknown) => alive && setError(errorMessage(e)))
    return () => {
      alive = false
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [file.id, hasPreview, file.job.finished_at])
  if (!hasPreview) {
    return <Empty description={file.extraction?.preview_note ?? '미리보기 없음'} />
  }
  if (error) {
    return <Alert type="error" showIcon title={error} />
  }
  // SVG는 <img>로만 보여준다(스크립트 실행 안 됨). 서버도 CSP 헤더로 막는다.
  return url ? (
    <img src={url} alt="도면 미리보기" style={{ width: '100%', maxHeight: 640, objectFit: 'contain', background: '#fff' }} />
  ) : (
    <Card loading size="small" />
  )
}

function EditHistory({ fileId, feature, onClose }: { fileId: number; feature: CadFeature; onClose: () => void }) {
  const edits = useQuery({
    queryKey: [...CAD_KEY, fileId, 'edits', feature.name],
    queryFn: () => apiFetch<CadFeatureEdit[]>(`/qte/cad-files/${fileId}/features/${feature.name}/edits`),
  })
  return (
    <Modal open title={`${feature.label} 수정 이력`} onCancel={onClose} footer={null} width={720}>
      {edits.isError && <Alert type="error" showIcon title={errorMessage(edits.error)} />}
      <Table<CadFeatureEdit>
        rowKey={(e) => e.edited_at + (e.edited_by_login_id ?? '')}
        size="small"
        loading={edits.isPending}
        dataSource={edits.data}
        pagination={false}
        locale={{ emptyText: '수정 이력이 없습니다.' }}
        columns={[
          { title: '시각', dataIndex: 'edited_at', render: (v: string) => dayjs(v).format('YYYY-MM-DD HH:mm:ss') },
          { title: '수정자', key: 'edited_by', render: (_, e) => accountName(e.edited_by_login_id ?? '-') },
          { title: '전', key: 'before', render: (_, e) => `${e.before.value ?? '(빈 값)'} · ${STATUS[e.before.status]?.text ?? e.before.status}` },
          { title: '후', key: 'after', render: (_, e) => `${e.after.value ?? '(빈 값)'} · ${STATUS[e.after.status]?.text ?? e.after.status}` },
          { title: '메모', dataIndex: 'comment' },
        ]}
      />
    </Modal>
  )
}

function ValueEditor({ feature, value, onChange }: { feature: CadFeature; value: string; onChange: (v: string) => void }) {
  if (feature.kind === 'yn') {
    return (
      <Select
        style={{ width: 100 }}
        value={value || undefined}
        onChange={onChange}
        options={[
          { value: 'Y', label: 'Y' },
          { value: 'N', label: 'N' },
        ]}
      />
    )
  }
  return (
    <Input
      style={{ width: 180 }}
      value={value}
      onChange={(e) => onChange(e.target.value)}
      suffix={feature.unit ?? undefined}
      placeholder="(빈 값)"
    />
  )
}

function FeatureTable({ file, canWrite }: { file: CadFileDetail; canWrite: boolean }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [history, setHistory] = useState<CadFeature | null>(null)
  const update = useMutation({
    mutationFn: (args: { name: string; value?: string; confirm: boolean; method?: CadMethodChoice }) =>
      apiFetch<CadFileDetail>(`/qte/cad-files/${file.id}/features/${args.name}`, {
        method: 'PATCH',
        body: {
          value: args.value ?? null,
          set_value: args.value !== undefined,
          confirm: args.confirm,
          ...(args.method ? { method_choice: args.method } : {}),
        },
      }),
    onSuccess: (body, args) => {
      queryClient.setQueryData([...CAD_KEY, file.id], body)
      setDrafts((d) => {
        const next = { ...d }
        delete next[args.name]
        return next
      })
      message.success(args.confirm ? '확정했습니다.' : args.method ? '맞은 방법을 기록했습니다.' : '저장했습니다.')
      void queryClient.invalidateQueries({ queryKey: [...CAD_KEY, 'list'] })
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  const editable = canWrite && file.job.status === 'succeeded'

  const columns: TableColumnsType<CadFeature> = [
    {
      title: 'Feature',
      key: 'label',
      width: 160,
      render: (_, f) => (
        <Space orientation="vertical" size={0}>
          <Typography.Text strong>{f.label}</Typography.Text>
          {f.required_for_bom && <Tag color="purple">BOM 필수</Tag>}
        </Space>
      ),
    },
    {
      title: '값',
      key: 'value',
      width: 260,
      render: (_, f) => {
        const draft = drafts[f.name]
        if (!editable) {
          return f.value ?? <Typography.Text type="secondary">(빈 값)</Typography.Text>
        }
        return (
          <ValueEditor
            feature={f}
            value={draft ?? f.value ?? ''}
            onChange={(v) => setDrafts((d) => ({ ...d, [f.name]: v }))}
          />
        )
      },
    },
    {
      title: '상태',
      key: 'status',
      width: 110,
      render: (_, f) => (
        <Space orientation="vertical" size={2}>
          <Tag color={STATUS[f.status].color}>{STATUS[f.status].text}</Tag>
          {f.needs_review && <Tag color="red">확인 필요</Tag>}
        </Space>
      ),
    },
    {
      title: '규칙 값 / Vision 값',
      key: 'methods',
      width: 250,
      render: (_, f) => {
        if (f.agreement === null) {
          // Vision 결과가 없는 항목(Vision이 읽지 않는 항목이거나 Vision을 부르지 못했다)
          return (
            <Typography.Text type="secondary">
              규칙 {f.rule_value ?? '(없음)'} · Vision 없음
            </Typography.Text>
          )
        }
        return (
          <Space orientation="vertical" size={2}>
            <Flex gap={4} wrap>
              <Button size="small" disabled={!editable || f.rule_value === null} onClick={() => setDrafts((d) => ({ ...d, [f.name]: f.rule_value ?? '' }))}>
                규칙 {f.rule_value ?? '(없음)'}
              </Button>
              <Button size="small" disabled={!editable || f.vision_value === null} onClick={() => setDrafts((d) => ({ ...d, [f.name]: f.vision_value ?? '' }))}>
                Vision {f.vision_value ?? '(없음)'}
              </Button>
            </Flex>
            <Flex gap={4} wrap align="center">
              <Tag color={AGREEMENT[f.agreement].color}>{AGREEMENT[f.agreement].text}</Tag>
              {f.vision_where && <Typography.Text type="secondary">Vision 근거: {f.vision_where}</Typography.Text>}
            </Flex>
            <Select
              size="small"
              style={{ width: 150 }}
              placeholder="맞은 방법 고르기"
              aria-label={`${f.label} 맞은 방법`}
              disabled={!editable}
              value={f.method_choice ?? undefined}
              options={METHOD_OPTIONS}
              onChange={(method: CadMethodChoice) => update.mutate({ name: f.name, confirm: false, method })}
            />
          </Space>
        )
      },
    },
    {
      title: '출처·신뢰도',
      key: 'source',
      width: 150,
      render: (_, f) => (
        <Space orientation="vertical" size={0}>
          <span>{f.source ? SOURCE[f.source] ?? f.source : '-'}</span>
          {f.confidence && <Tag color={CONFIDENCE[f.confidence].color}>신뢰도 {CONFIDENCE[f.confidence].text}</Tag>}
        </Space>
      ),
    },
    {
      title: '근거·후보',
      key: 'evidence',
      render: (_, f) => (
        <Space orientation="vertical" size={2}>
          {f.evidence.slice(0, 2).map((e, i) => (
            <Typography.Text key={i} type="secondary" ellipsis style={{ maxWidth: 320 }}>
              {e.text}
              {e.x !== undefined ? ` (x ${e.x}, y ${e.y})` : ''}
            </Typography.Text>
          ))}
          {f.candidates.length > 1 && (
            <Popover
              title="다른 후보(출현 횟수)"
              content={
                <Flex vertical gap={4}>
                  {f.candidates.map((c) => (
                    <Button
                      key={c.value}
                      size="small"
                      disabled={!editable}
                      onClick={() => setDrafts((d) => ({ ...d, [f.name]: c.value }))}
                    >
                      {c.value} ({c.count})
                    </Button>
                  ))}
                </Flex>
              }
            >
              <Button size="small" type="link">
                후보 {f.candidates.length}개
              </Button>
            </Popover>
          )}
        </Space>
      ),
    },
    {
      title: '',
      key: 'actions',
      width: 210,
      render: (_, f) => {
        const draft = drafts[f.name]
        const changed = draft !== undefined && draft !== (f.value ?? '')
        return (
          <Flex gap={4} wrap>
            {editable && (
              <>
                <Button size="small" disabled={!changed} loading={update.isPending} onClick={() => update.mutate({ name: f.name, value: draft, confirm: false })}>
                  저장
                </Button>
                <Button
                  size="small"
                  type="primary"
                  disabled={f.status === 'confirmed' && !changed}
                  loading={update.isPending}
                  onClick={() => update.mutate({ name: f.name, value: changed ? draft : undefined, confirm: true })}
                >
                  확정
                </Button>
              </>
            )}
            <Button size="small" type="link" disabled={f.edit_count === 0} onClick={() => setHistory(f)}>
              이력 {f.edit_count}
            </Button>
          </Flex>
        )
      },
    },
  ]
  return (
    <>
      <Table<CadFeature> rowKey="name" size="small" columns={columns} dataSource={file.features} pagination={false} scroll={{ x: 'max-content' }} />
      {history && <EditHistory fileId={file.id} feature={history} onClose={() => setHistory(null)} />}
    </>
  )
}

export function CadReviewPage() {
  const me = useMe()
  const canWrite = me.permissions.QTE === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [params, setParams] = useSearchParams()
  const fileId = Number(params.get('file')) || null
  const files = useQuery({
    queryKey: [...CAD_KEY, 'list', 'select'],
    queryFn: () => apiFetch<Page<CadFileSummary>>('/qte/cad-files', { query: { page_size: 100 } }),
  })
  const detail = useQuery({
    queryKey: [...CAD_KEY, fileId],
    queryFn: () => apiFetch<CadFileDetail>(`/qte/cad-files/${fileId}`),
    enabled: fileId !== null,
    refetchInterval: (query) => {
      const status = query.state.data?.job.status
      return status === 'queued' || status === 'running' ? 3000 : false
    },
  })
  const reprocess = useMutation({
    mutationFn: () => apiFetch<CadFileDetail>(`/qte/cad-files/${fileId}/reprocess`, { method: 'POST' }),
    onSuccess: (body) => {
      queryClient.setQueryData([...CAD_KEY, fileId], body)
      message.success('다시 처리하도록 대기열에 넣었습니다. 사람이 고친·확정한 값은 유지됩니다.')
    },
    onError: (e) => message.error(errorMessage(e)),
  })
  // 이 기능을 켜지 않았거나 키가 없는 곳에서는 탭을 두지 않는다
  const autodesk = useQuery({
    queryKey: ['qte', 'autodesk', 'status'],
    queryFn: () => apiFetch<AutodeskStatus>('/qte/autodesk/status'),
  })
  const offersAutodesk = autodesk.data !== undefined && autodeskShown(autodesk.data.reason)
  const f = detail.data
  const preview = f?.job.status === 'succeeded' ? <Preview file={f} /> : <Empty description="처리가 끝나면 보입니다." />

  return (
    <>
      <PageTitle spaced />
      <Flex vertical gap={16}>
        <Select
          showSearch
          placeholder="도면 선택"
          style={{ maxWidth: 560 }}
          value={fileId ?? undefined}
          optionFilterProp="label"
          onChange={(id: number) => setParams({ file: String(id) })}
          options={files.data?.items.map((item) => ({
            value: item.id,
            label: `#${item.id} ${item.file_name}${item.drawing_no ? ` · ${item.drawing_no}` : ''} (${JOB_STATUS[item.job_status].text})`,
          }))}
        />
        {fileId === null && <Alert type="info" showIcon title="검토할 도면을 고르세요. 도면은 도면 올리기 화면에서 올립니다." />}
        {detail.isError && <Alert type="error" showIcon title={errorMessage(detail.error)} />}
        {f && (
          <>
            <Card
              size="small"
              title={`도면 #${f.id} ${f.file_name}`}
              extra={
                canWrite &&
                (f.job.status === 'failed' || f.job.status === 'succeeded') && (
                  <Button loading={reprocess.isPending} onClick={() => reprocess.mutate()}>
                    다시 처리
                  </Button>
                )
              }
            >
              <Descriptions
                size="small"
                bordered
                column={{ xs: 1, md: 2, xl: 3 }}
                items={[
                  { key: 'format', label: '형식', children: `${f.file_format.toUpperCase()} ${f.dwg_version ?? ''}` },
                  { key: 'status', label: '처리', children: <Tag color={JOB_STATUS[f.job.status].color}>{JOB_STATUS[f.job.status].text}</Tag> },
                  {
                    key: 'time',
                    label: '처리 시간·최대 메모리',
                    children: [
                      f.job.convert_ms !== null ? `변환 ${f.job.convert_ms}ms · ${Math.round((f.job.convert_peak_rss_kb ?? 0) / 1024)}MB` : null,
                      f.job.extract_ms !== null ? `추출 ${f.job.extract_ms}ms · ${Math.round((f.job.extract_peak_rss_kb ?? 0) / 1024)}MB` : null,
                    ]
                      .filter(Boolean)
                      .join(' / ') || '-',
                  },
                  {
                    key: 'stats',
                    label: '구조',
                    children: f.extraction
                      ? `텍스트 ${f.extraction.text_count} · 치수 ${f.extraction.dimension_count} · 레이어 ${f.extraction.layer_count} · ${f.extraction.dxf_version ?? ''}`
                      : '-',
                  },
                  { key: 'warn', label: '경고', children: f.extraction?.warnings.join(', ') || '-' },
                  {
                    key: 'kind',
                    label: '도면 종류(Vision)',
                    children: f.extraction?.drawing_kind_name ?? '분류 안 됨',
                  },
                  { key: 'vision', label: 'Vision 호출', children: visionSummary(f.vision) },
                ]}
              />
              {f.job.error_message && <Alert style={{ marginTop: 8 }} type="error" showIcon title={f.job.error_message} />}
            </Card>
            {f.job.status === 'succeeded' && (
              <Alert
                type={f.bom_ready ? 'success' : 'warning'}
                showIcon
                title={
                  f.bom_ready
                    ? 'BOM 생성에 필요한 Feature를 모두 확정했습니다.'
                    : `BOM 생성 전에 확정할 Feature: ${f.missing_for_bom.join(', ')}`
                }
              />
            )}
            <Tabs
              destroyOnHidden
              items={[
                {
                  key: 'review',
                  label: '값 검토',
                  children: (
                    <Flex gap={16} wrap align="flex-start">
                      <Card size="small" title="미리보기" style={{ flex: '1 1 420px', minWidth: 320 }}>
                        {preview}
                      </Card>
                      <Card size="small" title="Feature 검토·수정" style={{ flex: '2 1 640px', minWidth: 320 }}>
                        <Typography.Paragraph type="secondary" style={{ marginBottom: 8 }}>
                          값은 두 가지 방법으로 읽습니다. 규칙 = 도면 파일 속 글자·표를 프로그램으로 읽은 값, Vision = 도면을 그림으로
                          바꿔 AI가 읽은 값. 둘이 같으면 신뢰도를 올리고, 다르면 "확인 필요"로 표시합니다(값은 규칙 값을 둡니다).
                          높이는 Vision 값이 있어도 신뢰도 "낮음"입니다. 규칙·Vision 버튼을 누르면 그 값이 입력 칸에 들어가고, "맞은
                          방법"을 고르면 학습 데이터로 쌓입니다.
                        </Typography.Paragraph>
                        <FeatureTable file={f} canWrite={canWrite} />
                      </Card>
                    </Flex>
                  ),
                },
                ...(offersAutodesk
                  ? [
                      {
                        key: 'autodesk',
                        label: 'Autodesk 비교',
                        children: <AutodeskCompareTab fileId={f.id} canWrite={canWrite} preview={preview} />,
                      },
                    ]
                  : []),
              ]}
            />
          </>
        )}
      </Flex>
    </>
  )
}
