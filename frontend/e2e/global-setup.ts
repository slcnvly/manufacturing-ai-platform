// 준비 단계: 역할 5개(관리자, 견적, 생산, 입고·출하, 조회)로 로그인해 세션을 임시 폴더에 두고, 화면 확인에 쓸 가상 자료를 API로 한 벌 만든다.
// - 계정과 비밀번호는 scripts/dev.sh e2e가 만들어 환경변수(E2E_PASSWORD)로 넘긴다. 파일·로그에 쓰지 않는다.
// - 자료는 이번 실행 전용 번호(접두어에 실행 번호)로 만든다. 다시 돌려도 앞의 자료와 겹치지 않는다.
// - 화면에서 직접 눌러 보는 등록(입고, 제작 건, 공정, 검사, 출하, 클레임)은 테스트가 한다. 여기서는
//   조회 화면이 보여 줄 "끝까지 간 제작 건 1건"과 "진행 중인 제작 건 1건"만 만든다.
import { request, type APIRequestContext, type FullConfig } from '@playwright/test'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { FIXTURES, LOGIN_IDS, STATE_DIR, api, iso, kst, stateOf, type Role, type RunContext } from './helpers.ts'

// 배포용 이미지를 로컬에서 확인할 때만 켠다(자체 서명 인증서)
const IGNORE_HTTPS_ERRORS = process.env.E2E_IGNORE_HTTPS_ERRORS === 'true'

async function login(baseURL: string, role: Role, password: string): Promise<APIRequestContext> {
  const context = await request.newContext({ baseURL, ignoreHTTPSErrors: IGNORE_HTTPS_ERRORS })
  const response = await context.post('/api/auth/login', {
    data: { login_id: LOGIN_IDS[role], password },
    headers: { 'X-CSRF-Protection': '1' },
  })
  if (!response.ok()) {
    throw new Error(`테스트 계정 로그인 실패(${role}): ${response.status()}`)
  }
  await context.storageState({ path: stateOf(role) })
  return context
}

export default async function globalSetup(config: FullConfig): Promise<void> {
  const baseURL = config.projects[0].use.baseURL ?? 'http://127.0.0.1:5173'
  const password = process.env.E2E_PASSWORD ?? ''
  const runId = process.env.E2E_RUN_ID ?? ''
  if (!password || !runId) {
    throw new Error('E2E_PASSWORD, E2E_RUN_ID가 필요합니다(scripts/dev.sh e2e로 실행).')
  }
  mkdirSync(STATE_DIR, { recursive: true })
  const anonymous = await request.newContext({ baseURL, ignoreHTTPSErrors: IGNORE_HTTPS_ERRORS })
  const env = await anonymous.get('/api/auth/environment')
  const environment = (await env.json()) as { data_kind: string }
  if (environment.data_kind !== 'synthetic') {
    throw new Error('가상 데이터 환경이 아닙니다. 자동 테스트를 멈춥니다.')
  }
  const admin = await login(baseURL, 'admin', password)
  await login(baseURL, 'estimator', password)
  const production = await login(baseURL, 'production', password)
  const logistics = await login(baseURL, 'logistics', password)
  await login(baseURL, 'viewer', password)

  const prefixA = `EA${runId}-`
  const prefixB = `EB${runId}-`
  // 가상 수주(접두어 A)를 올려 확정한다
  const upload = await admin.post('/api/hub/order-imports', {
    headers: { 'X-CSRF-Protection': '1' },
    multipart: {
      data_source: 'synthetic',
      file: {
        name: `e2e-${runId}-a.xlsx`,
        mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        buffer: readFileSync(join(FIXTURES, 'a', '01_normal.xlsx')),
      },
    },
  })
  if (!upload.ok()) throw new Error(`수주 업로드 실패: ${upload.status()}`)
  const batch = (await upload.json()) as { id: number }
  await api(admin, 'POST', `/hub/order-imports/${batch.id}/confirm`)

  const candidates = await api<{ order_no: string }[]>(production, 'GET', `/prc/order-candidates?q=${prefixA}`)
  if (candidates.length < 3) throw new Error('준비한 가상 수주가 3건보다 적습니다.')
  const [first, second, third] = candidates.map((c) => c.order_no).sort()

  const makeOrder = async (orderNo: string) => {
    const order = await api<{ id: number }>(production, 'POST', '/prc/orders', {
      order_no: orderNo,
      order_confirmed_at: iso(70),
    })
    return api<{ id: number; work_order_no: string }>(production, 'POST', `/prc/orders/${order.id}/work-order`, {
      confirmed_at: iso(65),
    })
  }
  const shippedOrder = await makeOrder(first)
  const openOrder = await makeOrder(second)
  const detail = await api<{ processes: { process_code: string; process_name: string }[] }>(
    production,
    'GET',
    `/prc/orders/${shippedOrder.id}`,
  )
  const codes = detail.processes.map((p) => p.process_code)
  const names = Object.fromEntries(detail.processes.map((p) => [p.process_code, p.process_name]))
  // 끝까지 간 건: 공정마다 6일, 60일 전부터
  for (const [index, code] of codes.entries()) {
    await api(production, 'PUT', `/prc/orders/${shippedOrder.id}/processes/${code}`, {
      started_at: iso(64 - index * 6),
      ended_at: iso(64 - index * 6 - 5.5),
    })
  }
  for (const [index, code] of codes.slice(0, 3).entries()) {
    await api(production, 'PUT', `/prc/orders/${openOrder.id}/processes/${code}`, {
      started_at: iso(30 - index * 6),
      ended_at: index < 2 ? iso(30 - index * 6 - 5) : null,
    })
  }
  const inspections = await api<{
    types: { code: string; name: string; target: string; required_for_shipment: boolean }[]
  }>(production, 'GET', '/shp/inspections?page_size=1')
  const required = inspections.types.filter((t) => t.required_for_shipment)
  const lotType = inspections.types.find((t) => t.target === 'material_lot')
  if (!lotType) throw new Error('원자재 LOT 검사 종류가 없습니다.')
  for (const type of required) {
    await api(production, 'POST', '/shp/inspections', {
      inspection_type: type.code,
      target_no: first,
      result: 'pass',
      inspected_at: iso(3),
      inspector: '자동 테스트',
    })
  }
  const shipment = await api<{ product_lot_no: string; shipment_no: string }>(logistics, 'POST', '/shp/shipments', {
    production_order_id: shippedOrder.id,
    shipped_at: iso(2),
  })
  const claims = await api<{ types: { code: string; name: string }[] }>(logistics, 'GET', '/shp/claims?page_size=1')
  const claim = await api<{ claim_no: string }>(logistics, 'POST', '/shp/claims', {
    product_lot_no: shipment.product_lot_no,
    received_on: kst(1, false),
    claim_type: claims.types[0].code,
    description: '자동 테스트 준비 클레임',
  })
  const suppliers = await api<{ id: number; name: string }[]>(admin, 'GET', '/inb/suppliers')
  const lot = await api<{ lot_no: string }>(admin, 'POST', '/inb/material-lots', {
    received_on: kst(40, false),
    supplier_id: suppliers[0].id,
    material_grade: 'STS304',
    spec: `E2E ${runId} PLATE 6T`,
    weight_kg: '100.5',
    unit_price: '4200',
  })

  const context: RunContext = {
    runId,
    prefixA,
    prefixB,
    processCodes: codes,
    processNames: names,
    requiredInspections: required.map((t) => ({ code: t.code, name: t.name })),
    lotInspection: { code: lotType.code, name: lotType.name },
    claimType: claims.types[0],
    supplierName: suppliers[0].name,
    shipped: {
      id: shippedOrder.id,
      orderNo: first,
      workOrderNo: shippedOrder.work_order_no,
      productLotNo: shipment.product_lot_no,
      shipmentNo: shipment.shipment_no,
      claimNo: claim.claim_no,
    },
    open: { id: openOrder.id, orderNo: second },
    candidateOrderNo: third,
    materialLotNo: lot.lot_no,
  }
  writeFileSync(join(STATE_DIR, 'context.json'), JSON.stringify(context))
}
