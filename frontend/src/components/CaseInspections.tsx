// 지금 보고 있는 주문의 검사를 한 번에 적는 칸 (SHP-03, INB-01). 검사결과관리의 맨 위에 붙는다.
// - 출하 전 검사: 제품 LOT이 생긴 작업지시마다 출하에 필요한 검사를 합격·불합격으로 고른다.
// - 입고검사: 진행 띠의 "입고검사"로 오면 그 원자재 LOT을 바로 적는다.
// 저장하는 곳은 "검사 결과 등록"과 같다(검사마다 한 건). 미리 골라 두지 않는다: 본 사람이 직접 고른다.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Alert, App, Button, Card, Flex, Radio, Table, Tag, Typography } from 'antd'
import type { TableColumnsType } from 'antd'
import { useState } from 'react'
import { apiFetch, errorMessage } from '../api/client'
import type { InspectionPage } from '../api/types'
import { useMe } from '../auth/context'
import { useCurrentCase } from './currentCase'

type Result = 'pass' | 'fail'
interface Row {
  key: string
  type: string
  name: string
  // 검사 대상의 번호(작업지시번호 또는 원자재 LOT)
  target: string
  about: string
  latest: Result | null
}

function ResultForm({ title, rows, allPass }: { title: string; rows: Row[]; allPass: string }) {
  const me = useMe()
  const { message } = App.useApp()
  const client = useQueryClient()
  const [picked, setPicked] = useState<Record<string, Result>>({})
  const chosen = rows.filter((row) => picked[row.key] !== undefined)
  const save = useMutation({
    mutationFn: async () => {
      const at = new Date().toISOString()
      for (const row of chosen) {
        await apiFetch('/shp/inspections', {
          method: 'POST',
          body: { inspection_type: row.type, target_no: row.target, result: picked[row.key], inspected_at: at, inspector: me.display_name, details: null },
        })
      }
      return chosen.length
    },
    onSuccess: (count) => {
      message.success(`검사 결과 ${count}건을 저장했습니다.`)
      setPicked({})
    },
    // 가운데서 실패해도 앞의 것은 저장돼 있다: 화면을 다시 읽어 무엇이 남았는지 보인다
    onSettled: () => {
      for (const key of ['shp', 'inb', 'flow']) void client.invalidateQueries({ queryKey: [key] })
    },
  })
  const columns: TableColumnsType<Row> = [
    { title: '번호', dataIndex: 'target', render: (value: string) => <span style={{ whiteSpace: 'nowrap' }}>{value}</span> },
    { title: '무엇', dataIndex: 'about' },
    { title: '검사', dataIndex: 'name' },
    {
      title: '지금',
      key: 'latest',
      render: (_, r) => (r.latest === null ? <Tag>검사 전</Tag> : r.latest === 'pass' ? <Tag color="green">합격</Tag> : <Tag color="red">불합격</Tag>),
    },
    {
      title: '이번 결과',
      key: 'result',
      width: 200,
      render: (_, r) => (
        <Radio.Group
          aria-label={`${r.target} ${r.name}`}
          value={picked[r.key] ?? null}
          onChange={(event) => setPicked((now) => ({ ...now, [r.key]: event.target.value as Result }))}
          options={[
            { value: 'pass', label: '합격' },
            { value: 'fail', label: '불합격' },
          ]}
        />
      ),
    },
  ]
  return (
    <Card size="small" title={title} aria-label={title}>
      <Flex vertical gap={8}>
        <Table<Row> size="small" rowKey="key" pagination={false} columns={columns} dataSource={rows} scroll={{ x: 'max-content' }} />
        {save.isError && <Alert type="error" showIcon title={errorMessage(save.error)} />}
        <Flex gap={8} wrap align="center">
          <Button onClick={() => setPicked(Object.fromEntries(rows.map((row) => [row.key, 'pass'])))}>{allPass}</Button>
          <Button type="primary" disabled={chosen.length === 0} loading={save.isPending} onClick={() => save.mutate()}>
            검사 결과 저장
          </Button>
          <Typography.Text type="secondary">검사한 사람은 {me.display_name}, 검사 시각은 지금으로 저장됩니다.</Typography.Text>
        </Flex>
      </Flex>
    </Card>
  )
}

export function CaseInspections({ types }: { types: InspectionPage['types'] }) {
  const { data } = useCurrentCase()
  // 진행 띠의 "입고검사"로 온 원자재 LOT
  const [lotNo] = useState(() => new URLSearchParams(window.location.search).get('lot'))
  if (!data) return null
  const lot = data.new_lots.find((row) => row.lot_no === lotNo)
  const incoming = types.filter((t) => t.target === 'material_lot')
  const orders = data.orders.filter((order) => order.product_lot_no !== null && !order.shipped)
  const rows = orders.flatMap((order) =>
    order.checks
      .filter((check) => check.result !== 'pass')
      .map((check) => ({
        key: `${order.id}:${check.code}`,
        type: check.code,
        name: check.name,
        target: order.work_order_no ?? order.order_no,
        about: `${order.product_name} · 제품 LOT ${order.product_lot_no}`,
        latest: check.result,
      })),
  )
  return (
    <>
      {lot && lot.result !== 'pass' && incoming.length > 0 && (
        <ResultForm
          title="이번에 들어온 원자재의 입고검사"
          allPass="합격으로 고르기"
          rows={incoming.map((t) => ({ key: t.code, type: t.code, name: t.name, target: lot.lot_no, about: `${lot.material_grade} · ${lot.spec}`, latest: lot.result }))}
        />
      )}
      {rows.length > 0 && <ResultForm title={`이 주문의 출하 전 검사 ${rows.length}건`} allPass="모두 합격으로 고르기" rows={rows} />}
    </>
  )
}
