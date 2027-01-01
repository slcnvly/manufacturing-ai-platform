// 현장 화면(/pop): 오늘 작업에서 고르기 → 확인 → 시작 → 기록 → 마감(PRC-01, SHP-01, INB-02).
// 가로 태블릿(1280×800)으로 본다. 다른 화면 테스트의 자료를 바꾸지 않도록 맨 뒤(zz-)에 돈다.
// 설비 값은 수집기가 돌지 않으므로 응답을 흉내 낸다(연결됨 / 늦음 / 수집 시각 없음).
import { request, type APIRequestContext, type Page } from '@playwright/test'
import { join } from 'node:path'
import { OUT, api, expect, expectNoSyntheticWords, runContext, stateOf, test } from '../../helpers.ts'

const ctx = runContext()
const CUT = 'P60'
const PACK = 'P65'

interface Card {
  order_id: number
  order_no: string
  work_order_no: string | null
}

test.use({ storageState: stateOf('admin'), viewport: { width: 1280, height: 800 } })

let admin: APIRequestContext
let target: Card

test.beforeAll(async ({ baseURL }) => {
  admin = await request.newContext({ baseURL, storageState: stateOf('admin') })
  // 절단을 기다리는 건 가운데 작업지시 줄(길이·수량)이 있는 건을 고른다(없으면 첫 건)
  const waiting = (await api<{ waiting: Card[] }>(admin, 'GET', `/field/today?process_code=${CUT}`)).waiting.filter((c) => c.work_order_no !== null)
  target = waiting[0]
  for (const card of waiting) {
    const choices = await api<{ lines: unknown[] }>(admin, 'GET', `/field/orders/${card.order_id}?process_code=${CUT}`)
    if (choices.lines.length > 0) {
      target = card
      break
    }
  }
  expect(target).toBeDefined()
})

test.afterAll(async () => {
  await admin.dispose()
})

const modal = (page: Page) => page.locator('.ant-modal:visible').last()
const button = (page: Page, name: string | RegExp) => page.getByRole('button', { name })

// 단추가 모두 56px 이상이고, 화면이 옆으로 넘치지 않고, 시안의 안내용 글이 남아 있지 않다
async function checkScreen(page: Page, shot: string): Promise<void> {
  await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  const sizes = await page.locator('.pop button:visible').evaluateAll((items) => items.map((b) => [b.textContent, b.getBoundingClientRect().height] as const))
  expect(sizes.filter(([, height]) => height < 56)).toEqual([])
  expect(await page.evaluate<boolean>('document.documentElement.scrollWidth <= window.innerWidth')).toBe(true)
  // 카드가 제 칸을 넘지 않는다(넘으면 아래 안내줄이 단추를 덮는다)
  const spilled = await page.locator('.pop-body').evaluateAll((items) => items.map((b) => b.scrollHeight - b.clientHeight).filter((over) => over > 1))
  expect(spilled).toEqual([])
  await expect(page.getByText(/예시|DEMO|현업 확정 후/)).toHaveCount(0)
  await expect(page.getByTestId('company-logo')).toBeVisible()
  await expectNoSyntheticWords(page)
  await page.screenshot({ path: join(OUT, `${shot}.png`) })
  // 세로 태블릿과 휴대폰 폭에서도 옆으로 넘치거나 단추의 글자가 잘리지 않는다
  for (const width of [820, 390]) {
    await page.setViewportSize({ width, height: 1000 })
    expect(await page.evaluate<boolean>('document.documentElement.scrollWidth <= window.innerWidth')).toBe(true)
    const cut = await page.locator('.pop button:visible').evaluateAll((items) => items.filter((b) => b.scrollWidth > b.clientWidth + 1).map((b) => b.textContent))
    expect(cut).toEqual([])
  }
  await page.setViewportSize({ width: 1280, height: 800 })
}

// 라인 상태 응답 흉내: 이 작업지시를 하고 있는 라인 하나
async function mockLine(page: Page, collectedAt: () => string | null, connected = true): Promise<void> {
  await page.unroute('**/api/dsh/ext-status/lines')
  await page.route('**/api/dsh/ext-status/lines', (route) =>
    route.fulfill({
      json: {
        connected,
        stale_after_seconds: 30,
        halted: false,
        halt_reason: null,
        lines: [
          {
            line_code: 'L1', line_name: null, equipment_code: 'PUNCH-01', status: 'running', raw_state: 'RUN',
            processing: true, length_mm: '2000', quantity: '100', speed: '12.5', job_no: target.work_order_no,
            order_no: null, product_name: null, coil_code: 'C-77', material_lot_no: null,
            collected_at: collectedAt(), halted: false, halt_reason: null, last_success_at: null,
          },
        ],
      },
    }),
  )
}

async function setNumber(page: Page, label: string, value: string): Promise<void> {
  await modal(page).getByLabel(label, { exact: true }).fill(value)
}

test('60 현장 화면 — 고르기, 확인, 시작, 초품·수량, 마감', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('menuitem', { name: '현장 화면' }).click()
  await expect(page).toHaveURL(/\/pop$/)
  await expect(page.locator('.ant-layout-sider')).toHaveCount(0)
  await button(page, 'LOT 스캔').click()
  await modal(page).getByLabel('번호 (스캔하거나 입력하세요)').fill(target.work_order_no as string)
  // 바코드 스캐너처럼 글자 뒤에 Enter
  await page.keyboard.press('Enter')
  const choice = await api<{ lines: unknown[]; no_choice: boolean }>(admin, 'GET', `/field/orders/${target.order_id}?process_code=${CUT}`)
  const hasLine = choice.lines.length > 0
  await modal(page).locator('.pop-pick').first().click()
  // 줄이 여러 개일 때만 고르는 창이 나온다. 고를 것이 없으면 바로 확인 화면이 열린다
  if (!choice.no_choice) {
    await expect(modal(page)).toContainText('절단 · 작업 고르기')
    // 처음에는 전체 줄을 한 번에 하는 것으로 골라져 있다. 여기서는 한 줄만 고른다
    await expect(button(page, '이 작업 열기 →')).toBeEnabled()
    await modal(page).locator('.pop-pick').first().click()
    await button(page, '이 작업 열기 →').click()
  }

  // 시작 전 확인: 남은 것이 노란 줄에 보이고 시작 단추가 꺼져 있다
  await expect(page.getByRole('heading', { name: '이번 주문의 기준을 확인하세요' })).toBeVisible()
  // 지금 어느 주문인지 보이고, 새로 고쳐도 같은 주문의 같은 단계다
  await expect(page.getByTestId('pop-order')).toContainText(target.order_no)
  const here = page.url()
  await page.reload()
  await expect(page).toHaveURL(here)
  await expect(page.getByTestId('pop-order')).toContainText(target.order_no)
  await expect(page.getByTestId('pop-notice')).toContainText('남은 확인 2건')
  await expect(button(page, '확인 필요 2건')).toBeDisabled()
  await button(page, '이번 주문에 쓸 도면 승인').click()
  const no = modal(page).getByLabel('도면번호')
  if ((await no.inputValue()) === '') await no.fill(`DW-${ctx.runId}`)
  await modal(page).getByLabel('개정').fill('B')
  await button(page, '이 도면으로 승인').click()
  await expect(page.getByText('승인된 도면이 없습니다.')).toHaveCount(0)
  await button(page, '코일 LOT 스캔').click()
  await modal(page).getByLabel('LOT 번호 (스캔하거나 입력하세요)').fill(ctx.materialLotNo)
  await page.keyboard.press('Enter')
  await expect(modal(page).locator('.pop-pick.is-selected')).toBeVisible()
  await button(page, '이 자재로 투입').click()
  await checkScreen(page, 'pop-2-prep')
  // 확인할 것은 창을 열지 않고 그 줄을 한 번 누른다
  await button(page, /누르면 확인$/).click()
  await expect(page.getByTestId('pop-notice')).toHaveCount(0)
  await button(page, '작업 시작').click()

  // 공정·초품: 연결되지 않았으면 손으로 넣는다
  await expect(page).toHaveURL(/\/work$/)
  await expect(page.getByTestId('process-strip').locator('[aria-current=step]')).toHaveText('절단')
  await expect(page.getByTestId('equipment-value')).toHaveCount(0)
  await expect(button(page, '현재 공정 실적 저장')).toBeDisabled()
  await button(page, '초품 측정값 입력').click()
  await setNumber(page, '길이', '2000.5')
  await button(page, '측정값 저장').click()
  await expect(page.getByTestId('first-article')).toContainText('실측 2,000.5 mm')
  await expect(page.getByTestId('first-article')).toContainText('등록된 허용공차 없음')
  await checkScreen(page, 'pop-3-work')

  // 수량: 맞지 않으면 차이를 보이고 저장을 막는다
  await button(page, '생산 · 불량 수량 입력').click()
  await setNumber(page, '총생산', '100')
  await setNumber(page, '양품', '97')
  await setNumber(page, '불량', '2')
  // 저장하지 않고 나가려 하면 묻는다. "계속 입력"을 누르면 넣은 값이 그대로 있다
  await page.goBack()
  await expect(modal(page)).toContainText('저장하지 않은 값이 있습니다')
  await button(page, '계속 입력').click()
  await expect(page).toHaveURL(/\/work$/)
  await expect(modal(page).getByLabel('양품', { exact: true })).toHaveValue('97')
  await expect(page.getByTestId('quantity-gap')).toContainText('1EA 모자랍니다')
  await expect(button(page, '수량 저장')).toBeDisabled()
  await setNumber(page, '검사 대기', '1')
  await expect(page.getByTestId('quantity-gap')).toHaveCount(0)
  await button(page, '수량 저장').click()
  await expect(page.getByTestId('quantity')).toContainText('총생산 100 · 양품 97 · 불량 2 · 검사 대기 1')

  // 오늘 작업: 진행 중으로 보인다
  await button(page, '← 오늘 작업').click()
  await expect(page.getByTestId('current-job')).toContainText(target.work_order_no as string)
  // 새로 고쳐도 하던 작업이 먼저 보인다
  await page.reload()
  await expect(page.getByTestId('current-job')).toContainText(target.work_order_no as string)
  await checkScreen(page, 'pop-1-today')
  await button(page, '현재 작업 이어하기 →').click()
  await button(page, '현재 공정 실적 저장').click()

  // 마감: 마킹 확인이 남으면 저장할 수 없다
  await expect(page.getByRole('heading', { name: '이번 작업의 수량을 확인하세요' })).toBeVisible()
  await expect(button(page, '확인 필요 1건')).toBeDisabled()
  if (hasLine) await expect(page.getByTestId('good-length')).toContainText(/97 × [\d,.]+ mm = [\d,.]+ m/)
  await button(page, /누르면 확인$/).click()
  await expect(button(page, '마감 조건 확인 · 저장 →')).toBeEnabled()
  await checkScreen(page, 'pop-4-finish')
  await button(page, '마감 조건 확인 · 저장 →').click()
  await modal(page).getByRole('button', { name: '모두 끝났습니다' }).click()
  await modal(page).getByRole('button', { name: '마감 저장' }).click()
  // 생산 완료는 다발로 묶고 포장까지 끝난 때다: 절단만으로는 제품 LOT이 생기지 않는다
  await expect(page.getByTestId('stacking')).toContainText('제품 LOT은 묶음·포장 공정을 마감할 때 생깁니다')
  const choices = await api<{ lines: { id: number }[] }>(admin, 'GET', `/field/orders/${target.order_id}?process_code=${PACK}`)
  const packing = await api<{ id: number }>(admin, 'POST', '/field/jobs', {
    production_order_id: target.order_id,
    process_code: PACK,
    part: '',
    work_order_line_id: choices.lines[0]?.id ?? null,
  })
  await api(admin, 'PUT', `/field/jobs/${packing.id}/checks/standard`, { result: 'ok' })
  await api(admin, 'POST', `/field/jobs/${packing.id}/start`, {})
  await page.goto(`/pop/jobs/${packing.id}/work`)
  await expect(page.getByTestId('process-strip').locator('[aria-current=step]')).toHaveText('묶음·포장')
  await button(page, '생산 · 불량 수량 입력').click()
  await setNumber(page, '총생산', '97')
  await setNumber(page, '양품', '97')
  await button(page, '수량 저장').click()
  await checkScreen(page, 'pop-5-packing')
  await button(page, '현재 공정 실적 저장').click()
  await button(page, '마감 조건 확인 · 저장 →').click()
  await modal(page).getByRole('button', { name: '모두 끝났습니다' }).click()
  await modal(page).getByRole('button', { name: '마감 저장' }).click()
  await expect(page.getByTestId('stacking')).toContainText(/제품 LOT\s*FG-/)
  const lot = /FG-[\w-]+/.exec((await page.getByTestId('stacking').textContent()) ?? '')?.[0] ?? ''

  // 사무실의 출하관리에도 바로 있다
  await page.goto('/shp-01')
  await page.locator('.ant-input-search input').first().fill(target.order_no)
  await page.keyboard.press('Enter')
  const shipped = page.locator('tr.ant-table-row').filter({ hasText: lot }).first()
  await expect(shipped).toBeVisible()
  // SHP-01: 다발번호는 작업지시번호를 따른다. 라벨에 바코드가 나오고, 찍은 번호가 맞는지 알려 준다
  if (hasLine) {
    const bundle = `${target.work_order_no}-01`
    await shipped.getByRole('button', { name: /펼치기|Expand/ }).click()
    const group = page.getByRole('group', { name: /^출하 줄 / })
    await expect(group).toContainText(bundle)
    await group.getByRole('button', { name: '다발 라벨' }).click()
    await expect(modal(page).getByRole('img', { name: `바코드 ${bundle}` })).toBeVisible()
    await page.screenshot({ path: join(OUT, 'bundle-label.png') })
    await modal(page).getByRole('button', { name: /닫\s?기/ }).click()
    const scan = group.getByLabel(/^다발번호 확인 /)
    await scan.fill('없는번호')
    await scan.press('Enter')
    await expect(group).toContainText('없는 다발번호입니다')
    await scan.fill(bundle)
    await scan.press('Enter')
    await expect(group).toContainText('이 출하의 다발입니다.')
    await expect(group).toContainText('모두 확인함')
  }
})

test('61 현장 화면 — 설비 값은 연결됐을 때만 보이고 저장은 작업자가 한다 (REQ-IOT)', async ({ page }) => {
  // 첫 테스트와 다른 공정(성형)의 작업을 연다
  const opened = await api<{ lines: { id: number }[] }>(admin, 'GET', `/field/orders/${target.order_id}?process_code=P40`)
  const job = await api<{ id: number }>(admin, 'POST', '/field/jobs', {
    production_order_id: target.order_id,
    process_code: 'P40',
    part: '',
    work_order_line_id: opened.lines[0]?.id ?? null,
  })
  await api(admin, 'PUT', `/field/jobs/${job.id}/checks/standard`, { result: 'ok' })
  await api(admin, 'POST', `/field/orders/${target.order_id}/drawing`, { drawing_no: `DW-${ctx.runId}`, revision: 'C' })
  await api(admin, 'POST', `/field/jobs/${job.id}/start`, {})

  // 수집이 늦었거나, 수집 시각이 없거나, 연결되지 않았으면 손 입력만 있다
  for (const [at, connected] of [
    [new Date(Date.now() - 120_000).toISOString(), true],
    [null, true],
    [new Date().toISOString(), false],
  ] as const) {
    await mockLine(page, () => at, connected)
    await page.goto(`/pop/jobs/${job.id}/work`)
    await expect(page.getByTestId('quantity')).toContainText('설비 값이 없습니다')
    await expect(button(page, '설비 값 확인하고 입력')).toHaveCount(0)
  }
  await mockLine(page, () => new Date().toISOString())
  await page.goto(`/pop/jobs/${job.id}/work`)
  await expect(page.getByTestId('equipment-value')).toContainText('수량 100 EA · 속도 12.5 · 코일 C-77')
  await checkScreen(page, 'pop-3b-equipment')
  // 보이기만 하고 저장되지 않는다
  const before = await api<{ total_qty: string | null }>(admin, 'GET', `/field/jobs/${job.id}`)
  expect(before.total_qty).toBeNull()
  await button(page, '설비 값 확인하고 입력').click()
  await expect(modal(page).getByLabel('총생산', { exact: true })).toHaveValue('100')
  await setNumber(page, '총생산', '98')
  await setNumber(page, '양품', '98')
  await button(page, '수량 저장').click()
  await expect(page.getByTestId('quantity')).toContainText('총생산 98')
  const after = await api<{ quantity_source: string }>(admin, 'GET', `/field/jobs/${job.id}`)
  expect(after.quantity_source).toBe('equipment_confirmed')
  // 다음 실행과 다른 화면에 남지 않게 내 작업을 끝낸다
  await api(admin, 'POST', `/field/jobs/${job.id}/stop`, {})
})
