// SHP-03 검사결과관리: 검사 결과 등록·조회와 출하가 막혀 있는 제작 건.
// 검사 종류는 서버가 회사 설정에서 보낸다. 수정·삭제는 없다(재검사는 새로 등록, 가장 최근 결과로 판단).
import { PlusOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, DatePicker, Flex, Form, Input, Modal, Radio, Segmented, Select, Table, Tag } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { BlockedOrder, InspectionPage, InspectionRecord } from '../api/types'
import { useMe } from '../auth/context'
import { dueDatesHidden, manyWorkOrders, orderRowKey, productLabel, word } from '../auth/companyWords'
import { CaseInspections } from '../components/CaseInspections'
import { HelpNote } from '../components/HelpNote'
import { ListSummary } from '../components/ListSummary'
import { PageTitle } from '../components/PageTitle'

const PAGE_SIZE = 20
type ResultFilter = 'all' | 'pass' | 'fail'

interface InspectionForm {
  inspection_type: string
  target_no: string
  result: 'pass' | 'fail'
  inspected_at: Dayjs
  inspector?: string
  details?: string
}

function dateTime(value: string): string {
  return new Date(value).toLocaleString('sv-SE', { dateStyle: 'short', timeStyle: 'short' })
}

function ResultTag({ result }: { result: 'pass' | 'fail' }) {
  return result === 'pass' ? <Tag color="green">합격</Tag> : <Tag color="red">불합격</Tag>
}

export function InspectionsPage() {
  const me = useMe()
  const canWrite = me.actions.includes('inspection.write')
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [form] = Form.useForm<InspectionForm>()
  const [page, setPage] = useState(1)
  const [keyword, setKeyword] = useState('')
  const [result, setResult] = useState<ResultFilter>('all')
  const [kind, setKind] = useState<string | undefined>(undefined)
  const [open, setOpen] = useState(false)
  const chosenType = Form.useWatch('inspection_type', form)

  // 화면 위 요약에서 고른 조건(없으면 null). 고르면 찾는 말·종류·결과 고르기는 처음으로 돌아간다
  const [focus, setFocus] = useState<string | null>(null)
  // 찾는 말 칸을 화면이 바꿀 때만 새로 그린다(사람이 칠 때는 그대로 둔다)
  const [searchKey, setSearchKey] = useState(0)
  const pickFocus = (next: string | null) => {
    setFocus(next)
    setKeyword('')
    setSearchKey((n) => n + 1)
    setResult('all')
    setKind(undefined)
    setPage(1)
  }

  const inspections = useQuery({
    queryKey: ['shp', 'inspections', page, keyword, result, kind, focus],
    queryFn: () =>
      apiFetch<InspectionPage>('/shp/inspections', {
        query: {
          page,
          page_size: PAGE_SIZE,
          result,
          ...(focus ? { focus } : {}),
          ...(keyword ? { q: keyword } : {}),
          ...(kind ? { inspection_type: kind } : {}),
        },
      }),
    placeholderData: keepPreviousData,
  })
  const blocked = useQuery({
    queryKey: ['shp', 'blocked-orders'],
    queryFn: () => apiFetch<BlockedOrder[]>('/shp/blocked-orders'),
  })
  const types = inspections.data?.types ?? []
  const required = types.filter((t) => t.required_for_shipment)
  const target = types.find((t) => t.code === chosenType)?.target

  const save = useMutation({
    mutationFn: (values: InspectionForm) =>
      apiFetch<InspectionRecord>('/shp/inspections', {
        method: 'POST',
        body: {
          inspection_type: values.inspection_type,
          target_no: values.target_no,
          result: values.result,
          inspected_at: values.inspected_at.toISOString(),
          inspector: values.inspector?.trim() ? values.inspector.trim() : null,
          details: values.details?.trim() ? values.details.trim() : null,
        },
      }),
    onSuccess: (record) => {
      message.success(`저장했습니다. ${record.inspection_name} ${record.target_no}`)
      setOpen(false)
      void queryClient.invalidateQueries({ queryKey: ['shp'] })
      void queryClient.invalidateQueries({ queryKey: ['inb'] })
    },
  })

  const columns: TableColumnsType<InspectionRecord> = [
    { title: '검사 시각', render: (_, r) => dateTime(r.inspected_at) },
    { title: '검사', dataIndex: 'inspection_name' },
    { title: '대상', render: (_, r) => (r.target === 'material_lot' ? '원자재 LOT' : word('production_order')) },
    { title: '대상 번호', dataIndex: 'target_no' },
    { title: '품목', dataIndex: 'target_description' },
    { title: '결과', render: (_, r) => <ResultTag result={r.result} /> },
    { title: '검사자', render: (_, r) => r.inspector ?? '-' },
    // 현장에서 넣은 측정값과 측정기도 함께 보인다
    {
      title: '내용',
      render: (_, r) => [...r.measurements, r.instrument ? `측정기 ${r.instrument}` : '', r.details ?? ''].filter(Boolean).join(' · ') || '-',
    },
  ]

  return (
    <Flex vertical gap={12}>
      <PageTitle />
      {canWrite && me.site_quotes && <CaseInspections types={types} />}
      <ListSummary screen="inspections" scope="shp" focus={focus} onFocus={pickFocus} />
      {required.length > 0 && (
        <HelpNote>
          [가정] {required.map((t) => t.name).join(', ')}의 가장 최근 결과가 모두 합격인 {word('production_order')}만 출하 완료를 넣을 수
          있습니다. 재검사는 새로 등록합니다(수정·삭제 없음).
        </HelpNote>
      )}
      <Card size="small" title={`출하가 막혀 있는 ${word('production_order')} ${blocked.data?.length ?? 0}건`}>
        {blocked.isError && <Alert type="error" showIcon title={errorMessage(blocked.error)} />}
        <Table<BlockedOrder>
          rowKey={orderRowKey}
          size="small"
          pagination={false}
          loading={blocked.isFetching}
          dataSource={blocked.data}
          locale={{ emptyText: `검사를 받았는데 출하가 막혀 있는 ${word('production_order')}이 없습니다.` }}
          columns={[
            { title: '수주번호', dataIndex: 'order_no' },
            // 수주 1건에 만드는 일이 여러 건인 회사만 작업지시번호 열을 보인다
            ...(manyWorkOrders()
              ? [{ title: '작업지시', render: (_: unknown, r: BlockedOrder) => r.work_order_no ?? '없음' }]
              : []),
            { title: productLabel(), dataIndex: 'product_name' },
            { title: '고객사', dataIndex: 'customer_name' },
            { title: '납기', hidden: dueDatesHidden(), render: (_, r) => r.due_date ?? '없음' },
            {
              title: '합격하지 않은 검사',
              render: (_, r) =>
                r.missing_inspections.map((name) => (
                  <Tag key={name} color={r.failed_inspections.includes(name) ? 'red' : 'default'}>
                    {name} {r.failed_inspections.includes(name) ? '불합격' : '검사 전'}
                  </Tag>
                )),
            },
          ]}
        />
      </Card>
      <Flex gap={8} wrap align="center">
        <Input.Search
          key={searchKey}
          allowClear
          defaultValue={keyword}
          placeholder="원자재 LOT 번호·수주번호·검사자"
          style={{ width: 300 }}
          onSearch={(value) => {
            setKeyword(value.trim())
            setPage(1)
          }}
        />
        <Select
          allowClear
          placeholder="검사 종류"
          style={{ width: 160 }}
          value={kind}
          options={types.map((t) => ({ value: t.code, label: t.name }))}
          onChange={(value) => {
            setKind(value)
            setPage(1)
          }}
        />
        <Segmented<ResultFilter>
          value={result}
          options={[
            { value: 'all', label: '전체' },
            { value: 'pass', label: '합격' },
            { value: 'fail', label: '불합격' },
          ]}
          onChange={(value) => {
            setResult(value)
            setPage(1)
          }}
        />
        {canWrite && (
          <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)}>
            검사 결과 등록
          </Button>
        )}
      </Flex>
      {inspections.isError && <Alert type="error" showIcon title={errorMessage(inspections.error)} />}
      <Table<InspectionRecord>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={inspections.data?.items}
        loading={inspections.isFetching}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: '검사 결과가 없습니다.' }}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: inspections.data?.total ?? 0,
          showSizeChanger: false,
          showTotal: (total) => `총 ${total}건`,
          onChange: setPage,
        }}
      />
      <Modal
        open={open}
        title="검사 결과 등록"
        footer={null}
        onCancel={() => setOpen(false)}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && (
          <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />
        )}
        <Form<InspectionForm>
          form={form}
          layout="vertical"
          preserve={false}
          initialValues={{ result: 'pass', inspected_at: dayjs() }}
          onFinish={(values) => save.mutate(values)}
        >
          <Form.Item label="검사 종류" name="inspection_type" rules={[{ required: true, message: '검사 종류를 고르세요.' }]}>
            <Select
              options={types.map((t) => ({
                value: t.code,
                label: `${t.name} (${t.target === 'material_lot' ? '원자재 LOT' : word('production_order')}${t.required_for_shipment ? ', 출하 필수' : ''})`,
              }))}
            />
          </Form.Item>
          <Form.Item
            label={target === 'material_lot' ? '원자재 LOT 번호' : target === 'production_order' ? '수주번호' : '대상 번호'}
            name="target_no"
            extra="번호가 정확히 일치해야 합니다."
            rules={[{ required: true, whitespace: true, max: 50 }]}
          >
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item label="결과" name="result" rules={[{ required: true }]}>
            <Radio.Group
              options={[
                { value: 'pass', label: '합격' },
                { value: 'fail', label: '불합격' },
              ]}
            />
          </Form.Item>
          <Form.Item label="검사 시각" name="inspected_at" rules={[{ required: true }]}>
            <DatePicker showTime format="YYYY-MM-DD HH:mm" />
          </Form.Item>
          <Form.Item label="검사자" name="inspector" rules={[{ max: 100 }]}>
            <Input />
          </Form.Item>
          <Form.Item label="내용" name="details" rules={[{ max: 500 }]}>
            <Input.TextArea rows={2} placeholder="불합격이면 사유" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            저장
          </Button>
        </Form>
      </Modal>
    </Flex>
  )
}
