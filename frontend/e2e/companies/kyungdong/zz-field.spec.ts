// 현장 화면(/pop): 오늘 작업에서 고르기 → 확인 → 시작 → 기록 → 마감, 그리고 출하검사 → 출하 확정(PRC-01, SHP-03, SHP-01).
// 가로 태블릿(1280×800)으로 본다. 다른 화면 테스트의 자료를 바꾸지 않도록 맨 뒤(zz-)에 돈다.
import { request, type APIRequestContext, type Page } from '@playwright/test'
import { join } from 'node:path'
import { OUT, api, expect, expectNoSyntheticWords, runContext, stateOf, test } from '../../helpers.ts'

const ctx = runContext()
const WELD = '005'
const INSPECT = '009'

interface Card {
  order_id: number
  order_no: string
  work_order_no: string | null
}
interface Job {
  id: number
  inspections: {
    code: string
    name: string
    applicability: string
    standards: { item_name: string; lower_limit: string | null; upper_limit: string | null }[]
  }[]
}

test.use({ storageState: stateOf('admin'), viewport: { width: 1280, height: 800 } })
test.describe.configure({ mode: 'serial' })

let admin: APIRequestContext
let target: Card

test.beforeAll(async ({ baseURL }) => {
  admin = await request.newContext({ baseURL, storageState: stateOf('admin') })
  // 이 공정을 기다리는 건 가운데 BOM에 부위가 있는 건을 고른다(없으면 첫 건)
  const waiting = (await api<{ waiting: Card[] }>(admin, 'GET', `/field/today?process_code=${WELD}`)).waiting
  target = waiting[0]
  for (const card of waiting) {
    const choices = await api<{ parts: string[] }>(admin, 'GET', `/field/orders/${card.order_id}?process_code=${WELD}`)
    if (choices.parts.length > 0) {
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

async function pickOrder(page: Page): Promise<void> {
  await button(page, '작업 검색').click()
  await modal(page).getByLabel('번호 (스캔하거나 입력하세요)').fill(target.work_order_no ?? target.order_no)
  // 바코드 스캐너처럼 글자 뒤에 Enter
  await page.keyboard.press('Enter')
  await modal(page).locator('.pop-pick').first().click()
}

// 고를 부위가 없으면 고르는 창 없이 바로 열린다
async function choiceOf(process: string): Promise<{ parts: string[]; no_choice: boolean }> {
  return api(admin, 'GET', `/field/orders/${target.order_id}?process_code=${process}`)
}

test('60 현장 화면 — 고르기, 확인, 시작, 공수 기록, 마감', async ({ page, watch }) => {
  await page.goto('/')
  await page.getByRole('menuitem', { name: '현장 화면' }).click()
  await expect(page).toHaveURL(/\/pop$/)
  await expect(page.locator('.ant-layout-sider')).toHaveCount(0)
  const choice = await choiceOf(WELD)
  await pickOrder(page)
  if (!choice.no_choice) {
    await expect(modal(page)).toContainText('작업 고르기')
    if (choice.parts.length > 0) {
      await expect(button(page, '이 작업 열기 →')).toBeDisabled()
      await modal(page).getByRole('button', { name: choice.parts[0], exact: true }).click()
    }
    await button(page, '이 작업 열기 →').click()
  }

  // 시작 전 확인: 남은 것이 노란 줄에 보이고 시작 단추가 꺼져 있다
  await expect(page.getByRole('heading', { name: '이번 제작의 기준을 확인하세요' })).toBeVisible()
  // 지금 어느 주문인지 보이고, 새로 고쳐도 같은 주문의 같은 단계다
  await expect(page.getByTestId('pop-order')).toContainText(target.order_no)
  const here = page.url()
  await page.reload()
  await expect(page).toHaveURL(here)
  await expect(page.getByTestId('pop-order')).toContainText(target.order_no)
  await expect(page.getByTestId('pop-notice')).toContainText('남은 확인 4건')
  await expect(button(page, '확인 필요 4건')).toBeDisabled()
  await button(page, '이번 제작에 쓸 도면 승인').click()
  const no = modal(page).getByLabel('도면번호')
  if ((await no.inputValue()) === '') await no.fill(`DW-${ctx.runId}`)
  await modal(page).getByLabel('개정').fill('B')
  await button(page, '이 도면으로 승인').click()
  await expect(page.getByText('승인된 도면이 없습니다.')).toHaveCount(0)
  await checkScreen(page, 'pop-2-prep')
  await button(page, '자재 선택 · 대조').click()
  await modal(page).getByLabel('LOT 번호 (스캔하거나 입력하세요)').fill(ctx.materialLotNo)
  await page.keyboard.press('Enter')
  await expect(modal(page).locator('.pop-pick.is-selected')).toContainText('STS304')
  await button(page, '이 자재로 투입').click()
  await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  // 확인한 것은 창을 열지 않고 그 줄을 한 번 누른다. 해당 없음은 이유를 적어야 해서 창에서 한다
  const quick = button(page, /누르면 확인$/)
  const before = await quick.count()
  await quick.first().click()
  await expect(quick).toHaveCount(before - 1)
  await button(page, '준비 체크').click()
  await modal(page).getByRole('button', { name: /해당 없음/ }).click()
  await expect(button(page, '확인 저장')).toBeDisabled() // 해당 없음은 이유가 있어야 한다
  await modal(page).getByLabel('해당 없는 이유').fill('용접이 없는 부위')
  await button(page, '확인 저장').click()
  await expect(page.getByTestId('pop-notice')).toHaveCount(0)
  await button(page, '작업 시작').click()

  // 공수 기록: 저장이 실패하면 고른 값이 남고 "다시 저장"이 나온다
  await expect(page).toHaveURL(/\/work$/)
  await expect(page.getByTestId('elapsed')).toContainText('시작')
  await button(page, '중지 기록').click()
  await modal(page).getByRole('button', { name: '자재 대기' }).click()
  // 저장하지 않고 나가려 하면 묻는다. "계속 입력"을 누르면 고른 것이 그대로 있다
  await page.goBack()
  await expect(modal(page)).toContainText('저장하지 않은 값이 있습니다')
  await button(page, '계속 입력').click()
  await expect(page).toHaveURL(/\/work$/)
  await expect(modal(page).getByRole('button', { name: '자재 대기' })).toHaveAttribute('aria-pressed', 'true')
  watch.allow(503)
  await page.route('**/api/field/jobs/*/pause', (route) => route.fulfill({ status: 503, json: { detail: '잠시 뒤에 다시 하세요.' } }), { times: 1 })
  await modal(page).getByRole('button', { name: '중지 기록' }).click()
  await expect(modal(page).getByRole('alert')).toContainText('저장하지 못했습니다. 잠시 뒤에 다시 하세요.')
  await expect(modal(page).getByRole('button', { name: '자재 대기' })).toHaveAttribute('aria-pressed', 'true')
  await modal(page).getByRole('button', { name: '다시 저장' }).click()
  await expect(page.getByTestId('paused')).toContainText('중지 중 · 자재 대기')
  await button(page, '작업 재개').click()
  await expect(page.getByTestId('elapsed')).toContainText('작업 중')
  await expect(page.getByText('효율')).toHaveCount(0)
  await checkScreen(page, 'pop-3-work')

  // 오늘 작업: 진행 중으로 보인다
  await button(page, '← 오늘 작업').click()
  await expect(page.getByTestId('current-job')).toContainText(target.work_order_no ?? target.order_no)
  // 새로 고쳐도 하던 작업이 먼저 보인다
  await page.reload()
  await expect(page.getByTestId('current-job')).toContainText(target.work_order_no ?? target.order_no)
  await checkScreen(page, 'pop-1-today')
  await button(page, '현재 작업 이어하기 →').click()

  // 종료하고 완료 범위를 골라야 실적을 저장할 수 있다
  await button(page, '내 작업 종료').click()
  await expect(button(page, '공수 확인 · 작업 실적 저장')).toBeDisabled()
  await button(page, '작업 내용 · 완료 범위 고르기').click()
  await modal(page).getByRole('button', { name: '용접', exact: true }).click()
  await modal(page).getByRole('button', { name: '부위 전체' }).click()
  for (const key of ['1', '5', '0', '0']) await modal(page).getByRole('group', { name: '숫자판' }).getByRole('button', { name: key, exact: true }).click()
  await modal(page).getByRole('button', { name: '저장', exact: true }).click()
  await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  await button(page, '공수 확인 · 작업 실적 저장').click()
  await modal(page).getByRole('button', { name: '모두 끝났습니다' }).click()
  await modal(page).getByRole('button', { name: '마감 저장' }).click()
  await expect(page).toHaveURL(/\/pop\?process=005/)
  await page.getByRole('tab', { name: /완료/ }).click()
  await expect(page.locator('.pop-pick').filter({ hasText: target.work_order_no ?? target.order_no })).toBeVisible()

  // 사무실의 공정 실적에도 바로 있다
  const office = await api<{ processes: { process_code: string; started_at: string | null; ended_at: string | null }[] }>(admin, 'GET', `/prc/orders/${target.order_id}`)
  const row = office.processes.find((p) => p.process_code === WELD)
  expect(row?.started_at && row.ended_at).toBeTruthy()
})

test('61 현장 화면 — 적용하는 검사만 묻고, 끝나지 않으면 출하 확정을 막는다', async ({ page }) => {
  await page.goto(`/pop?process=${INSPECT}`)
  const choice = await choiceOf(INSPECT)
  await pickOrder(page)
  if (!choice.no_choice) await button(page, '이 작업 열기 →').click()
  await expect(page.getByRole('heading', { name: /출하검사 확인/ })).toBeVisible()
  await expect(button(page, '필수 검사 미완료')).toBeDisabled()
  await expect(page.getByTestId('pop-notice')).toContainText('적용 여부')
  await checkScreen(page, 'pop-4-inspection')

  // 기밀·진공은 해당 없음, 수압은 적용(근거를 적어야 저장된다)
  for (const [name, applies] of [['기밀 Test', false], ['진공 Test', false], ['수압 Test', true]] as const) {
    await button(page, '검사 결과 입력').click()
    await modal(page).locator('.pop-pick').filter({ hasText: name }).click()
    await modal(page).getByRole('button', { name: applies ? '적용합니다' : '해당 없습니다' }).click()
    await expect(button(page, '적용 여부 저장')).toBeDisabled()
    await modal(page).getByLabel('근거 (검사계획·도면 번호 등)').fill('승인 검사계획')
    await button(page, '적용 여부 저장').click()
    await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  }
  await expect(page.getByTestId('inspection-table')).not.toContainText('기밀 Test')

  const id = Number(/jobs\/(\d+)/.exec(page.url())?.[1])
  const job = await api<Job>(admin, 'GET', `/field/jobs/${id}`)
  for (const item of job.inspections.filter((i) => i.applicability !== 'not_applicable')) {
    await button(page, '검사 결과 입력').click()
    await modal(page).locator('.pop-pick').filter({ hasText: item.name }).click()
    for (const s of item.standards) {
      const value = s.lower_limit ?? s.upper_limit
      if (value !== null) await modal(page).getByLabel(s.item_name, { exact: true }).fill(value)
    }
    await modal(page).getByRole('button', { name: '합격', exact: true }).click()
    await button(page, '검사 결과 저장').click()
    await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  }
  // 근거자료
  await button(page, '근거자료 첨부').click()
  await modal(page).getByRole('button', { name: '수압 Test' }).click()
  await modal(page).locator('input[type=file]').setInputFiles({
    name: '성적서.png',
    mimeType: 'image/png',
    buffer: Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), Buffer.alloc(32)]),
  })
  await modal(page).getByRole('button', { name: '첨부', exact: true }).click()
  await expect(page.locator('.ant-modal:visible')).toHaveCount(0)

  // 검사가 끝나도 성적서·포장 확인이 남으면 확정하지 못한다
  await expect(button(page, '확인 필요 2건')).toBeDisabled()
  const quick = button(page, /누르면 확인$/)
  for (let left = await quick.count(); left > 0; left -= 1) {
    await quick.first().click()
    await expect(quick).toHaveCount(left - 1)
  }
  await button(page, '출하 확정').click()
  await expect(button(page, '출하 확정함')).toBeDisabled()
  // 사무실의 출하관리에도 바로 있다
  await page.goto('/shp-01')
  await page.locator('.ant-input-search input').first().fill(target.order_no)
  await page.keyboard.press('Enter')
  await expect(page.locator('tr.ant-table-row').filter({ hasText: target.order_no }).first()).toBeVisible()
})
