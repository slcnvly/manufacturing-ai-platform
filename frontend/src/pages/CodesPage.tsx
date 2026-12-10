// MST-03 코드관리(V0.5 최소): 수주가 참조하는 품목·거래처의 등록·조회·사용 여부 변경. 삭제 대신 사용 중지.
import { PlusOutlined } from '@ant-design/icons'
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Flex, Form, Input, Modal, Switch, Table, Tabs } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { CustomerRow, ItemRow, Page } from '../api/types'
import { useMe } from '../auth/context'
import { DataSourceTag } from '../components/DataSourceTag'
import { PageTitle } from '../components/PageTitle'

const PAGE_SIZE = 20

interface ItemForm {
  item_code: string
  item_name: string
  default_unit: string
}

interface CustomerForm {
  customer_code: string
  customer_name: string
}

function useMstPage<T>(path: string, page: number) {
  return useQuery({
    queryKey: ['mst', path, page],
    queryFn: () => apiFetch<Page<T>>(path, { query: { page, page_size: PAGE_SIZE } }),
    placeholderData: keepPreviousData,
  })
}

function ItemsTab({ canWrite }: { canWrite: boolean }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState(false)
  const items = useMstPage<ItemRow>('/mst/items', page)
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ['mst', '/mst/items'] })

  const create = useMutation({
    mutationFn: (values: ItemForm) => apiFetch<ItemRow>('/mst/items', { method: 'POST', body: values }),
    onSuccess: () => {
      message.success('품목을 등록했습니다.')
      setOpen(false)
      refresh()
    },
  })
  const toggle = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      apiFetch<ItemRow>(`/mst/items/${id}`, { method: 'PATCH', body: { is_active } }),
    onSuccess: refresh,
    onError: (error) => message.error(errorMessage(error)),
  })

  const columns: TableColumnsType<ItemRow> = [
    { title: '품목코드', dataIndex: 'item_code' },
    { title: '품목명', dataIndex: 'item_name' },
    { title: '기본 단위', dataIndex: 'default_unit' },
    { title: '출처', dataIndex: 'data_source', render: (_, r) => <DataSourceTag source={r.data_source} /> },
    {
      title: '사용',
      dataIndex: 'is_active',
      render: (_, r) => (
        <Switch
          checked={r.is_active}
          disabled={!canWrite}
          loading={toggle.isPending && toggle.variables.id === r.id}
          checkedChildren="사용"
          unCheckedChildren="중지"
          onChange={(checked) => toggle.mutate({ id: r.id, is_active: checked })}
        />
      ),
    },
  ]

  return (
    <>
      {canWrite && (
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)} style={{ marginBottom: 12 }}>
          품목 등록
        </Button>
      )}
      {items.isError && <Alert type="error" showIcon title={errorMessage(items.error)} />}
      <Table<ItemRow>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={items.data?.items}
        loading={items.isFetching}
        locale={{ emptyText: '등록된 품목이 없습니다.' }}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: items.data?.total ?? 0,
          showTotal: (total) => `총 ${total}건`,
          onChange: setPage,
        }}
      />
      <Modal
        open={open}
        title="품목 등록"
        footer={null}
        onCancel={() => setOpen(false)}
        destroyOnHidden
        afterClose={() => create.reset()}
      >
        {create.isError && (
          <Alert type="error" showIcon title={errorMessage(create.error)} style={{ marginBottom: 16 }} />
        )}
        <Form<ItemForm> layout="vertical" onFinish={(values) => create.mutate(values)}>
          <Form.Item
            label="품목코드"
            name="item_code"
            extra="텍스트로 저장합니다(앞자리 0 보존). 최대 50자"
            rules={[{ required: true, whitespace: true, max: 50 }]}
          >
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item label="품목명" name="item_name" rules={[{ required: true, whitespace: true, max: 200 }]}>
            <Input />
          </Form.Item>
          <Form.Item
            label="기본 단위"
            name="default_unit"
            extra="수주 엑셀의 단위가 비어 있으면 이 단위를 씁니다. [가정] 단위 체계 미확정"
            rules={[{ required: true, whitespace: true, max: 20 }]}
          >
            <Input placeholder="예: KG, EA" />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={create.isPending}>
            등록
          </Button>
        </Form>
      </Modal>
    </>
  )
}

function CustomersTab({ canWrite }: { canWrite: boolean }) {
  const queryClient = useQueryClient()
  const { message } = App.useApp()
  const [page, setPage] = useState(1)
  const [open, setOpen] = useState(false)
  const customers = useMstPage<CustomerRow>('/mst/customers', page)
  const refresh = () => void queryClient.invalidateQueries({ queryKey: ['mst', '/mst/customers'] })

  const create = useMutation({
    mutationFn: (values: CustomerForm) =>
      apiFetch<CustomerRow>('/mst/customers', { method: 'POST', body: values }),
    onSuccess: () => {
      message.success('거래처를 등록했습니다.')
      setOpen(false)
      refresh()
    },
  })
  const toggle = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) =>
      apiFetch<CustomerRow>(`/mst/customers/${id}`, { method: 'PATCH', body: { is_active } }),
    onSuccess: refresh,
    onError: (error) => message.error(errorMessage(error)),
  })

  const columns: TableColumnsType<CustomerRow> = [
    { title: '거래처코드', dataIndex: 'customer_code' },
    { title: '거래처명', dataIndex: 'customer_name' },
    { title: '출처', dataIndex: 'data_source', render: (_, r) => <DataSourceTag source={r.data_source} /> },
    {
      title: '사용',
      dataIndex: 'is_active',
      render: (_, r) => (
        <Switch
          checked={r.is_active}
          disabled={!canWrite}
          loading={toggle.isPending && toggle.variables.id === r.id}
          checkedChildren="사용"
          unCheckedChildren="중지"
          onChange={(checked) => toggle.mutate({ id: r.id, is_active: checked })}
        />
      ),
    },
  ]

  return (
    <>
      {canWrite && (
        <Button type="primary" icon={<PlusOutlined />} onClick={() => setOpen(true)} style={{ marginBottom: 12 }}>
          거래처 등록
        </Button>
      )}
      {customers.isError && <Alert type="error" showIcon title={errorMessage(customers.error)} />}
      <Table<CustomerRow>
        rowKey="id"
        size="small"
        columns={columns}
        dataSource={customers.data?.items}
        loading={customers.isFetching}
        locale={{ emptyText: '등록된 거래처가 없습니다.' }}
        pagination={{
          current: page,
          pageSize: PAGE_SIZE,
          total: customers.data?.total ?? 0,
          showTotal: (total) => `총 ${total}건`,
          onChange: setPage,
        }}
      />
      <Modal
        open={open}
        title="거래처 등록"
        footer={null}
        onCancel={() => setOpen(false)}
        destroyOnHidden
        afterClose={() => create.reset()}
      >
        {create.isError && (
          <Alert type="error" showIcon title={errorMessage(create.error)} style={{ marginBottom: 16 }} />
        )}
        <Form<CustomerForm> layout="vertical" onFinish={(values) => create.mutate(values)}>
          <Form.Item
            label="거래처코드"
            name="customer_code"
            extra="텍스트로 저장합니다(앞자리 0 보존). 최대 50자"
            rules={[{ required: true, whitespace: true, max: 50 }]}
          >
            <Input autoComplete="off" />
          </Form.Item>
          <Form.Item label="거래처명" name="customer_name" rules={[{ required: true, whitespace: true, max: 200 }]}>
            <Input />
          </Form.Item>
          <Button type="primary" htmlType="submit" loading={create.isPending}>
            등록
          </Button>
        </Form>
      </Modal>
    </>
  )
}

export function CodesPage() {
  const me = useMe()
  const canWrite = me.permissions.MST === 'write'
  return (
    <>
      <PageTitle spaced />
      <Flex vertical gap={12}>
        <Alert
          type="info"
          showIcon
          title="수주에 쓰는 품목과 거래처를 관리합니다. 공정·설비·창고 코드는 아직 이 화면에서 다루지 않습니다."
        />
        <Tabs
          items={[
            { key: 'items', label: '품목', children: <ItemsTab canWrite={canWrite} /> },
            { key: 'customers', label: '거래처', children: <CustomersTab canWrite={canWrite} /> },
          ]}
        />
      </Flex>
    </>
  )
}
