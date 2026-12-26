// SHP-02 LOT추적관리: 제품 LOT(또는 출하번호·수주번호)에서 거꾸로 출하 → 제작 건 → 공정 → 검사 → 원자재 LOT → 클레임. 읽기 전용.
// 번호를 직접 넣거나 출하 검색 결과에서 고른다. 단가·금액은 이 화면에 없다.
import { useQuery } from '@tanstack/react-query'
import { Alert, Card, Descriptions, Flex, Input, Table, Tag, Typography } from 'antd'
import { useState } from 'react'
import { Link } from 'react-router'
import { useMe } from '../auth/context'
import { ApiError, apiFetch, errorMessage } from '../api/client'
import type { LotTrace, ShipmentPage } from '../api/types'
import { dueDatesHidden, productLabel, word } from '../auth/companyWords'
import { ListSummary } from '../components/ListSummary'
import { PageTitle } from '../components/PageTitle'

const MATCHED: Record<LotTrace['matched_by'], string> = {
  product_lot: '제품 LOT 번호',
  shipment: '출하번호',
  work_order: '작업지시번호',
  order: '수주번호',
}

function dateTime(value: string | null): string {
  return value === null ? '-' : new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
}

function ResultTag({ result }: { result: 'pass' | 'fail' | null }) {
  if (result === null) return <Tag>검사 전</Tag>
  return result === 'pass' ? <Tag color="green">합격</Tag> : <Tag color="red">불합격</Tag>
}

// 번호와, 그 번호의 도면·견적서가 시스템에 있으면 그 화면으로 가는 링크(수주견적 메뉴 권한이 있을 때만).
function DocumentLink({
  text,
  fileId,
  path,
  linkText,
  canOpen,
}: {
  text: string | null
  fileId: number | null
  path: string
  linkText: string
  canOpen: boolean
}) {
  if (text === null) return <>없음</>
  if (fileId === null) return <>{text} (시스템에 없음)</>
  return (
    <>
      {text} {canOpen ? <Link to={`${path}?file=${fileId}`}>{linkText}</Link> : <Tag>시스템에 있음</Tag>}
    </>
  )
}

export function LotTracePage() {
  const me = useMe()
  const canOpenQuote = me.permissions.QTE !== undefined
  const [keyword, setKeyword] = useState('')
  // 진행 띠의 "LOT 추적 보기"로 오면 주소의 q(제품 LOT·수주번호)로 바로 추적한다
  const [key, setKey] = useState(() => new URLSearchParams(window.location.search).get('q') ?? '')

  // 화면 위 요약에서 고른 조건(없으면 null). 고르면 그 조건의 출하를 50건까지 보여 준다
  const [focus, setFocus] = useState<string | null>(null)
  const candidates = useQuery({
    queryKey: ['shp', 'trace-candidates', keyword, focus],
    queryFn: () =>
      apiFetch<ShipmentPage>('/shp/shipments', { query: focus ? { focus, page_size: 50 } : { q: keyword, page_size: 10 } }),
    // 찾기 전에는 최근 출하를 보여 준다(빈 화면으로 두지 않는다)
    enabled: key === '',
  })
  const numbers = useQuery({
    queryKey: ['prc', 'number-candidates', 'trace', keyword],
    queryFn: () =>
      apiFetch<{ items: { kind: string; number: string; label: string }[] }>('/prc/number-candidates', {
        query: { q: keyword, material_lots: 'false' },
      }),
    enabled: keyword.length >= 2 && key === '',
  })
  const unshipped = (numbers.data?.items ?? []).filter((c) => c.kind === 'order' || c.kind === 'work_order')
  const trace = useQuery({
    queryKey: ['shp', 'lot-trace', key],
    queryFn: () => apiFetch<LotTrace>('/shp/lot-trace', { query: { q: key } }),
    enabled: key !== '',
    retry: false,
  })
  const notFound = trace.error instanceof ApiError && trace.error.status === 404
  const data = trace.data

  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <ListSummary
        screen="lot_trace"
        scope="shp"
        focus={focus}
        onFocus={(next) => {
          setFocus(next)
          setKeyword('')
          setKey('')
        }}
      />
      <Flex gap={8} wrap>
        <Input.Search
          allowClear
          placeholder="제품 LOT·출하번호·수주번호·고객사(일부만 넣으면 출하 목록에서 고릅니다)"
          style={{ maxWidth: 560, flex: 1 }}
          onSearch={(value) => {
            setFocus(null)
            setKeyword(value.trim())
            setKey('')
          }}
        />
      </Flex>
      {candidates.isError && <Alert type="error" showIcon title={errorMessage(candidates.error)} />}
      {key === '' && (
        <Table
          rowKey="id"
          size="small"
          aria-label={keyword === '' ? '최근 출하' : '찾은 출하'}
          title={() => (keyword === '' ? '최근 출하(눌러서 추적). 다른 번호는 위에서 찾습니다.' : `"${keyword}"로 찾은 출하`)}
          loading={candidates.isFetching}
          dataSource={candidates.data?.items}
          pagination={false}
          locale={{
            emptyText:
              keyword === '' ? '등록한 출하가 아직 없습니다.' : `일치하는 출하가 없습니다. 출하 전인 ${word('production_order')}은 아래 버튼으로 수주번호를 그대로 조회하세요.`,
          }}
          footer={keyword === '' ? undefined : () => (
            <Flex vertical gap={4}>
              {/* 출하 전인 건은 출하 목록에 없다. 수주번호·작업지시번호의 일부로 찾은 후보를 여기서 고른다 */}
              {unshipped.length > 0 && (
                <Flex gap={8} wrap align="center" aria-label="번호 후보">
                  <Typography.Text type="secondary">이 글자가 들어간 수주·작업지시 번호:</Typography.Text>
                  {unshipped.map((c) => (
                    <Typography.Link key={`${c.kind}|${c.number}`} onClick={() => setKey(c.number)}>
                      {c.number} ({c.label})
                    </Typography.Link>
                  ))}
                </Flex>
              )}
              <Typography.Link onClick={() => setKey(keyword)}>
                "{keyword}"을(를) 번호 그대로 조회(제품 LOT·출하번호·수주번호가 정확히 일치해야 함)
              </Typography.Link>
            </Flex>
          )}
          onRow={(row) => ({ onClick: () => setKey(row.product_lot_no), style: { cursor: 'pointer' } })}
          columns={[
            { title: '제품 LOT(눌러서 추적)', dataIndex: 'product_lot_no' },
            { title: '출하번호', dataIndex: 'shipment_no' },
            { title: '수주번호', dataIndex: 'order_no' },
            { title: productLabel(), dataIndex: 'product_name' },
            { title: '고객사', dataIndex: 'customer_name' },
          ]}
        />
      )}
      {notFound && <Alert type="warning" showIcon title="제품 LOT·출하번호·수주번호 가운데 일치하는 것이 없습니다." />}
      {trace.isError && !notFound && <Alert type="error" showIcon title={errorMessage(trace.error)} />}
      {data && (
        <>
          <Card size="small" title={`출하와 ${word('production_order')} (${MATCHED[data.matched_by]}로 찾음)`}>
            <Descriptions size="small" column={{ xs: 1, md: 3 }}>
              <Descriptions.Item label="제품 LOT">{data.shipment?.product_lot_no ?? '출하 전'}</Descriptions.Item>
              <Descriptions.Item label="출하번호">{data.shipment?.shipment_no ?? '-'}</Descriptions.Item>
              <Descriptions.Item label="출하 완료">{dateTime(data.shipment?.shipped_at ?? null)}</Descriptions.Item>
              <Descriptions.Item label="수주번호">{data.order.order_no}</Descriptions.Item>
              <Descriptions.Item label="작업지시">{data.order.work_order_no ?? '없음'}</Descriptions.Item>
              <Descriptions.Item label="고객사">{data.order.customer_name}</Descriptions.Item>
              <Descriptions.Item label={productLabel()}>{data.order.product_name}</Descriptions.Item>
              <Descriptions.Item label="도면번호">
                {data.order.site_id !== null && data.order.drawing_file_id === null ? (
                  <>
                    {data.order.drawing_no ?? '없음'} {canOpenQuote && <Link to={`/qte-01?site=${data.order.site_id}`}>현장 도면 보기</Link>}
                  </>
                ) : (
                  <DocumentLink
                    text={data.order.drawing_no}
                    fileId={data.order.drawing_file_id}
                    path="/qte-02"
                    linkText="도면 보기"
                    canOpen={canOpenQuote}
                  />
                )}
              </Descriptions.Item>
              <Descriptions.Item label="견적번호">
                {data.order.estimate_id !== null ? (
                  <>
                    {data.order.quote_no ?? '없음'} {canOpenQuote && <Link to={`/qte-03?estimate=${data.order.estimate_id}`}>견적서 보기</Link>}
                  </>
                ) : (
                  <DocumentLink
                    text={data.order.quote_no}
                    fileId={data.order.quote_document_id === null ? null : data.order.drawing_file_id}
                    path="/qte-03"
                    linkText="견적 원가 보기"
                    canOpen={canOpenQuote}
                  />
                )}
              </Descriptions.Item>
              <Descriptions.Item label="견적 금액">
                {data.order.quote_document_id === null && data.order.estimate_id === null
                  ? '견적서 없음'
                  : !data.order.quote_amount_visible
                    ? '금액은 권한이 있는 역할에만 보입니다'
                    : data.order.estimate_total_amount !== null
                      ? `${Number(data.order.estimate_total_amount).toLocaleString('ko-KR')}원`
                    : data.order.quote_total_amount === null
                      ? '금액 없음(원가 불완전)'
                      : `${data.order.quote_total_amount}원`}
              </Descriptions.Item>
              <Descriptions.Item label="수주 확정">{dateTime(data.order.order_confirmed_at)}</Descriptions.Item>
              {!dueDatesHidden() && <Descriptions.Item label="납기">{data.order.due_date ?? '없음'}</Descriptions.Item>}
            </Descriptions>
          </Card>
          <Card size="small" title={`클레임 ${data.claims.length}건`}>
            <Table
              rowKey="claim_no"
              size="small"
              pagination={false}
              dataSource={data.claims}
              locale={{ emptyText: '접수된 클레임이 없습니다.' }}
              columns={[
                { title: '클레임 번호', dataIndex: 'claim_no' },
                { title: '접수일', dataIndex: 'received_on' },
                { title: '유형', dataIndex: 'claim_type_name' },
                { title: '내용', dataIndex: 'description' },
                { title: '원인 공정', render: (_, r) => r.cause_process_name ?? '미정' },
                { title: '상태', render: (_, r) => (r.status === 'open' ? <Tag color="red">처리 중</Tag> : <Tag>종결</Tag>) },
              ]}
            />
          </Card>
          <Card size="small" title="사용한 원자재 LOT">
            <Table
              rowKey="lot_no"
              size="small"
              pagination={false}
              scroll={{ x: 'max-content' }}
              dataSource={data.materials}
              locale={{ emptyText: `이 ${word('production_order')}에 연결된 원자재 LOT이 없습니다.` }}
              columns={[
                { title: '원자재 LOT', dataIndex: 'lot_no' },
                { title: '입고일', dataIndex: 'received_on' },
                { title: '공급처', dataIndex: 'supplier_name' },
                { title: '재질', dataIndex: 'material_grade' },
                { title: '규격', dataIndex: 'spec' },
                { title: '성적서 번호', render: (_, r) => r.mill_cert_no ?? '-' },
                { title: '입고검사', render: (_, r) => <ResultTag result={r.latest_inspection} /> },
                {
                  title: `같은 LOT을 쓴 다른 ${word('production_order')}`,
                  align: 'right',
                  render: (_, r) => `${r.other_order_count}건`,
                },
              ]}
            />
            <Typography.Text type="secondary">
              다른 {word('production_order')}의 목록과 영향 범위는 "입고재고관리 &gt; 원자재 이력조회"에서 원자재 LOT 번호로 봅니다.
            </Typography.Text>
          </Card>
          <Card size="small" title="검사 기록">
            <Table
              rowKey={(r) => `${r.inspection_type}-${r.inspected_at}-${r.result}`}
              size="small"
              pagination={false}
              dataSource={data.inspections}
              locale={{ emptyText: '검사 기록이 없습니다.' }}
              columns={[
                { title: '검사', dataIndex: 'inspection_name' },
                { title: '결과', render: (_, r) => <ResultTag result={r.result} /> },
                { title: '검사 시각', render: (_, r) => dateTime(r.inspected_at) },
                { title: '검사자', render: (_, r) => r.inspector ?? '-' },
                { title: '내용', render: (_, r) => r.details ?? '-' },
              ]}
            />
          </Card>
          <Card size="small" title="공정 실적">
            <Table
              rowKey="process_code"
              size="small"
              pagination={false}
              dataSource={data.processes}
              locale={{ emptyText: '공정 실적이 없습니다.' }}
              columns={[
                { title: '공정', render: (_, r) => `${r.process_code} ${r.process_name}` },
                { title: '구분', render: (_, r) => (r.is_outsourced ? <Tag color="purple">외주</Tag> : '사내') },
                { title: '시작', render: (_, r) => dateTime(r.started_at) },
                { title: '종료', render: (_, r) => dateTime(r.ended_at) },
                { title: '외주처', render: (_, r) => r.vendor_name ?? '-' },
              ]}
            />
          </Card>
        </>
      )}
    </Flex>
  )
}
