// 읽기 전용 화면 점검: 기능 45개의 화면을 하나씩 열어 본다. 아무것도 누르지 않고, 자료를 만들지 않는다.
// 화면마다 확인하는 것:
//   - 화면이 열린다("페이지를 찾을 수 없습니다"·"준비 중"·권한 없음·빨간 오류 안내가 아니다)
//   - 실패한 API 응답(400 이상)과 브라우저 콘솔 오류가 없다
//   - 조회(GET)가 아닌 API 요청을 보내지 않는다(보내려 하면 막고 실패로 센다)
//   - 화면에 이 환경의 회사 이름이 보인다
//   - 화면에 "가상"·"synthetic" 글자가 없다(2026-12-23 PM 결정: 화면 표시는 없애고 내부 표식만 유지)
// 실제 데이터 환경에서도 돌릴 수 있다(scripts/dev.sh e2e-readonly).
import { expect, test } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import features from '../src/features.json' with { type: 'json' }
import { ENVIRONMENT, STATE } from './setup.ts'

const OUT = process.env.E2E_OUT ?? '/tmp/e2e-out'

test.use({ storageState: STATE })

for (const feature of features) {
  test(`${feature.id} ${feature.menu} > ${feature.name}`, async ({ page }) => {
    const environment = JSON.parse(readFileSync(ENVIRONMENT, 'utf-8')) as { company_name: string }
    const consoleErrors: string[] = []
    const failedRequests: string[] = []
    const writes: string[] = []
    page.on('console', (message) => {
      if (message.type() === 'error') consoleErrors.push(message.text())
    })
    page.on('pageerror', (error) => consoleErrors.push(`pageerror: ${error.message}`))
    page.on('response', (response) => {
      const url = new URL(response.url())
      if (url.pathname.startsWith('/api/') && response.status() >= 400) {
        failedRequests.push(`${response.status()} ${response.request().method()} ${url.pathname}`)
      }
    })
    // 조회가 아닌 요청은 서버에 닿기 전에 막는다
    await page.route('**/api/**', async (route) => {
      const method = route.request().method()
      if (method === 'GET' || method === 'HEAD') {
        await route.continue()
      } else {
        writes.push(`${method} ${new URL(route.request().url()).pathname}`)
        await route.abort()
      }
    })

    await page.goto(feature.path)
    const content = page.locator('.ant-layout-content, main').first()
    await expect(content).toBeVisible()
    // 로고 그림 안에 회사 이름이 든 회사는 글자 없이 로고만 보인다. 그때는 로고의 대체 글이 회사 이름이다.
    const company = page
      .getByText(environment.company_name)
      .or(page.getByRole('img', { name: environment.company_name, exact: true }))
    await expect(company.first()).toBeVisible()
    // 처음 조회가 끝날 때까지 기다린다(주기적으로 다시 조회하는 화면이 있어 잠깐만 기다린다)
    await page.waitForLoadState('networkidle', { timeout: 15_000 }).catch(() => undefined)
    await expect(page.locator('.ant-spin-spinning:visible')).toHaveCount(0, { timeout: 30_000 })
    await page.screenshot({ path: join(OUT, `${feature.id}.png`), fullPage: true }).catch(() => undefined)

    await expect(content).not.toContainText('페이지를 찾을 수 없습니다')
    await expect(content).not.toContainText('이 기능을 사용할 권한이 없습니다')
    await expect(content).not.toContainText('준비 중')
    await expect(content).not.toBeEmpty()
    // 2026-12-23 PM 결정: 화면 어디에도 "가상"·"synthetic" 글자가 없다(내부 표식은 API로만 확인한다)
    await expect.soft(page.locator('body'), '화면의 가상·synthetic 글자').not.toContainText(/가상|synthetic/i)
    expect.soft(await page.locator('.ant-alert-error:visible').allInnerTexts(), '빨간 오류 안내').toEqual([])
    expect.soft(failedRequests, '실패한 API 요청').toEqual([])
    expect.soft(consoleErrors, '브라우저 콘솔 오류').toEqual([])
    expect.soft(writes, '조회가 아닌 요청(막음)').toEqual([])
  })
}
