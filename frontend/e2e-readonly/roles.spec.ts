// 역할별 첫 화면 점검(읽기 전용): 지금 떠 있는 환경에서 역할 계정마다 첫 화면을 열어 그림을 남긴다.
// 자료를 만들지 않는다(조회가 아닌 요청은 막고 실패로 센다). 실행은 `scripts/dev.sh role-shots`만 쓴다.
// 역할마다 확인하는 것:
//   - 첫 화면이 열리고 실패한 API 요청이 없다
//   - 그 역할이 할 수 없는 일의 단추가 화면에 없다(서버 권한 검사는 따로 있다. 여기서는 화면만 본다)
// 계정은 E2E_ROLE_ACCOUNTS("아이디:역할,…")로 받는다. 없으면 이 묶음은 건너뛴다(보통의 e2e-readonly).
import { expect, test } from '@playwright/test'
import { join } from 'node:path'

const OUT = process.env.E2E_OUT ?? '/tmp/e2e-out'
const ACCOUNTS = (process.env.E2E_ROLE_ACCOUNTS ?? '')
  .split(',')
  .filter(Boolean)
  .map((entry) => entry.split(':') as [string, string])

// 역할 → 첫 화면에 있으면 안 되는 단추(그 역할에게 권한이 없는 일)
const FORBIDDEN: Record<string, string[]> = {
  estimator: ['작업지시 만들기', '공정 실적 넣기', '실적 넣기', '입고 등록', '출하 처리', '출하 등록·완료'],
  production: ['견적 시작', '입고 등록', '출하 처리', '출하 등록·완료'],
  logistics: ['견적 시작', '확인하기', '작업지시 만들기', '공정 실적 넣기', '실적 넣기'],
  viewer: ['견적 시작', '확인하기', '작업지시 만들기', '공정 실적 넣기', '실적 넣기', '입고 등록', '출하 처리', '출하 등록·완료'],
  admin: [],
}

test.skip(ACCOUNTS.length === 0, '역할 계정이 없습니다(scripts/dev.sh role-shots로 실행).')

for (const [loginId, role] of ACCOUNTS) {
  test(`첫 화면(${role}) — 자기 일만 보이고 권한 없는 단추가 없다`, async ({ browser, baseURL }) => {
    const context = await browser.newContext({ baseURL })
    const login = await context.request.post('/api/auth/login', {
      data: { login_id: loginId, password: process.env.E2E_PASSWORD ?? '' },
      headers: { 'X-CSRF-Protection': '1' },
    })
    expect(login.ok(), `로그인 ${loginId}`).toBeTruthy()
    const page = await context.newPage()
    const failedRequests: string[] = []
    const writes: string[] = []
    page.on('response', (response) => {
      const url = new URL(response.url())
      if (url.pathname.startsWith('/api/') && response.status() >= 400) {
        failedRequests.push(`${response.status()} ${response.request().method()} ${url.pathname}`)
      }
    })
    await page.route('**/api/**', async (route) => {
      const method = route.request().method()
      if (method === 'GET' || method === 'HEAD') {
        await route.continue()
      } else {
        writes.push(`${method} ${new URL(route.request().url()).pathname}`)
        await route.abort()
      }
    })
    await page.goto('/')
    await expect(page.getByRole('heading', { name: /님이 지금 할 일/ })).toBeVisible()
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => undefined)
    await expect(page.locator('.ant-spin-spinning:visible')).toHaveCount(0, { timeout: 30_000 })
    await page.screenshot({ path: join(OUT, `home-${role}.png`), fullPage: true })
    const content = page.locator('.ant-layout-content').first()
    for (const name of FORBIDDEN[role] ?? []) {
      await expect(content.getByRole('button', { name, exact: true }), `${role}: "${name}" 단추`).toHaveCount(0)
    }
    // 납기가 지난 건은 "납기 임박"에 없다(따로 "납기 지남"에 있다)
    const soon = content.locator('[aria-label^="납기 임박"]')
    if ((await soon.count()) > 0) await expect(soon.first()).not.toContainText('지남')
    // 2026-12-23 PM 결정: 화면 어디에도 "가상"·"synthetic" 글자가 없다
    await expect.soft(page.locator('body'), '화면의 가상·synthetic 글자').not.toContainText(/가상|synthetic/i)
    expect.soft(failedRequests, '실패한 API 요청').toEqual([])
    expect(writes, '조회가 아닌 요청(막았습니다)').toEqual([])
    await context.close()
  })
}
