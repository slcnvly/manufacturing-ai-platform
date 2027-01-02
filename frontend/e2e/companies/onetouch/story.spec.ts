// "주문 따라가기"(/story): 주문 한 건을 단계마다 크게 보는 화면. 보기만 한다
// (QTE-01~03, HUB-02, PRC-01, SHP-01~03).
import { request } from '@playwright/test'
import { join } from 'node:path'
import { OUT, api, expect, expectNoSyntheticWords, stateOf, test } from '../../helpers.ts'

interface Case {
  site_id: number
  title: string
  customer_name: string
  steps: { key: string; label: string; state: string; detail: string }[]
}

test.use({ storageState: stateOf('admin'), viewport: { width: 1366, height: 768 } })

async function cases(baseURL: string | undefined): Promise<Case[]> {
  const admin = await request.newContext({ baseURL, storageState: stateOf('admin') })
  const sites = (await api<{ items: { id: number }[] }>(admin, 'GET', '/qte/sites')).items
  const out: Case[] = []
  for (const site of sites) out.push(await api<Case>(admin, 'GET', `/flow/case?site=${site.id}`))
  await admin.dispose()
  return out
}

test('60 주문 따라가기 — 메뉴 맨 위에서 열고, 여덟 단계를 화살표 키로 넘겨도 맨 위 한 줄은 그대로이고, 저장하는 요청이 없다', async ({ page, baseURL }) => {
  const writes: string[] = []
  page.on('request', (r) => {
    if (r.method() !== 'GET') writes.push(`${r.method()} ${r.url()}`)
  })
  await page.goto('/')
  await expect(page.getByRole('button', { name: '주문 따라가기' })).toBeVisible()
  await expect(page.getByRole('menuitem').first()).toHaveText('주문 따라가기')
  await page.getByRole('menuitem', { name: '주문 따라가기' }).click()
  const line = page.getByLabel('지금 보는 주문')
  await expect(line).toBeVisible()
  const head = await line.innerText()

  const all = await cases(baseURL)
  const mine = all.find((c) => head.includes(c.title))
  expect(mine).toBeDefined()
  // 끝까지 간 주문이 있으면 그 주문이 먼저 열린다
  const isOver = (c: Case) => c.steps.every((s) => s.state === 'done' || s.state === 'skipped')
  if (all.some(isOver)) expect(isOver(mine!)).toBe(true)
  const others = all.map((c) => c.title).filter((t) => !mine!.title.includes(t) && !t.includes(mine!.title))

  const rail = page.getByLabel('여덟 단계').getByRole('button')
  await expect(rail).toHaveCount(8)
  await rail.first().click()
  for (const step of mine!.steps) {
    await expect(page.getByLabel(`${step.label} 단계`, { exact: true })).toBeVisible()
    await expect(line).toHaveText(await line.innerText())
    expect(await line.innerText()).toBe(head)
    const text = await page.locator('.story').innerText()
    for (const other of others) expect(text, `${step.label} 단계에 다른 주문`).not.toContain(other)
    // 한 화면에 들어온다(스크롤 없음)
    expect(await page.evaluate(() => document.documentElement.scrollHeight <= window.innerHeight)).toBe(true)
    await page.keyboard.press('ArrowRight')
  }
  // 새로 고쳐도 같은 주문, 같은 단계
  await rail.nth(2).click().catch(() => page.goto(`/story?site=${mine!.site_id}&step=3`))
  await expect(page.getByLabel('견적 단계', { exact: true })).toBeVisible()
  await page.reload()
  await expect(page.getByLabel('견적 단계', { exact: true })).toBeVisible()
  await expectNoSyntheticWords(page)
  await page.screenshot({ path: join(OUT, '60-주문따라가기.png') })
  expect(writes).toEqual([])
})

test('61 주문 따라가기 — 진행 중인 주문은 지금 단계가 열리고 지금 할 일이 한 줄로 보인다', async ({ page, baseURL }) => {
  const going = (await cases(baseURL)).find((c) => c.steps.some((s) => s.state === 'now'))
  expect(going).toBeDefined()
  await page.goto(`/story?site=${going!.site_id}`)
  const now = going!.steps.find((s) => s.state === 'now')!
  await expect(page.getByLabel(`${now.label} 단계`, { exact: true })).toBeVisible()
  await expect(page.getByLabel('지금 할 일')).toContainText('지금 할 일:')
})

test('62 주문 따라가기 — 없는 주문을 열면 까닭을 적는다', async ({ page }) => {
  // 없는 번호(404)는 일부러 낸 것이라 오류로 세지 않는다
  await page.route('**/api/flow/case?site=999999', (route) => route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"이 번호의 주문을 찾을 수 없습니다."}' }))
  await page.goto('/story?site=999999')
  await expect(page.getByText('이 번호의 주문을 찾을 수 없습니다.')).toBeVisible()
})

test.describe('금액을 볼 수 없는 역할', () => {
  test.use({ storageState: stateOf('production') })
  test('63 주문 따라가기 — 생산 담당에게는 견적 금액이 보이지 않는다', async ({ page, baseURL }) => {
    const quoted = (await cases(baseURL)).find((c) => c.steps.find((s) => s.key === 'estimate')?.state === 'done')
    test.skip(quoted === undefined, '확정한 견적이 있는 현장이 없다')
    await page.goto(`/story?site=${quoted!.site_id}&step=3`)
    await expect(page.getByText('견적 금액은 대표와 견적 담당만 볼 수 있습니다.')).toBeVisible()
    expect(await page.locator('.story').innerText()).not.toMatch(/\d원/)
  })
})
