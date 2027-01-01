// SHP-01 다발: 라벨 인쇄와, 차에 싣기 전 다발번호 확인.
// 번호는 서버가 매긴다(작업지시번호-순번). 확인하지 않은 다발이 있어도 출하를 막지는 않고 알리기만 한다.
import { PrinterOutlined } from '@ant-design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Alert, Button, Flex, Input, Modal, Tag, Typography } from 'antd'
import { useState } from 'react'
import { createPortal } from 'react-dom'
import { apiFetch, errorMessage } from '../api/client'
import type { BundleCheck, BundleLabels, Shipment } from '../api/types'
import { code128 } from './code128'

// 인쇄할 때는 라벨만 나온다. 라벨 한 장이 종이 한 장이다(라벨 프린터의 용지 크기를 따른다)
const PRINT = `
.bundle-print { display: none; }
@media print {
  body > *:not(.bundle-print) { display: none !important; }
  .bundle-print { display: block; }
  .bundle-label { break-after: page; break-inside: avoid; }
  .bundle-label:last-child { break-after: auto; }
}`

const number = (value: string) => Number(value).toLocaleString('ko-KR')

function Barcode({ text }: { text: string }) {
  const code = code128(text)
  // 바코드로 적을 수 없는 번호(한글 등)는 글자만 보인다
  if (!code) return null
  return (
    <svg
      role="img"
      aria-label={`바코드 ${text}`}
      viewBox={`-10 0 ${code.width + 20} 40`}
      preserveAspectRatio="none"
      shapeRendering="crispEdges"
      style={{ width: '100%', maxWidth: 360, height: 56, display: 'block', background: '#fff' }}
    >
      {code.bars.map(([x, width]) => (
        <rect key={x} x={x} y={0} width={width} height={40} fill="#000" />
      ))}
    </svg>
  )
}

function Labels({ data }: { data: BundleLabels }) {
  return (
    <>
      {data.lines.map((line) => (
        <div key={line.line_no} className="bundle-label" style={{ border: '1px solid #000', padding: 12, marginBottom: 8, color: '#000', background: '#fff' }}>
          <div style={{ fontSize: 18, fontWeight: 700 }}>
            {data.customer_name} · {data.site_name}
          </div>
          <div>
            {[data.zone, line.spec_code].filter(Boolean).join(' · ')}
          </div>
          <div style={{ fontSize: 18 }}>
            {line.name} · {number(line.length_mm)}mm · {number(line.quantity)}개
          </div>
          <Barcode text={line.bundle_no ?? ''} />
          <div style={{ fontSize: 20, fontWeight: 700 }}>{line.bundle_no}</div>
          <div style={{ fontSize: 12 }}>
            작업지시 {data.work_order_no ?? data.order_no} · 출하 {data.shipment_no}
          </div>
        </div>
      ))}
    </>
  )
}

export function BundleLabelButton({ shipment }: { shipment: Shipment }) {
  const [open, setOpen] = useState(false)
  const labels = useQuery({
    queryKey: ['shp', 'shipments', shipment.id, 'labels'],
    queryFn: () => apiFetch<BundleLabels>(`/shp/shipments/${shipment.id}/labels`),
    enabled: open,
  })
  return (
    <>
      <Button size="small" icon={<PrinterOutlined />} onClick={() => setOpen(true)}>
        다발 라벨
      </Button>
      <Modal
        open={open}
        title={`다발 라벨 — 출하 ${shipment.shipment_no}`}
        okText="인쇄"
        cancelText="닫기"
        okButtonProps={{ disabled: !labels.data }}
        onOk={() => window.print()}
        onCancel={() => setOpen(false)}
        destroyOnHidden
      >
        {labels.isError && <Alert type="error" showIcon title={errorMessage(labels.error)} />}
        {labels.data && <Labels data={labels.data} />}
      </Modal>
      {open &&
        labels.data &&
        createPortal(
          <div className="bundle-print" aria-hidden="true">
            <style>{PRINT}</style>
            <Labels data={labels.data} />
          </div>,
          document.body,
        )}
    </>
  )
}

const LOOK: Record<BundleCheck['result'], 'success' | 'info' | 'error'> = { ok: 'success', again: 'info', other: 'error', unknown: 'error' }

// 바코드 스캐너는 글자를 치고 Enter를 누르는 것과 같다. 확인하면 칸을 비워 이어서 찍는다
export function BundleCheckBox({ shipment }: { shipment: Shipment }) {
  const client = useQueryClient()
  const [text, setText] = useState('')
  const check = useMutation({
    mutationFn: (bundleNo: string) =>
      apiFetch<BundleCheck>(`/shp/shipments/${shipment.id}/check-bundle`, { method: 'POST', body: { bundle_no: bundleNo } }),
    onSuccess: () => {
      setText('')
      void client.invalidateQueries({ queryKey: ['shp'] })
    },
  })
  const left = shipment.bundle_count - shipment.checked_bundle_count
  return (
    <Flex vertical gap={8} style={{ marginBottom: 8 }}>
      <Flex gap={8} wrap align="center">
        <Input.Search
          value={text}
          onChange={(event) => setText(event.target.value)}
          onSearch={(value) => value.trim() && check.mutate(value.trim())}
          enterButton="확인"
          loading={check.isPending}
          placeholder="다발번호를 찍거나 치세요"
          aria-label={`다발번호 확인 ${shipment.shipment_no}`}
          style={{ width: 320 }}
        />
        <Typography.Text>
          다발 {shipment.bundle_count}개 가운데 {shipment.checked_bundle_count}개 확인
        </Typography.Text>
        {left === 0 && <Tag color="green">모두 확인함</Tag>}
      </Flex>
      {check.isError && <Alert type="error" showIcon title={errorMessage(check.error)} />}
      {check.data && <Alert type={LOOK[check.data.result]} showIcon title={`${check.variables}: ${check.data.message}`} />}
    </Flex>
  )
}
