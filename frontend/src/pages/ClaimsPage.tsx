// SHP-04 클레임분석: 클레임 등록·수정·조회와 유형·고객사·원인 공정·월별 건수.
// 유형·공정 이름은 서버가 회사 설정에서 보낸다. 집계는 건수 표로 보여 준다(금액 없음).
import { EditOutlined, PlusOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Col, DatePicker, Flex, Form, Input, Modal, Row, Segmented, Select, Statistic, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { ClaimAnalysis, ClaimBucket, ClaimPage, ClaimRecord } from '../api/types'
import { productLabel } from '../auth/companyWords'
import { useMe } from '../auth/context'
import { HelpNote } from '../components/HelpNote'
import { ListSummary } from '../components/ListSummary'
import { PageTitle } from '../components/PageTitle'

const PAGE_SIZE = 20
type StateFilter = 'all' | 'open' | 'closed'

interface ClaimForm {
  claim_no?: string
  product_lot_no?: string
  received_on?: Dayjs
  claim_type: string
  description: string
  cause_process_code?: string | null
  status?: 'open' | 'closed'
}

function BucketTable({ title, rows, total }: { title: string; rows: ClaimBucket[]; total: number }) {
  return (
    <Card size="small" title={title}>
      <Table<ClaimBucket>
        rowKey="key"
        size="small"
        pagination={false}
        dataSource={rows}
        locale={{ emptyText: '클레임이 없습니다.' }}
        columns={[
          { title: '구분', dataIndex: 'name' },
          { title: '건수', dataIndex: 'count', align: 'right' },
          {
            title: '비율',
            align: 'right',
            render: (_, r) => (total === 0 ? '-' : `${((r.count * 100) / total).toFixed(1)}%`),
          },
        ]}
      />
    </Card>
  )
}

export function ClaimsPage() {
  const me = useMe()
  const canWrite = me.permissions.SHP === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState('')
  const [state, setState] = useState<StateFilter>('all')
  const [editing, setEditing] = useState<ClaimRecord | 'new' | null>(null)

  // 화면 위 요약에서 고른 조건(없으면 null). 고르면 찾는 말과 상태 고르기는 처음으로 돌아간다
  const [focus, setFocus] = useState<string | null>(null)
  // 찾는 말 칸을 화면이 바꿀 때만 새로 그린다(사람이 칠 때는 그대로 둔다)
  const [searchKey, setSearchKey] = useState(0)
  const pickFocus = (next: string | null) => {
    setFocus(next)
    setKeyword('')
    setSearchKey((n) => n + 1)
    setState('all')
    setPage(1)
  }

  const claims = useQuery({
    queryKey: ['shp', 'claims', page, keyword, state, focus],
    queryFn: () =>
      apiFetch<ClaimPage>('/shp/claims', {
        query: { page, page_size: PAGE_SIZE, state, ...(keyword ? { q: keyword } : {}), ...(focus ? { focus } : {}) },
      }),
    placeholderData: keepPreviousData,
  })
  const analysis = useQuery({
    queryKey: ['shp', 'claim-analysis'],
    queryFn: () => apiFetch<ClaimAnalysis>('/shp/claim-analysis'),
  })
  const stats = analysis.data

  const save = useMutation({
    mutationFn: (values: ClaimForm) =>
      editing === 'new' || editing === null
        ? apiFetch<ClaimRecord>('/shp/claims', {
            method: 'POST',
            body: {
              claim_no: values.claim_no?.trim() ? values.claim_no.trim() : null,
              product_lot_no: values.product_lot_no,
              received_on: values.received_on?.format('YYYY-MM-DD'),
              claim_type: values.claim_type,
              description: values.description,
              cause_process_code: values.cause_process_code ?? null,
            },
          })
        : apiFetch<ClaimRecord>(`/shp/claims/${editing.id}`, {
            method: 'PATCH',
            body: {
              claim_type: values.claim_type,
              description: values.description,
              cause_process_code: values.cause_process_code ?? null,
              status: values.status,
            },
          }),
    onSuccess: (claim) => {
      message.success(`저장했습니다. 클레임 ${claim.claim_no}`)
      setEditing(null)
      void queryClient.invalidateQueries({ queryKey: ['shp'] })
    },
  })

  const columns: TableColumnsType<ClaimRecord> = [
    { title: '클레임 번호', dataIndex: 'claim_no', fixed: 'left' },
    { title: '접수일', dataIndex: 'received_on' },
    { title: '고객사', dataIndex: 'customer_name' },
    { title: '제품 LOT', dataIndex: 'product_lot_no' },
    { title: '수주번호', dataIndex: 'order_no' },
    { title: productLabel(), dataIndex: 'product_name' },
    { title: '유형', dataIndex: 'claim_type_name' },
    { title: '내용', dataIndex: 'description' },
    { title: '원인 공정', render: (_, r) => r.cause_process_name ?? '미정' },
    { title: '상태', render: (_, r) => (r.status === 'open' ? <Tag color="red">처리 중</Tag> : <Tag>종결</Tag>) },
    ...(canWrite
      ? [
          {
            title: '',
            fixed: 'right' as const,
            render: (_: unknown, r: ClaimRecord) => (
              <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
                수정
              </Button>
            ),
          },
        ]
      : []),
  ]

  const initial: Partial<ClaimForm> =
    editing !== null && editing !== 'new'
      ? {
          claim_type: editing.claim_type,
          description: editing.description,
          cause_process_code: editing.cause_process_code,
          status: editing.status,
        }
      : { received_on: dayjs() }

  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <ListSummary
        screen="claims"
        scope="shp"
        focus={focus}
        onFocus={pickFocus}
        onOpen={(row) => {
          setFocus(null)
          setState('all')
          setKeyword(row.q)
          setSearchKey((n) => n + 1)
          setPage(1)
        }}
      />
      {analysis.isError &&<Alert type="error" showIcon title={errorMessage(analysis.error)} />}
      {stats && (
        <>
          <Card size="small">
            <Flex gap={32} wrap>
              <Statistic title="클레임" value={stats.claim_count} suffix="건" />
              <Statistic title="처리 중" value={stats.open_count} suffix="건" />
              <Statistic title="출하 완료" value={stats.shipped_count} suffix="건" />
              <Statistic
                title={
                  <>
                    클레임률{' '}
                    <HelpNote label="">
                      클레임률 = 클레임이 있는 출하 ÷ 출하 완료. 계산식은 [가정]입니다. 실제 정의가 확정되면 바뀝니다.
                    </HelpNote>
                  </>
                }
                value={stats.claim_rate ?? '값 없음'}
                suffix={stats.claim_rate === null ? undefined : '%'}
              />
            </Flex>
          </Card>
          <Row gutter={[12, 12]}>
            <Col xs={24} md={12} lg={6}>
              <BucketTable title="유형별" rows={stats.by_type} total={stats.claim_count} />
            </Col>
            <Col xs={24} md={12} lg={6}>
              <BucketTable title="원인 공정별" rows={stats.by_cause_process} total={stats.claim_count} />
            </Col>
            <Col xs={24} md={12} lg={6}>
              <BucketTable title="고객사별" rows={stats.by_customer} total={stats.claim_count} />
            </Col>
            <Col xs={24} md={12} lg={6}>
              <BucketTable title="접수 월별" rows={stats.monthly} total={stats.claim_count} />
            </Col>
          </Row>
        </>
      )}
      <Flex gap={8} wrap align="center">
        <Input.Search
          key={searchKey}
          allowClear
          defaultValue={keyword}
          placeholder="클레임 번호·제품 LOT·수주번호·고객사"
          style={{ width: 320 }}
          onSearch={(value) => {
            setKeyword(value.trim())
            setPage(1)
          }}
        />
        <Segmented<StateFilter>
          value={state}
          options={[
            { value: 'all', label: '전체' },
            { value: 'open', label: '처리 중' },
            { value: 'closed', label: '종결' },
          ]}
          onChange={(value) => {
            setState(value)
            setPage(1)
          }}
        />
        {canWrite && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setEditing('new')}>
            클레임 등록
          </Button>
        )}
      </Flex>
      {claims.isError && <Alert type="error" showIcon title={errorMessage(claims.error)} />}
      <Table<ClaimRecord>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={claims.data?.items}
        loading={claims.isFetching}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: '클레임이 없습니다.' }}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: claims.data?.total ?? 0,
          showSizeChanger: false,
          showTotal: (total) => `총 ${total}건`,
          onChange: setPage,
        }}
      />
      <Typography.Text type="secondary">
        원인을 따라가려면 제품 LOT 번호를 "출하물류관리 &gt; LOT추적관리"에 넣어 공정·검사·원자재 LOT을 봅니다.
      </Typography.Text>
      <Modal
        open={editing !== null}
        title={editing === 'new' ? '클레임 등록' : '클레임 수정'}
        footer={null}
        onCancel={() => setEditing(null)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && (
          <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />
        )}
        <Form<ClaimForm> layout="vertical" initialValues={initial} onFinish={(values) => save.mutate(values)}>
          {editing === 'new' ? (
            <>
              <Form.Item
                label="제품 LOT 번호"
                name="product_lot_no"
                extra="출하 완료된 제품 LOT 번호가 정확히 일치해야 합니다."
                rules={[{ required: true, whitespace: true, max: 50 }]}
              >
                <Input autoComplete="off" />
              </Form.Item>
              <Form.Item label="접수일" name="received_on" rules={[{ required: true }]}>
                <DatePicker />
              </Form.Item>
              <Form.Item
                label="클레임 번호"
                name="claim_no"
                extra="비워 두면 접수일 기준으로 자동 부여합니다."
                rules={[{ max: 50 }, { pattern: /^\S*$/, message: '공백 없이 입력하세요.' }]}
              >
                <Input autoComplete="off" placeholder="자동 부여" />
              </Form.Item>
            </>
          ) : (
            <Form.Item label="클레임 번호 / 제품 LOT" extra="번호·제품 LOT·접수일은 바꿀 수 없습니다.">
              <Input value={`${editing?.claim_no ?? ''} / ${editing?.product_lot_no ?? ''}`} disabled />
            </Form.Item>
          )}
          <Form.Item label="유형" name="claim_type" rules={[{ required: true, message: '유형을 고르세요.' }]}>
            <Select options={(claims.data?.types ?? []).map((t) => ({ value: t.code, label: t.name }))} />
          </Form.Item>
          <Form.Item label="내용" name="description" rules={[{ required: true, whitespace: true, max: 1000 }]}>
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item label="원인 공정" name="cause_process_code" extra="모르면 비워 둡니다(집계에서 '미정').">
            <Select
              allowClear
              options={(claims.data?.processes ?? []).map((p) => ({ value: p.code, label: `${p.code} ${p.name}` }))}
            />
          </Form.Item>
          {editing !== 'new' && (
            <Form.Item label="상태" name="status">
              <Select
                options={[
                  { value: 'open', label: '처리 중' },
                  { value: 'closed', label: '종결' },
                ]}
              />
            </Form.Item>
          )}
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            저장
          </Button>
        </Form>
      </Modal>
    </Flex>
  )
}
