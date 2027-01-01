// 안내서에 적힌 순서와 단추 이름 그대로 주문 한 건을 도면부터 출하까지 누른다.
// 누르기 전마다 누를 곳에 빨간 상자를 그려 그림을 남기고(안내서에 쓰는 그림), 단계마다 걸린 시간과 누른 횟수를 적는다.
import { expect, test, type Locator, type Page } from '@playwright/test'
import { mkdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const OUT = process.env.WALK_OUT ?? '/tmp/walk-out'
const FILES = process.env.WALK_FILES ?? '/files'
const CUSTOMER_CODE = 'C-0002'
const VALIDITY = '견적일로부터 30일'

// 시연 파일(simulator/onetouch/demo_files.py)의 값과, 그 값에서 손으로 계산한 수량·중량·금액
const SETS = [
  { no: '70', name: '연습1', site: '솔빛 물류센터 신축', order: 'DM-2612-01', drawing: 'SB-101', coil: 'DMC-2612-01', first: '4200', c: '702.72', sq: '470.4', total: '2,004,900' },
  { no: '71', name: '연습2', site: '윤슬 냉장창고 증축', order: 'DM-2612-02', drawing: 'YS-201', coil: 'DMC-2612-02', first: '4500', c: '683.2', sq: '478.8', total: '1,990,600' },
  { no: '72', name: '발표용', site: '늘봄 부품공장 신축', order: 'DM-2612-03', drawing: 'NB-301', coil: 'DMC-2612-03', first: '4800', c: '757.62', sq: '499.8', total: '2,114,100' },
]
const CHANNEL_QTY = 40
const TUBE_QTY = 30

interface StepTime {
  step: string
  seconds: number
  taps: number
  typed: number
}

class Walk {
  readonly times: StepTime[] = []
  private started = Date.now()
  private taps = 0
  private typed = 0
  private shots = 0
  private step = ''

  private readonly page: Page
  private readonly dir: string

  constructor(page: Page, dir: string) {
    this.page = page
    this.dir = dir
    mkdirSync(dir, { recursive: true })
  }

  begin(step: string): void {
    this.end()
    this.step = step
    this.started = Date.now()
    this.taps = this.typed = this.shots = 0
  }

  end(): void {
    if (this.step) {
      this.times.push({ step: this.step, seconds: Math.round((Date.now() - this.started) / 100) / 10, taps: this.taps, typed: this.typed })
    }
    this.step = ''
  }

  // 누를 곳(없으면 표시 없이)을 빨간 상자로 두르고 그림을 남긴다
  async shot(...targets: Locator[]): Promise<void> {
    await this.page.evaluate('document.fonts.ready')
    for (const target of targets) await target.scrollIntoViewIfNeeded()
    // 창이 열리는 움직임이 끝나 자리가 그대로일 때까지 기다린다
    const read = () => Promise.all(targets.map((target) => target.boundingBox()))
    let boxes = await read()
    for (let tries = 0; tries < 20; tries += 1) {
      await this.page.waitForTimeout(150)
      const again = await read()
      if (JSON.stringify(again) === JSON.stringify(boxes)) break
      boxes = again
    }
    await this.page.evaluate(
      (rects) => {
        const root = (globalThis as unknown as { document: any }).document
        rects.forEach((r: { x: number; y: number; width: number; height: number } | null, i: number) => {
          if (!r) return
          const mark = root.createElement('div')
          mark.className = 'walk-mark'
          mark.style.cssText = `position:fixed;z-index:99999;pointer-events:none;border:4px solid #e11900;border-radius:8px;left:${r.x - 6}px;top:${r.y - 6}px;width:${r.width + 12}px;height:${r.height + 12}px;box-sizing:border-box`
          if (rects.length > 1) {
            const no = root.createElement('b')
            no.textContent = String(i + 1)
            no.style.cssText = 'position:absolute;left:-16px;top:-16px;width:28px;height:28px;border-radius:14px;background:#e11900;color:#fff;font:bold 17px/28px sans-serif;text-align:center'
            mark.appendChild(no)
          }
          root.body.appendChild(mark)
        })
      },
      boxes,
    )
    this.shots += 1
    await this.page.screenshot({ path: join(this.dir, `${this.step}-${this.shots}.png`) })
    await this.page.evaluate("document.querySelectorAll('.walk-mark').forEach((m) => m.remove())")
  }

  async tap(target: Locator, shoot = true): Promise<void> {
    await expect(target).toBeEnabled()
    if (shoot) await this.shot(target)
    await target.click()
    this.taps += 1
  }

  async type(target: Locator, text: string): Promise<void> {
    await target.fill(text)
    this.typed += 1
  }

  async pick(target: Locator, file: string): Promise<void> {
    await target.setInputFiles(file)
    this.taps += 2
  }
}

const modal = (page: Page) => page.locator('.ant-modal:visible').last()
const button = (page: Page, name: string | RegExp) => page.getByRole('button', { name }).last()
const next = (page: Page, name: RegExp) => page.getByRole('main').getByRole('button', { name }).first()
const bar = (page: Page) => page.getByLabel('이 주문의 진행')

// 현장 화면의 작업 하나: 준비부터 마감까지. 도면 승인과 코일은 작업지시마다 처음 작업에서 한 번, 초품 길이는 절단에서만 넣는다
async function fieldJob(page: Page, walk: Walk, quantity: number, opts: { order: string; drawing?: string; coil: string; first?: string; marking: boolean }): Promise<void> {
  // 줄이 여러 개면 전체 줄로 할지 한 줄씩 할지 묻는다. 고를 것이 없거나 앞 공정을 전체 줄로 했으면 바로 열린다
  const open = button(page, '이 작업 열기 →')
  const prep = button(page, '준비 체크')
  await expect(open.or(prep)).toBeVisible()
  if (await open.isVisible()) await walk.tap(open)
  await page.waitForURL(/\/pop\/jobs\/\d+/)
  // 지금 어느 주문을 하는지 화면 위에 늘 보인다
  await expect(page.getByTestId('pop-order')).toContainText(opts.order)
  // 준비가 덜 되면 이 단추의 글자가 "확인 필요 n건"이고 눌리지 않는다
  const start = button(page, /작업 시작/)
  await expect(prep).toBeVisible()
  if (opts.drawing) {
    await walk.tap(button(page, '이번 주문에 쓸 도면 승인'))
    // 도면번호는 수주에서 이미 채워져 있다
    await expect(modal(page).getByLabel('도면번호')).toHaveValue(opts.drawing)
    await walk.type(modal(page).getByLabel('개정'), 'A')
    await walk.tap(button(page, '이 도면으로 승인'))
    await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
    await walk.tap(button(page, '코일 LOT 스캔'))
    const lot = modal(page).locator('.pop-pick').first()
    await walk.tap(lot)
    await walk.tap(button(page, '이 자재로 투입'), false)
    await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  }
  await walk.tap(button(page, /누르면 확인$/))
  await walk.tap(start)
  await page.waitForURL(/work/)
  await walk.tap(button(page, '생산 · 불량 수량 입력'))
  await walk.tap(button(page, new RegExp(`지시 수량 ${quantity}\\s?EA 모두 양품`)))
  await walk.tap(button(page, '수량 저장'), false)
  await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  if (opts.first) {
    await walk.tap(button(page, '초품 측정값 입력'))
    await walk.type(modal(page).getByLabel(/^길이/), opts.first)
    await walk.tap(button(page, '측정값 저장'))
    await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
  }
  await walk.tap(button(page, /^현재 공정 실적 저장/))
  await page.waitForURL(/finish/)
  if (opts.marking) await walk.tap(button(page, /누르면 확인$/))
  await walk.tap(button(page, /마감 조건 확인/))
  // 묶음·포장을 마감하면 제품 LOT이 생기므로 쌓은 곳을 고른다(절단은 묻지 않는다)
  if (!opts.marking) await walk.tap(button(page, '완제품 A구역'))
  await walk.tap(button(page, '모두 끝났습니다'))
  await walk.tap(button(page, '마감 저장'), false)
  await expect(button(page, /^다음: /)).toBeVisible()
}

test.describe.configure({ mode: 'default' })

for (const set of SETS) {
  test(`${set.no} ${set.name}: 도면부터 출하까지 안내서 순서 그대로 (QTE-01~03, HUB-01, PRC-01, SHP-01~03)`, async ({ page, request, baseURL }) => {
    const walk = new Walk(page, join(OUT, set.name))
    const failed: string[] = []
    page.on('response', (r) => {
      if (new URL(r.url()).pathname.startsWith('/api/') && r.status() >= 400) failed.push(`${r.status()} ${new URL(r.url()).pathname}`)
    })
    page.on('pageerror', (e) => failed.push(e.message))
    const login = await request.post(`${baseURL}/api/auth/login`, {
      data: { login_id: process.env.WALK_LOGIN, password: process.env.WALK_PASSWORD },
      headers: { 'X-CSRF-Protection': '1' },
    })
    expect(login.ok()).toBe(true)
    await page.context().addCookies((await request.storageState()).cookies)
    // 처음 여는 데 걸리는 시간은 재지 않는다
    await page.goto('/')
    await expect(page.getByRole('main')).toBeVisible()

    walk.begin('01-도면')
    const menu = page.getByRole('menuitem', { name: '현장 · 현장 도면' })
    if (!(await menu.isVisible())) await walk.tap(page.getByRole('menuitem', { name: /수주견적AI관리/ }))
    await walk.tap(menu)
    await walk.type(page.getByLabel('거래처 코드'), CUSTOMER_CODE)
    await walk.type(page.getByLabel('현장 이름'), set.site)
    await walk.tap(page.getByRole('button', { name: /등\s?록$/ }).last())
    await expect(page.getByText('올린 도면이 없습니다.')).toBeVisible()
    await walk.shot(page.getByRole('button', { name: /파일 선택/ }).first())
    await walk.pick(page.locator('input[type=file]').first(), join(FILES, set.name, `01_거래처도면_${set.name}.dxf`))
    await walk.tap(page.getByRole('button', { name: '올리기' }))
    const list = next(page, /^다음: 부재 목록 확인·확정/)
    await expect(list).toBeVisible({ timeout: 60_000 })

    walk.begin('02-부재목록')
    await walk.tap(list)
    await expect(page.locator('tr.ant-table-row')).toHaveCount(6)
    await walk.tap(page.getByRole('main').getByRole('button', { name: /확정$/ }).last())
    await walk.tap(page.locator('.ant-modal:visible, .ant-popover:visible').last().getByRole('button', { name: /확정$/ }))
    const quote = next(page, /^다음: 견적 만들기/)
    await expect(quote).toBeVisible()

    walk.begin('03-견적')
    await walk.tap(quote)
    await walk.tap(page.getByRole('button', { name: '견적 작성 시작' }))
    await expect(page).toHaveURL(/estimate=\d+/)
    const validity = page.getByLabel('유효기간', { exact: true })
    await walk.type(validity, VALIDITY)
    await validity.blur()
    await walk.tap(page.getByRole('button', { name: '추천값 모두 그대로 씀' }))
    if (set.total) await expect(page.getByLabel('합계 요약')).toContainText(set.total)
    const confirm = page.getByRole('main').getByRole('button', { name: /확정$/ }).last()
    await expect(confirm).toBeEnabled()
    await walk.tap(confirm)
    await walk.tap(modal(page).getByRole('button', { name: /확정$/ }))
    const upload = next(page, /^다음: 수주 엑셀 올리기/)
    await expect(upload).toBeVisible()

    walk.begin('04-수주')
    await walk.tap(upload)
    await walk.shot(page.getByRole('button', { name: /파일 선택/ }).first())
    await walk.pick(page.locator('input[type=file]').first(), join(FILES, set.name, `02_수주_${set.name}.xlsx`))
    await walk.tap(page.getByRole('button', { name: /업로드·검증$/ }))
    const accept = page.getByRole('main').getByRole('button', { name: /확정$/ }).last()
    await expect(accept).toBeEnabled()
    await walk.tap(accept)
    await walk.tap(page.locator('.ant-modal:visible, .ant-popover:visible').last().getByRole('button', { name: /확정$/ }))
    const work = next(page, /^다음: 작업지시 만들기/)
    await expect(work).toBeVisible()

    walk.begin('05-작업지시')
    await walk.tap(work)
    const drawer = page.locator('.ant-drawer:visible')
    await walk.tap(drawer.getByRole('button', { name: '작업지시 만들기', exact: true }))
    // 방금 올린 수주가 저절로 골라져 있다
    await expect(modal(page)).toContainText(set.order)
    await walk.tap(modal(page).getByRole('button', { name: /작업지시 만들기$/ }))
    const inbound = drawer.getByRole('button', { name: /^다음: 원자재/ })
    await expect(inbound).toBeVisible()
    await expect(drawer).toContainText(String(CHANNEL_QTY))
    await expect(drawer).toContainText(String(TUBE_QTY))

    walk.begin('06-입고검사')
    await walk.tap(inbound)
    await walk.tap(page.getByRole('row', { name: new RegExp(set.coil) }).getByRole('button', { name: '입고 등록' }))
    await walk.tap(modal(page).getByRole('button', { name: /저\s?장$/ }))
    await walk.tap(next(page, /^다음: 입고검사/))
    await walk.tap(page.getByRole('button', { name: '합격으로 고르기' }).first())
    await walk.tap(page.getByRole('button', { name: /검사 결과 저장$/ }).first())
    const field = next(page, /^다음: 현장 화면 · 절단/)
    await expect(field).toBeVisible()

    walk.begin('07-현장')
    await walk.tap(field)
    await fieldJob(page, walk, CHANNEL_QTY, { order: set.order, drawing: set.drawing, coil: set.coil, first: set.first, marking: true })
    await walk.tap(button(page, /^다음: 현장 화면 · 묶음/))
    await fieldJob(page, walk, CHANNEL_QTY, { order: set.order, coil: set.coil, marking: false })
    // 각관은 절단을 따로 적지 않고 묶음·포장만 한다
    await walk.tap(page.getByRole('button', { name: /^현장 화면 · 묶음/ }))
    await fieldJob(page, walk, TUBE_QTY, { order: set.order, drawing: set.drawing, coil: set.coil, marking: false })

    walk.begin('08-출하전검사')
    await walk.tap(button(page, /^다음: 출하 전 검사/))
    await walk.tap(page.getByRole('button', { name: '모두 합격으로 고르기' }))
    await walk.tap(page.getByRole('button', { name: /검사 결과 저장$/ }).first())
    const ship = next(page, /^다음: 출하 완료/)
    await expect(ship).toBeVisible()

    walk.begin('09-출하')
    await walk.tap(ship)
    // 이 주문의 두 줄만 나온다(다른 주문의 단추는 없다)
    const today = page.getByLabel('오늘 나갈 것', { exact: true })
    for (let left = 2; left > 0; left -= 1) {
      await expect(today).toContainText(`이 주문에서 나갈 것 ${left}건`)
      await expect(today.getByRole('button', { name: '출하 완료' })).toHaveCount(left)
      await walk.tap(today.getByRole('button', { name: '출하 완료' }).first())
      // 다발번호를 찍지 않았으면 한 번 더 묻는다(막지는 않는다)
      await expect(modal(page)).toContainText('확인하지 않은 다발이')
      await walk.tap(modal(page).getByRole('button', { name: '출하 완료' }))
    }
    await expect(bar(page)).toContainText('출하까지 끝난 주문입니다.')
    await expect(bar(page).getByRole('button', { name: /✓/ })).toHaveCount(8)

    walk.begin('10-LOT추적')
    await walk.tap(bar(page).getByRole('button', { name: 'LOT 추적 보기' }))
    const main = page.getByRole('main')
    await expect(main).toContainText(set.order)
    await expect(main).toContainText(set.drawing)
    await expect(main.getByRole('link', { name: '견적서 보기' })).toBeVisible()
    await expect(main).toContainText(/RM-\d{6}-\d{3}/)
    await expect(main).not.toContainText('시스템에 없음')
    await walk.shot()

    walk.begin('11-출하현황')
    await walk.tap(bar(page).getByRole('button', { name: '출하현황 그래프' }))
    const lines = page.getByRole('row', { name: new RegExp(set.order) })
    await expect(lines).toHaveCount(2)
    const shown = (await lines.allInnerTexts()).join(' ')
    expect(shown).toContain(set.c)
    expect(shown).toContain(set.sq)
    await walk.shot(lines.first())

    walk.begin('12-AI')
    await walk.tap(bar(page).getByRole('button', { name: 'AI에게 이 현장 출하 묻기' }))
    const ask = page.getByRole('button', { name: '질문하기' })
    await expect(ask).toBeEnabled()
    if (process.env.WALK_ASK === '1') {
      await walk.tap(ask)
      const answer = page.getByRole('main')
      await expect(answer).toContainText('답변 완료', { timeout: 60_000 })
      await expect(answer).toContainText(/2건/)
      await expect(answer).toContainText('근거 (도구 호출')
      await expect(answer).not.toContainText('근거 확인 필요')
      await walk.shot()
    }
    walk.end()
    writeFileSync(join(OUT, set.name, 'times.json'), JSON.stringify(walk.times, null, 1))
    expect(failed).toEqual([])
  })
}
