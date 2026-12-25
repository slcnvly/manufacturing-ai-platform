// INB-01 입고관리: 원자재 입고 등록·수정·조회. 입고 1건 = 원자재 LOT 1개.
// LOT 번호를 비우면 서버가 부여한다. 단가는 서버가 권한 있는 역할에만 보낸다(price_visible).
import { EditOutlined, PlusOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, DatePicker, Flex, Form, Input, Modal, Select, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import dayjs, { type Dayjs } from 'dayjs'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { InboundPlan, InboundPlanList, MaterialLot, MaterialLotPage, SupplierOption } from '../api/types'
import { useMe } from '../auth/context'
import { word } from '../auth/companyWords'
import { LateSplit } from '../components/LateSplit'
import { ListSummary } from '../components/ListSummary'
import { PageTitle } from '../components/PageTitle'

const PAGE_SIZE = 20
const DECIMAL = /^\d+(\.\d+)?$/

interface LotForm {
  lot_no?: string
  received_on: Dayjs
  supplier_id: number
  material_grade: string
  spec: string
  weight_kg: string
  unit_price?: string
  mill_cert_no?: string
  heat_no?: string
  remarks?: string
}

function blankToNull(value: string | undefined): string | null {
  const trimmed = value?.trim() ?? ''
  return trimmed === '' ? null : trimmed
}

function payloadOf(values: LotForm, priceVisible: boolean, heatVisible: boolean, isNew: boolean) {
  return {
    ...(isNew ? { lot_no: blankToNull(values.lot_no) } : {}),
    received_on: values.received_on.format('YYYY-MM-DD'),
    supplier_id: values.supplier_id,
    material_grade: values.material_grade,
    spec: values.spec,
    weight_kg: values.weight_kg,
    ...(priceVisible ? { unit_price: blankToNull(values.unit_price) } : {}),
    mill_cert_no: blankToNull(values.mill_cert_no),
    ...(heatVisible ? { heat_no: blankToNull(values.heat_no) } : {}),
    remarks: blankToNull(values.remarks),
  }
}

function InspectionTag({ result }: { result: MaterialLot['latest_inspection'] }) {
  if (result === null) return <Tag>검사 전</Tag>
  return result === 'pass' ? <Tag color="green">합격</Tag> : <Tag color="red">불합격</Tag>
}

export function ReceiptsPage() {
  const me = useMe()
  const canWrite = me.permissions.INB === 'write'
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [page, setPage] = useState(1)
  // 첫 화면에서 오면 주소의 q(LOT 번호)로 바로 찾고, new=1이면 입고 등록 창이 열려 있다
  const [query] = useState(() => new URLSearchParams(window.location.search))
  const [keyword, setKeyword] = useState(query.get('q') ?? '')
  // null = 닫힘, 'new' = 등록, 그 밖 = 수정할 입고
  const [picked, setEditing] = useState<MaterialLot | 'new' | null>(canWrite && query.get('new') === '1' ? 'new' : null)
  // 오늘 들어올 것(입고 예정). 줄의 "입고 등록"을 누르면 그 예정의 값이 등록 창에 들어가 있다
  const plans = useQuery({
    queryKey: ['inb', 'inbound-plans'],
    queryFn: () => apiFetch<InboundPlanList>('/inb/inbound-plans'),
  })
  // 첫 화면의 "입고 등록"으로 오면 주소의 plan(입고 예정 id)으로 그 창이 바로 열린다
  const [linkedPlanId, setLinkedPlanId] = useState<number | null>(() => {
    const id = Number(query.get('plan'))
    return Number.isInteger(id) && id > 0 ? id : null
  })
  const [pickedPlan, setPickedPlan] = useState<InboundPlan | null>(null)
  const linkedPlan = canWrite && linkedPlanId !== null ? (plans.data?.items.find((p) => p.id === linkedPlanId) ?? null) : null
  const plan = pickedPlan ?? (picked === null ? linkedPlan : null)
  const editing: MaterialLot | 'new' | null = picked ?? (plan !== null ? 'new' : null)
  const close = () => {
    setEditing(null)
    setPickedPlan(null)
    setLinkedPlanId(null)
  }
  const today = dayjs().format('YYYY-MM-DD')
  // 오늘 입고한 것(최근 100건 가운데). 목록 맨 위에 따로 보여 준다
  const recent = useQuery({
    queryKey: ['inb', 'material-lots', 'today'],
    queryFn: () => apiFetch<MaterialLotPage>('/inb/material-lots', { query: { page: 1, page_size: 100 } }),
  })
  const todayLots = (recent.data?.items ?? []).filter((lot) => lot.received_on === today)

  // 화면 위 요약에서 고른 조건(없으면 null). 고르면 찾는 말은 비운다
  const [focus, setFocus] = useState<string | null>(null)
  // 찾는 말 칸을 화면이 바꿀 때만 새로 그린다(사람이 칠 때는 그대로 둔다)
  const [searchKey, setSearchKey] = useState(0)
  const pickFocus = (next: string | null) => {
    setFocus(next)
    setKeyword('')
    setSearchKey((n) => n + 1)
    setPage(1)
  }

  const lots = useQuery({
    queryKey: ['inb', 'material-lots', page, keyword, focus],
    queryFn: () =>
      apiFetch<MaterialLotPage>('/inb/material-lots', {
        query: { page, page_size: PAGE_SIZE, ...(keyword ? { q: keyword } : {}), ...(focus ? { focus } : {}) },
      }),
    placeholderData: keepPreviousData,
  })
  const suppliers = useQuery({
    queryKey: ['inb', 'suppliers'],
    queryFn: () => apiFetch<SupplierOption[]>('/inb/suppliers'),
    enabled: editing !== null,
  })
  const priceVisible = lots.data?.price_visible ?? false

  const save = useMutation({
    mutationFn: (values: LotForm) =>
      editing === 'new' || editing === null
        ? apiFetch<MaterialLot>('/inb/material-lots', {
            method: 'POST',
            body: { ...payloadOf(values, priceVisible, me.field_screens, true), ...(plan !== null ? { inbound_plan_id: plan.id } : {}) },
          })
        : apiFetch<MaterialLot>(`/inb/material-lots/${editing.id}`, {
            method: 'PATCH',
            body: payloadOf(values, priceVisible, me.field_screens, false),
          }),
    onSuccess: (lot) => {
      message.success(`저장했습니다. 원자재 LOT ${lot.lot_no}`)
      close()
      void queryClient.invalidateQueries({ queryKey: ['inb'] })
    },
  })

  const columns: TableColumnsType<MaterialLot> = [
    { title: '원자재 LOT', dataIndex: 'lot_no', fixed: 'left' },
    { title: '입고일', dataIndex: 'received_on' },
    { title: '공급처', dataIndex: 'supplier_name' },
    { title: '재질', dataIndex: 'material_grade' },
    { title: '규격', dataIndex: 'spec' },
    { title: '중량(kg)', dataIndex: 'weight_kg', align: 'right' },
    ...(priceVisible
      ? [
          {
            title: '단가(원/kg)',
            dataIndex: 'unit_price',
            align: 'right' as const,
            render: (_: unknown, r: MaterialLot) => r.unit_price ?? '없음',
          },
        ]
      : []),
    { title: '성적서 번호', dataIndex: 'mill_cert_no', render: (_, r) => r.mill_cert_no ?? '-' },
    { title: '입고검사', render: (_, r) => <InspectionTag result={r.latest_inspection} /> },
    { title: `사용한 ${word('production_order')}`, dataIndex: 'used_order_count', align: 'right' },
    ...(canWrite
      ? [
          {
            title: '',
            fixed: 'right' as const,
            render: (_: unknown, r: MaterialLot) => (
              <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
                수정
              </Button>
            ),
          },
        ]
      : []),
  ]

  const initial =
    editing !== null && editing !== 'new'
      ? {
          ...editing,
          received_on: dayjs(editing.received_on),
          unit_price: editing.unit_price ?? undefined,
          mill_cert_no: editing.mill_cert_no ?? undefined,
          heat_no: editing.heat_no ?? undefined,
          remarks: editing.remarks ?? undefined,
        }
      : plan !== null
        ? {
            received_on: dayjs(),
            supplier_id: plan.supplier_id,
            material_grade: plan.material_grade,
            spec: plan.spec,
            weight_kg: plan.weight_kg,
          }
        : { received_on: dayjs() }
  const planDay = plans.data?.today ?? today

  return (
    <Flex vertical gap={12}>
      <PageTitle />
      <ListSummary screen="lots" scope="inb" focus={focus} onFocus={pickFocus} />
      {/* 오늘 들어올 것(입고 예정)이 맨 위다. 들어오면 그 줄에서 입고를 등록한다. 칸 순서는 아래 "오늘 입고"와 같다 */}
      <Card size="small" title={`오늘 들어올 것 ${plans.data?.items.length ?? 0}건`} aria-label="오늘 들어올 것">
        {plans.isError ? (
          <Alert type="error" showIcon title={errorMessage(plans.error)} />
        ) : (plans.data?.items.length ?? 0) === 0 ? (
          <Typography.Text type="secondary">오늘까지 들어올 입고 예정이 없습니다.</Typography.Text>
        ) : (
          <LateSplit<InboundPlan>
            label="오늘 들어올 것"
            rows={plans.data?.items ?? []}
            isLate={(row) => row.expected_on < planDay}
            table={(shown) => (
          <Table<InboundPlan>
            size="small"
            rowKey="id"
            pagination={{ pageSize: 10, hideOnSinglePage: true }}
            dataSource={shown}
            columns={[
              { title: '공급처', dataIndex: 'supplier_name' },
              { title: '재질', dataIndex: 'material_grade' },
              { title: '규격', dataIndex: 'spec' },
              { title: '중량(kg)', dataIndex: 'weight_kg', align: 'right' },
              {
                title: '입고 예정일',
                key: 'expected',
                render: (_, r) => (r.expected_on < planDay ? <Tag color="red">{r.expected_on} (지남)</Tag> : r.expected_on),
              },
              { title: '입고 예정 번호', dataIndex: 'plan_no' },
              {
                title: '처리',
                key: 'go',
                render: (_, r) =>
                  canWrite ? (
                    <Button size="small" type="primary" onClick={() => setPickedPlan(r)}>
                      입고 등록
                    </Button>
                  ) : (
                    '입고 전'
                  ),
              },
            ]}
          />
            )}
          />
        )}
      </Card>
      {/* 오늘 입고한 것. 칸의 순서는 거래명세서와 같다(보낸 곳 → 품명·규격 → 중량 → 성적서 → 검사) */}
      <Card
        size="small"
        title={`오늘 입고 ${todayLots.length}건`}
        aria-label="오늘 입고"
        extra={
          canWrite ? (
            <Button type="primary" size="small" icon={<PlusOutlined />} onClick={() => setEditing('new')}>
              입고 등록
            </Button>
          ) : null
        }
      >
        {todayLots.length === 0 ? (
          <Typography.Text type="secondary">오늘 등록한 입고가 없습니다. 자재가 들어오면 "입고 등록"으로 넣습니다.</Typography.Text>
        ) : (
          <Table<MaterialLot>
            size="small"
            rowKey="id"
            pagination={{ pageSize: 10, hideOnSinglePage: true }}
            dataSource={todayLots}
            columns={[
              { title: '공급처', dataIndex: 'supplier_name' },
              { title: '재질', dataIndex: 'material_grade' },
              { title: '규격', dataIndex: 'spec' },
              { title: '중량(kg)', dataIndex: 'weight_kg', align: 'right' },
              { title: '성적서 번호', key: 'cert', render: (_, r) => r.mill_cert_no ?? '-' },
              { title: '입고검사', key: 'inspection', render: (_, r) => <InspectionTag result={r.latest_inspection} /> },
              { title: 'LOT 번호', dataIndex: 'lot_no' },
              ...(canWrite
                ? [
                    {
                      title: '',
                      key: 'edit',
                      render: (_: unknown, r: MaterialLot) => (
                        <Button size="small" icon={<EditOutlined />} onClick={() => setEditing(r)}>
                          수정
                        </Button>
                      ),
                    },
                  ]
                : []),
            ]}
          />
        )}
      </Card>
      <Flex gap={8} wrap>
        <Input.Search
          key={searchKey}
          allowClear
          defaultValue={keyword}
          placeholder="LOT 번호·재질·규격·공급처"
          style={{ width: 320 }}
          onSearch={(value) => {
            setKeyword(value.trim())
            setPage(1)
          }}
        />
      </Flex>
      {!priceVisible && lots.data && (
        <Typography.Text type="secondary">단가는 권한이 있는 역할에만 보입니다.</Typography.Text>
      )}
      {lots.isError && <Alert type="error" showIcon title={errorMessage(lots.error)} />}
      <Table<MaterialLot>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={lots.data?.items}
        loading={lots.isFetching}
        scroll={{ x: 'max-content' }}
        locale={{ emptyText: '입고 내역이 없습니다.' }}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: lots.data?.total ?? 0,
          showSizeChanger: false,
          showTotal: (total) => `총 ${total}건`,
          onChange: setPage,
        }}
      />
      <Modal
        open={editing !== null}
        title={editing === 'new' ? '입고 등록' : '입고 수정'}
        footer={null}
        onCancel={close}
        destroyOnHidden
        afterClose={() => save.reset()}
      >
        {save.isError && (
          <Alert type="error" showIcon title={errorMessage(save.error)} style={{ marginBottom: 16 }} />
        )}
        {suppliers.isError && (
          <Alert type="error" showIcon title={errorMessage(suppliers.error)} style={{ marginBottom: 16 }} />
        )}
        {plan !== null && (
          <Alert
            type="info"
            showIcon
            title={`입고 예정 ${plan.plan_no}의 값이 들어 있습니다. 실제로 들어온 것과 다르면 고쳐서 저장하세요.`}
            style={{ marginBottom: 16 }}
          />
        )}
        <Form<LotForm> layout="vertical" initialValues={initial} onFinish={(values) => save.mutate(values)}>
          {editing === 'new' ? (
            <Form.Item
              label="원자재 LOT 번호"
              name="lot_no"
              extra="비워 두면 입고일 기준으로 자동 부여합니다."
              rules={[{ max: 50 }, { pattern: /^\S*$/, message: '공백 없이 입력하세요.' }]}
            >
              <Input autoComplete="off" placeholder="자동 부여" />
            </Form.Item>
          ) : (
            <Form.Item label="원자재 LOT 번호" extra="LOT 번호는 바꿀 수 없습니다(추적 키).">
              <Input value={editing?.lot_no} disabled />
            </Form.Item>
          )}
          <Form.Item label="입고일" name="received_on" rules={[{ required: true }]}>
            <DatePicker />
          </Form.Item>
          <Form.Item label="공급처" name="supplier_id" rules={[{ required: true }]}>
            <Select
              showSearch
              loading={suppliers.isLoading}
              optionFilterProp="label"
              options={(suppliers.data ?? []).map((s) => ({ value: s.id, label: `${s.code} ${s.name}` }))}
              notFoundContent="거래처가 없습니다(기준정보관리 > 코드관리에서 등록)."
            />
          </Form.Item>
          <Form.Item label="재질" name="material_grade" rules={[{ required: true, whitespace: true, max: 100 }]}>
            <Input placeholder="예: STS304" />
          </Form.Item>
          <Form.Item label="규격" name="spec" rules={[{ required: true, whitespace: true, max: 200 }]}>
            <Input placeholder="예: PLATE 6T x 1524 x 3048" />
          </Form.Item>
          <Form.Item
            label="중량(kg)"
            name="weight_kg"
            rules={[{ required: true }, { pattern: DECIMAL, message: '0보다 큰 숫자를 입력하세요.' }]}
          >
            <Input inputMode="decimal" />
          </Form.Item>
          {priceVisible && (
            <Form.Item
              label="단가(원/kg)"
              name="unit_price"
              rules={[{ pattern: DECIMAL, message: '0 이상의 숫자를 입력하세요.' }]}
            >
              <Input inputMode="decimal" />
            </Form.Item>
          )}
          <Form.Item label="재질 성적서 번호" name="mill_cert_no" rules={[{ max: 100 }]}>
            <Input />
          </Form.Item>
          {/* 현장 화면에서 자재를 대조할 때 쓰는 번호. 현장 화면을 쓰는 회사에서만 적는다 */}
          {me.field_screens && (
            <Form.Item label="Heat No." name="heat_no" rules={[{ max: 100 }]}>
              <Input />
            </Form.Item>
          )}
          <Form.Item label="비고" name="remarks" rules={[{ max: 500 }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={save.isPending}>
            저장
          </Button>
        </Form>
      </Modal>
    </Flex>
  )
}
