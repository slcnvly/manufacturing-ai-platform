// 브라우저 자동 테스트 공통 도우미.
// - 화면마다 콘솔 오류와 실패한 API 요청을 모아, 그 화면에서 일부러 낸 실패(allow)가 아니면 테스트를 실패시킨다.
// - 화면마다 전체 캡처를 E2E_OUT에 남긴다(파일 이름 = 테스트 번호).
import { test as base, expect, type APIRequestContext, type Locator, type Page } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

export const OUT = process.env.E2E_OUT ?? '/tmp/e2e-out'
export const STATE_DIR = join(tmpdir(), 'kd-e2e-state')
export const FIXTURES = process.env.E2E_FIXTURES ?? '/fixtures'
export type Role = 'admin' | 'estimator' | 'production' | 'logistics' | 'viewer'
export const LOGIN_IDS: Record<Role, string> = {
  admin: 'e2e_admin',
  estimator: 'e2e_est',
  production: 'e2e_prod',
  logistics: 'e2e_logi',
  viewer: 'e2e_view',
}

export function stateOf(role: Role): string {
  return join(STATE_DIR, `${role}.json`)
}

// 준비 단계(global-setup)가 API로 만들어 둔 가상 자료의 번호들
export interface RunContext {
  runId: string
  prefixA: string
  prefixB: string
  processCodes: string[]
  processNames: Record<string, string>
  requiredInspections: { code: string; name: string }[]
  lotInspection: { code: string; name: string }
  claimType: { code: string; name: string }
  supplierName: string
  // 출하·클레임까지 끝난 제작 건
  shipped: { id: number; orderNo: string; workOrderNo: string; productLotNo: string; shipmentNo: string; claimNo: string }
  // 공정 3개까지만 진행한 제작 건(검사·출하 전)
  open: { id: number; orderNo: string }
  // 아직 제작 건이 없는 수주번호(화면에서 제작 건 등록에 쓴다)
  candidateOrderNo: string
  materialLotNo: string
}

export function runContext(): RunContext {
  return JSON.parse(readFileSync(join(STATE_DIR, 'context.json'), 'utf-8')) as RunContext
}

// 한국 시간 기준 "YYYY-MM-DD HH:mm"(daysAgo일 전). 화면의 날짜 칸에 넣는 값.
export function kst(daysAgo: number, withTime = true): string {
  const shifted = new Date(Date.now() - daysAgo * 86_400_000 + 9 * 3_600_000).toISOString()
  return withTime ? `${shifted.slice(0, 10)} ${shifted.slice(11, 16)}` : shifted.slice(0, 10)
}

export function iso(daysAgo: number): string {
  return new Date(Date.now() - daysAgo * 86_400_000).toISOString()
}

export async function api<T>(
  request: APIRequestContext,
  method: 'GET' | 'POST' | 'PUT' | 'PATCH',
  path: string,
  data?: unknown,
): Promise<T> {
  const response = await request.fetch(`/api${path}`, {
    method,
    data,
    headers: method === 'GET' ? {} : { 'X-CSRF-Protection': '1' },
  })
  if (!response.ok()) {
    throw new Error(`${method} ${path} → ${response.status()}`)
  }
  return (await response.json()) as T
}

interface Watch {
  // 이 화면에서 일부러 내는 실패 응답의 상태 코드(예: 거부 확인용 409)
  allow: (...statuses: number[]) => void
}

export const test = base.extend<{ watch: Watch }>({
  watch: [
    async ({ page }, use, testInfo) => {
      const consoleErrors: string[] = []
      const failedRequests: { status: number; text: string }[] = []
      const allowed = new Set<number>()
      page.on('console', (message) => {
        if (message.type() === 'error') consoleErrors.push(message.text())
      })
      page.on('pageerror', (error) => consoleErrors.push(`pageerror: ${error.message}`))
      page.on('response', (response) => {
        const url = new URL(response.url())
        if (url.pathname.startsWith('/api/') && response.status() >= 400) {
          failedRequests.push({
            status: response.status(),
            text: `${response.status()} ${response.request().method()} ${url.pathname}`,
          })
        }
      })
      await use({ allow: (...statuses) => statuses.forEach((s) => allowed.add(s)) })
      const number = testInfo.title.split(' ')[0]
      await page.screenshot({ path: join(OUT, `${number}.png`), fullPage: true }).catch(() => undefined)
      const badRequests = failedRequests.filter((r) => !allowed.has(r.status)).map((r) => r.text)
      // 브라우저는 실패한 응답마다 "Failed to load resource … status of NNN"을 콘솔 오류로 남긴다
      const badConsole = consoleErrors.filter((text) => {
        const match = /status of (\d{3})/.exec(text)
        return !(match && allowed.has(Number(match[1])))
      })
      expect.soft(badRequests, '실패한 API 요청').toEqual([])
      expect.soft(badConsole, '브라우저 콘솔 오류').toEqual([])
    },
    { auto: true },
  ],
})

export { expect }

// 견적 작성 화면(QTE-03)의 한 흐름: 자료 고르기 → 견적 만들기(추정·없음 표시) → 없는 값 넣기 →
// 추정 한꺼번에 확인 → 확정 → 새 판. 단계마다 화면 그림을 E2E_OUT에 남긴다(파일 이름 = shot-단계).
// 묶음과 칸은 회사마다 다르므로 값의 상태 표시(data-state)와 공통 단추만 본다.
export async function estimateFlow(page: Page, sourceText: string, shot: string): Promise<void> {
  await page.goto('/qte-03')
  await expect(page.getByRole('tab', { name: '견적 작성' })).toHaveAttribute('aria-selected', 'true')
  const source = page.getByLabel('견적을 시작할 자료')
  await source.click()
  await page.keyboard.type(sourceText)
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: sourceText }).first().click()
  await page.getByRole('button', { name: '견적 작성 시작' }).click()
  await expect(toast(page, /견적 ES-\d{6}-\d+을 만들었습니다\. 추정 \d+건, 없음 \d+건 포함/)).toBeVisible()
  await expect(page).toHaveURL(/estimate=\d+/)
  // 값이 없어도 합계가 나오고 합계 옆에 건수가 보인다. 색과 글자를 함께 쓴다
  // 상태 띠 한 줄: "없음 n · 추정 n", 다음 확인. 색과 글자를 함께 쓴다. 데이터 종류 표시는 없다(2026-12-23 PM 결정)
  const band = page.getByLabel('견적 상태')
  const summary = page.getByTestId('estimate-summary-text')
  await expect(summary).toHaveText(/없음 [1-9]\d* · 추정 \d+/)
  await expect(band).not.toContainText(/가상|synthetic/i)
  await expect(page.getByLabel('합계 표')).toContainText('합계')
  // 합계와 확인 필요 묶음은 오른쪽 칸에 늘 보인다. 아래의 긴 목록 표는 없다
  await expect(page.getByLabel('합계 요약')).toContainText('합계')
  await expect(page.getByText(/확인 필요 사항 \d+건/)).toHaveCount(0)
  const missing = page.locator('.estimate-cell[data-state="missing"]')
  const estimated = page.locator('.estimate-cell[data-state="estimated"]')
  await expect(missing.first()).toContainText('없음')
  await expect(estimated.first()).toContainText('추정')
  // 머리 칸(받는 곳 … 견적 번호)을 고칠 수 있다
  const head = page.getByLabel('견적서 머리 칸')
  await head.getByLabel('납기').fill('협의 후 4주')
  await head.getByLabel('납기').press('Enter')
  await expect(head.getByLabel('납기')).toHaveValue('협의 후 4주')
  await expect(page.locator('button').filter({ hasText: /^확\s?정$/ })).toBeDisabled()
  await page.screenshot({ path: join(OUT, `${shot}-1-made.png`), fullPage: true })
  // "다음 확인"을 누르면 첫 묶음이 펼쳐지고(이유·근거) 그 칸으로 간다
  const side = page.getByLabel('확인 필요')
  await band.getByRole('button', { name: '다음 확인' }).click()
  await expect(side.locator('.estimate-group[data-open="true"]')).toHaveCount(1)
  // 없음(빨강): 첫 묶음은 "해당 없음(0이 맞음)"으로, 나머지는 값을 넣는다. 넣을 때마다 줄어든다
  const before = await missing.count()
  // (머리 칸의 "없음" 줄은 펼치는 묶음이 아니다. 값 묶음만 고른다)
  await side.locator('.estimate-group[data-state="missing"][data-open]').first().click()
  await side.getByRole('button', { name: '해당 없음(0이 맞음)' }).click()
  await expect(page.locator('.estimate-cell[data-origin="zero_ok"]').first()).toContainText('해당 없음(확인함)')
  let left = await missing.count()
  expect(left).toBeLessThan(before)
  while (left > 0) {
    const input = missing.first().locator('input')
    await input.fill('120000')
    await input.press('Enter')
    await expect(missing).toHaveCount(left - 1)
    left -= 1
  }
  // 받는 곳·유효기간이 비어 있으면 확인 목록에 빨강 "없음"으로 남고 확정되지 않는다. 적으면 사라진다
  await fillRequiredHead(page)
  await expect(summary).toHaveText(/없음 0 · 추정 \d+/)
  await page.screenshot({ path: join(OUT, `${shot}-2-filled.png`), fullPage: true })
  // 추정(노랑)은 한꺼번에 확인한다
  await band.getByRole('button', { name: '추천값 모두 그대로 씀' }).click()
  await expect(estimated.first()).toContainText('추정·확인')
  // antd는 두 글자 단추에 빈칸을 넣는다("확 정"). 저장 중 표시 그림이 이름에 섞일 수 있어 글자로 찾는다
  const confirm = band.locator('button').filter({ hasText: /^확\s?정$/ })
  await expect(confirm).toBeEnabled()
  // 확정 단추는 바로 확정하지 않고 확인 창을 띄운다: 받는 곳, 유효기간, 합계, 되돌릴 수 없다는 말
  await confirm.click()
  const ask = dialog(page)
  await expect(ask).toContainText('이 견적을 확정할까요?')
  const asked = ask.getByLabel('확정할 내용')
  await expect(asked).toContainText(`받는 곳${await head.getByLabel('받는 곳').inputValue()}`)
  await expect(asked).toContainText(`유효기간${await head.getByLabel('유효기간').inputValue()}`)
  await expect(asked).toContainText(/합계\(부가세 별도\)[\d,]+ 원/)
  await expect(ask).toContainText('확정하면 금액이 고정되고 되돌릴 수 없습니다')
  await page.screenshot({ path: join(OUT, `${shot}-2b-confirm-dialog.png`), fullPage: true })
  // 취소하면 그대로 작성 중이다(고칠 수 있고, 확정 단추가 그대로 있다)
  await ask.getByRole('button', { name: '취소' }).click()
  await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  await expect(page.locator('.ant-tag').filter({ hasText: '작성 중(자동 저장)' })).toBeVisible()
  await expect(page.locator('.ant-tag').filter({ hasText: /^최종$/ })).toHaveCount(0)
  await expect(head.getByLabel('납기')).toBeEditable()
  await expect(confirm).toBeEnabled()
  // 다시 눌러 창에서 확정을 누르면 확정된다
  await confirmInDialog(page)
  await expect(page.locator('.ant-tag').filter({ hasText: /^최종$/ }).first()).toBeVisible()
  await expect(page.locator('.ant-steps').first()).toContainText('확정(최종)')
  // 확정한 뒤: 확인한 추정은 작은 "추천값" 표시만, 고친 기록은 무엇을 고쳤는지 보인다
  await expect(estimated.first().locator('.ant-tag')).toHaveText('추천값')
  // 상태 띠와 목록은 "추정 n" 대신 확인이 끝났다고 말한다
  await expect(summary).toHaveText(/^확인 끝(\(추천값 \d+칸\))?$/)
  await expect(page.getByText(/: 없음 → /).first()).toBeVisible()
  await page.screenshot({ path: join(OUT, `${shot}-3-confirmed.png`), fullPage: true })
  // 확정한 판은 고치지 않고 새 판을 만든다
  await page.getByRole('button', { name: '새 판 만들기' }).click()
  await expect(toast(page, '판 2을 만들었습니다.')).toBeVisible()
  await expect(page.getByText(/ES-\d{6}-\d+ · 판 2/)).toBeVisible()
}

// 상태 띠의 확정 단추를 누르고, 뜨는 확인 창에서 확정을 누른다.
// antd는 두 글자 단추에 빈칸을 넣는다("확 정"). 저장 중 표시 그림이 이름에 섞일 수 있어 글자로 찾는다
export async function confirmInDialog(page: Page): Promise<void> {
  const confirm = page.getByLabel('견적 상태').locator('button').filter({ hasText: /^확\s?정$/ })
  await expect(confirm).toBeEnabled()
  await confirm.click()
  const ask = dialog(page)
  await expect(ask).toContainText('확정하면 금액이 고정되고 되돌릴 수 없습니다')
  await ask.locator('button').filter({ hasText: /^확\s?정$/ }).click()
  await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
}

// 확정에 필요한 머리 칸(받는 곳, 유효기간)을 채운다. 비어 있는 칸은 확인 목록에 빨강 "없음"으로 나와 있고,
// 적으면 그 줄이 사라진다. 이미 차 있는 칸은 그대로 둔다.
export async function fillRequiredHead(page: Page): Promise<void> {
  const head = page.getByLabel('견적서 머리 칸')
  const side = page.getByLabel('확인 필요')
  for (const [label, text] of [
    ['받는 곳', '시험 거래처'],
    ['유효기간', '견적일로부터 30일'],
  ]) {
    const line = side.locator('.estimate-group[data-state="missing"]').filter({ hasText: `${label} · 적어야 확정됩니다` })
    if ((await head.getByLabel(label).inputValue()) !== '') {
      await expect(line).toHaveCount(0)
      continue
    }
    await expect(line).toBeVisible()
    await head.getByLabel(label).fill(text)
    await head.getByLabel(label).press('Tab')
    await expect(line).toHaveCount(0)
    await expect(head.getByLabel(label)).toHaveValue(text)
  }
}

// 끝까지 가는 한 건의 앞쪽(QTE-03): 자료에서 견적을 만들어 건명을 적고(필요하면 받는 곳도 고르고)
// 없는 값을 넣고 추정을 확인해 확정한다. 확정하면 "이어진 서류"에 다음 할 일이 보인다.
export async function confirmEstimate(page: Page, sourceText: string, title: string, shot: string, pickCustomer = false): Promise<void> {
  await page.goto('/qte-03')
  const source = page.getByLabel('견적을 시작할 자료')
  await source.click()
  await page.keyboard.type(sourceText)
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: sourceText }).first().click()
  await page.getByRole('button', { name: '견적 작성 시작' }).click()
  // 이 자료로 만든 견적이 앞의 테스트에서 이미 생겼으면 서버가 만들지 않고 묻는다(부르는 쪽에서 409를 허용한다)
  const asked = page.locator('.ant-modal').filter({ hasText: '이미 있습니다' })
  await expect(async () => {
    expect((await asked.isVisible()) || /estimate=\d+/.test(page.url())).toBe(true)
  }).toPass({ timeout: 20_000 })
  if (await asked.isVisible()) await asked.getByRole('button', { name: '새로 하나 더 만들기' }).click()
  await expect(page).toHaveURL(/estimate=\d+/)
  const head = page.getByLabel('견적서 머리 칸')
  await head.getByLabel('건명').fill(title)
  await head.getByLabel('건명').press('Enter')
  await expect(row(page, title)).toBeVisible()
  if (pickCustomer) {
    // 목록의 첫 거래처를 고른다. 전체 실행에서는 이 시점에 화면이 잠깐 멈칫해 목록이 다 그려지기 전에
    // 누르기가 나가고, 그러면 아무것도 골라지지 않는다(혼자 돌리면 통과, 전체 실행에서만 실패했다).
    // 그래서 값이 들어갈 때까지 "열려 있지 않으면 열고 → 첫 줄 누르기"를 다시 한다.
    const customer = head.getByLabel('받는 곳')
    await expect(async () => {
      if ((await customer.getAttribute('aria-expanded')) !== 'true') await customer.click({ timeout: 3_000 })
      await page.locator('.ant-select-dropdown:visible .ant-select-item-option').first().click({ timeout: 3_000 })
      await expect(customer).not.toHaveValue('', { timeout: 3_000 })
    }).toPass({ timeout: 30_000 })
  }
  await fillRequiredHead(page)
  const missing = page.locator('.estimate-cell[data-state="missing"]')
  for (let left = await missing.count(); left > 0; left -= 1) {
    const input = missing.first().locator('input')
    await input.fill('120000')
    await input.press('Enter')
    await expect(missing).toHaveCount(left - 1)
  }
  const band = page.getByLabel('견적 상태')
  await band.getByRole('button', { name: '추천값 모두 그대로 씀' }).click()
  await confirmInDialog(page)
  await expect(page.locator('.ant-tag').filter({ hasText: /^최종$/ }).first()).toBeVisible()
  const chain = page.getByLabel('이어진 서류')
  await expect(chain).toContainText('다음 할 일: 작업지시 만들기')
  await page.screenshot({ path: join(OUT, `${shot}-1-confirmed.png`), fullPage: true })
}

// 끝까지 가는 한 건의 뒤쪽(PRC-01): 작업지시를 만드는 역할의 할 일에 그 견적이 뜨고, 줄을 누르면
// 도면·견적·작업지시·출하가 한 화면에 열리며, 거기서 작업지시를 만든다. 만들면 할 일에서 빠진다.
export async function makeWorkOrdersFromTodo(page: Page, title: string, shot: string): Promise<void> {
  await page.goto('/prc-01')
  const todo = page.getByLabel('할 일: 작업지시 만들기')
  await expect(todo).toBeVisible()
  await row(todo, title).click()
  const chain = page.locator('.ant-drawer').getByLabel('이어진 서류')
  await expect(chain).toContainText('다음 할 일: 작업지시 만들기')
  await page.screenshot({ path: join(OUT, `${shot}-2-todo.png`), fullPage: true })
  await chain.getByRole('button', { name: '작업지시 만들기' }).click()
  await page.locator('.ant-modal-footer button.ant-btn-primary').click()
  await expect(toast(page, /작업지시 \d+건을 만들었습니다\./)).toBeVisible()
  // 현장 단위 견적을 쓰는 회사는 여덟 단계를 보여 주고, 바로 다음 일이 원자재 입고다
  const next = (await chain.getByLabel('이 주문의 단계').count()) > 0 ? '원자재(코일) 입고' : '생산·출하 등록'
  await expect(chain).toContainText(`다음 할 일: ${next}`)
  await expect(chain.locator('tr.ant-table-row').first()).toBeVisible()
  await expect(chain.getByRole('link', { name: '작업지시·공정 실적' })).toBeVisible()
  await page.screenshot({ path: join(OUT, `${shot}-3-work-orders.png`), fullPage: true })
  await page.locator('.ant-drawer-close').click()
  await expect(row(todo, title)).toHaveCount(0)
}

// 역할별 첫 화면: 그 역할의 할 일 묶음과 "지금 처리할 것"이 보인다. 화면 그림은 home-<역할>.png.
// board: 이 역할의 첫 화면에 "지금 처리할 것" 표가 있는가(자기 단계가 없는 역할에게는 표가 없다)
export async function homeScreen(page: Page, shot: string, sections: string[], board = true): Promise<void> {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: /님이 지금 할 일/ })).toBeVisible()
  for (const section of sections) {
    await expect(page.getByLabel(section, { exact: true })).toBeVisible()
  }
  await expect(page.getByLabel('지금 처리할 것', { exact: true })).toHaveCount(board ? 1 : 0)
  await expectNoSyntheticWords(page)
  await page.screenshot({ path: join(OUT, `${shot}.png`), fullPage: true })
}

// 입고관리(INB-01)의 "오늘 들어올 것": 입고 예정의 한 줄에서 "입고 등록"을 누르면 그 예정의 값이 든
// 창이 열리고, 저장하면 그 줄이 빠지고 "오늘 입고"에 새 LOT이 뜬다. 가상 생성기가 만든 예정을 쓴다.
export async function receiveFromPlan(page: Page, shot: string): Promise<void> {
  await page.goto('/inb-01')
  const arriving = page.getByLabel('오늘 들어올 것', { exact: true })
  const line = arriving.locator('tr.ant-table-row').first()
  await expect(line).toBeVisible()
  await page.screenshot({ path: join(OUT, `${shot}-1-arriving.png`), fullPage: true })
  // 줄의 글자는 칸 사이에 빈칸 없이 붙어 나온다("… (지남)VPO-…"). 번호는 영문 대문자로 시작한다
  const planNo = /[A-Z]+-\d{6}-\d{2}/.exec((await line.textContent()) ?? '')?.[0] ?? ''
  expect(planNo).not.toBe('')
  const before = await arriving.locator('tr.ant-table-row').count()
  await line.getByRole('button', { name: '입고 등록' }).click()
  const form = dialog(page)
  await expect(form.getByText(`입고 예정 ${planNo}의 값이 들어 있습니다.`, { exact: false })).toBeVisible()
  // 재질·규격·중량이 미리 들어 있다(다시 치지 않는다)
  await expect(field(form, '재질').locator('input')).not.toHaveValue('')
  await expect(field(form, '중량(kg)').locator('input')).not.toHaveValue('')
  await page.screenshot({ path: join(OUT, `${shot}-2-form.png`), fullPage: true })
  await save(page)
  const saved = toast(page, /저장했습니다\. 원자재 LOT (\S+)/)
  await expect(saved).toBeVisible()
  const lotNo = /원자재 LOT (\S+)/.exec((await saved.textContent()) ?? '')?.[1] ?? ''
  // 저장됐다: 들어올 것에서 빠지고 오늘 입고에 그 LOT이 있다. 다시 열어도 같다
  await expect(arriving.getByText(planNo)).toHaveCount(0)
  await page.reload()
  await expect(page.getByLabel('오늘 입고', { exact: true }).getByText(lotNo)).toBeVisible()
  await expect(arriving.getByText(planNo)).toHaveCount(0)
  if (before > 1) await expect(arriving.locator('tr.ant-table-row')).toHaveCount(before - 1)
}

export function dialog(page: Page): Locator {
  // 서랍(Drawer)·달력도 dialog 역할이라, 모달 창만 고른다
  // 닫힌 모달이 DOM에 남아 있을 수 있어, 보이는 버튼이 든 모달만 고른다
  return page.locator('.ant-modal').filter({ has: page.locator('button:visible') }).last()
}

export function field(scope: Locator | Page, label: string): Locator {
  // 라벨 글자가 정확히 같은 칸(text="…"는 앞뒤 공백을 뺀 전체 일치)
  // filter의 has는 바깥 칸을 기준으로 찾으므로 화면(page)에서 시작하는 선택자를 줘야 한다
  const page = 'page' in scope ? scope.page() : scope
  return scope.locator('.ant-form-item').filter({ has: page.locator(`.ant-form-item-label >> text="${label}"`) })
}

export async function fill(scope: Locator | Page, label: string, value: string): Promise<void> {
  await field(scope, label).locator('input, textarea').first().fill(value)
}

// antd Select: 열고, 글자를 쳐서 걸러 낸 뒤 그 글자가 든 선택지를 누른다.
export async function choose(page: Page, scope: Locator | Page, label: string, text: string): Promise<void> {
  const select = field(scope, label).locator('.ant-select')
  await select.click()
  // 검색할 수 있는 목록에서만 글자를 친다. 검색이 없는 목록에서는 글자(특히 빈칸)가 단축키로 먹어
  // 맨 위 항목이 골라지거나 목록이 다시 열린다(이름에 빈칸이 있는 항목에서 가끔 실패하던 원인).
  const searchable = await select.evaluate((el) => el.classList.contains('ant-select-show-search'))
  if (searchable) await page.keyboard.type(text)
  const dropdown = page.locator('.ant-select-dropdown:visible')
  const option = dropdown.locator('.ant-select-item-option').filter({ hasText: text }).first()
  // 선택지를 눌렀는데 값이 들어가지 않고 목록만 열려 있는 일이 가끔 있다(2026-11-24: 46개 중 1개꼴로
  // 세 번 실행에 두 번, 매번 다른 화면. 목록이 열리는 도중에 누른 클릭이 먹지 않는 것으로 본다).
  // 값이 들어갈 때까지 다시 누른다. "고른 값이 칸에 들어갔다"는 확인 자체는 그대로다.
  let attempt = 0
  await expect(async () => {
    attempt += 1
    // 2026-11-25 조사: 다시 누르기를 끄고 전체를 두 번, 한 목록을 80번 눌러도 재현되지 않았다(화면 결함의
    // 증거 없음. 다른 무거운 작업과 겹쳐 돌 때만 본 현상이다). 다시 생기면 원인을 좁힐 수 있게 기록한다.
    if (attempt > 1) console.warn(`[choose] 첫 클릭으로 값이 들어가지 않아 다시 누름: ${label} = ${text} (${attempt}번째)`)
    // 다시 시도할 때: 앞의 클릭이 늦게 먹어 이미 값이 들어갔으면 끝낸다(첫 시도에서는 보지 않는다.
    // 고치는 창에서는 전의 값이 이미 들어 있고, "불합격" 칸에서 "합격"을 고르는 경우처럼 글자가 겹칠 수 있다)
    if (attempt > 1 && (await dropdown.count()) === 0 && ((await select.textContent()) ?? '').includes(text)) return
    if ((await dropdown.count()) === 0) {
      await select.click()
      if (searchable) await page.keyboard.type(text)
    }
    await option.click({ timeout: 5_000 })
    await expect(select).toContainText(text, { timeout: 2_000 })
  }).toPass({ timeout: 30_000 })
  // 고른 값이 칸에 들어간 것을 먼저 확인한다
  await expect(select).toContainText(text)
  // 목록이 닫혀야 그 아래의 칸·버튼을 누를 수 있다. 느린 환경에서는 목록이 열린 채 남는 일이 있어
  // (닫히는 동작이 끝나지 않음) 잠깐 기다린 뒤에도 열려 있으면 Escape로 닫는다(선택은 이미 끝났다).
  const open = page.locator('.ant-select-dropdown:visible')
  try {
    await expect(open).toHaveCount(0, { timeout: 3_000 })
  } catch {
    await select.locator('input').first().press('Escape')
    await expect(open).toHaveCount(0)
  }
}

// antd DatePicker: 값을 치고, 시각까지 받는 칸이면 달력의 "확인"을 누르고 날짜만 받는 칸이면 Tab으로 나간다.
// Enter는 쓰지 않는다(폼이 그대로 제출된다).
export async function setDate(scope: Locator | Page, label: string, value: string): Promise<void> {
  const page = 'page' in scope ? scope.page() : scope
  const input = field(scope, label).locator('input').first()
  await input.click()
  await input.fill(value)
  const ok = page.locator('.ant-picker-dropdown:visible .ant-picker-ok button')
  if ((await ok.count()) > 0) {
    await ok.click()
  } else {
    await input.press('Tab')
  }
  await expect(page.locator('.ant-picker-dropdown:visible')).toHaveCount(0)
  await expect(input).toHaveValue(value)
}

export async function clearDate(scope: Locator | Page, label: string): Promise<void> {
  const item = field(scope, label)
  await item.locator('.ant-picker').hover()
  await item.locator('.ant-picker-clear').click()
}

// 모달의 제출 버튼(저장·등록)을 누른다. 이름으로 찾지 않는다: 저장 중에는 버튼 이름에 "loading"이 붙고,
// 닫히는 중인 다른 모달이 DOM에 남아 있을 수 있다. 보이는 제출 버튼 가운데 마지막 것을 누른다.
export async function save(page: Page, name = '저장'): Promise<void> {
  const button = page.locator('.ant-modal button[type="submit"]:visible').last()
  await expect(button).toContainText(name)
  await expect(button).toBeEnabled()
  await button.click()
}

export function toast(page: Page, text: string | RegExp): Locator {
  return page.locator('.ant-message-notice').filter({ hasText: text }).first()
}

export function row(scope: Locator | Page, text: string): Locator {
  return scope.locator('tr.ant-table-row').filter({ hasText: text }).first()
}

// 점검 그림: 기능 목록(45개)의 화면을 메뉴 순서대로 열어 한 장씩 남긴다(파일 이름 = ux-<요구사항 ID>).
// 자료를 다 만든 뒤(맨 끝)에 돌려, 빈 화면이 아니라 값이 든 화면을 사람이 점검표와 대조할 수 있게 한다.
// 닫아 둔 기능은 "쓰지 않는 화면" 안내가 찍힌다. extra는 탭처럼 주소가 따로 있는 화면이다.
export async function auditShots(page: Page, extra: Record<string, string> = {}): Promise<number> {
  const features = JSON.parse(readFileSync(join(process.cwd(), 'src', 'features.json'), 'utf-8')) as {
    id: string
    path: string
  }[]
  const targets: [string, string][] = [...features.map((f): [string, string] => [f.id, f.path]), ...Object.entries(extra)]
  for (const [name, path] of targets) {
    await page.goto(path)
    await expect(page.locator('.ant-layout-content').first()).toBeVisible()
    // 표·카드가 값을 받아 그려질 때까지 기다린다(돌고 있는 표시가 없어질 때까지)
    await page.waitForLoadState('networkidle')
    await expect(page.locator('.ant-spin-spinning')).toHaveCount(0)
    // 표가 값을 받은 뒤 흐린 상태가 풀리고 메뉴가 펼쳐지는 움직임이 끝날 때까지 잠깐 둔다
    await page.waitForTimeout(400)
    await expect(page.locator('.ant-spin-spinning')).toHaveCount(0)
    await page.screenshot({ path: join(OUT, `ux-${name}.png`), fullPage: true })
  }
  return targets.length
}

// 2026-12-23 PM 결정: 화면 표시는 없애고 내부 표식만 유지. 화면 본문 어디에도 "가상"·"synthetic" 글자가 없어야 한다
// (대소문자 구분 없음). 환경 종류는 준비 단계(global-setup)가 API로 확인한다.
export async function expectNoSyntheticWords(page: Page): Promise<void> {
  await expect(page.locator('body')).not.toContainText(/가상|synthetic/i)
}

// 화면 열기: 제목이 보이고, 화면에 "가상"·"synthetic" 글자가 없어야 한다.
// 네 번째 인자는 예전에 "가상 데이터" 안내를 기대할지 정하던 값이다. 부르는 쪽이 깨지지 않게 자리만 남겨 두고 쓰지 않는다.
export async function open(page: Page, path: string, title: string, _synthetic = true): Promise<void> {
  await page.goto(path)
  await expect(page.getByRole('heading', { name: title }).first()).toBeVisible()
  await expectNoSyntheticWords(page)
}
