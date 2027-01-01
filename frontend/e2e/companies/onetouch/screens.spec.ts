// 이 회사(양산형: 수주 1건 → 작업지시 여러 건 → 제품 LOT 여러 개)의 가상 시나리오로 등록·수정까지 하는
// 화면 테스트. 테스트 전용 스택(DB는 실행할 때마다 새로 만든다)에서만 돈다: scripts/dev.sh e2e
// 테스트 이름 맨 앞의 번호가 캡처 파일 이름이고 결과표의 번호다. 값은 모두 가상 데이터다.
// 2026-12-23 PM 결정: 화면에는 "가상"·"synthetic" 글자가 없어야 한다(화면에 넣는 값에도 쓰지 않는다).
import { join } from 'node:path'
import type { Page } from '@playwright/test'
import {
  FIXTURES,
  OUT,
  auditShots,
  choose,
  confirmEstimate,
  dialog,
  estimateFlow,
  expect,
  expectNoSyntheticWords,
  field,
  fill,
  homeScreen,
  kst,
  makeWorkOrdersFromTodo,
  open,
  receiveFromPlan,
  row,
  runContext,
  save,
  setDate,
  stateOf,
  test,
  toast,
} from '../../helpers.ts'

const ctx = runContext()
// 이 회사가 "만드는 일의 단위"를 부르는 말(회사 프로필)
const UNIT = '작업지시 건'

// scripts/dev.sh e2e가 먼저 돌리는 가상 현장 흐름(simulator.site_flow)의 현장 이름
const SEED_SITE = '해담 물류센터 A동'
// 같은 흐름이 만드는 부재 100줄짜리 현장(긴 견적 화면 확인용)
const LARGE_SITE = '다솜 물류창고 신축 현장'
// 같은 생성기(simulator.site_cad write)가 만드는 도면 2장과 kg 단가표의 파일 이름
const TABLE_FILE = 'A동_부재표.dxf'
const PIECE_FILE = 'A동_단품도.dxf'
const RATE_FILE = 'kg단가표_2026-07.xlsx'
// 회사 프로필의 펀칭 라인(라인코드). 설비 상태 화면의 "라인 상태" 묶음에 카드가 하나씩 있다(REQ-IOT)
const PUNCH_LINES = ['조관1호', 'C형강1호', 'C형강2호', 'C형강3호']
// 부재 목록 → 견적 확정 → 작업지시까지 끝까지 가는 한 건의 건명(11d에서 적고 11e에서 찾는다)
const CASE_TITLE = 'e2e 끝까지 가는 건'

async function pickSite(page: Page, name: string): Promise<void> {
  await page.getByLabel('현장', { exact: true }).click()
  await page.locator('.ant-select-dropdown:visible .ant-select-item-option', { hasText: name }).click()
}

async function search(page: Page, text: string): Promise<void> {
  const input = page.locator('.ant-input-search input').first()
  await input.fill(text)
  await input.press('Enter')
}

test.describe('로그인 전', () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  test('00 로그인 화면 — 데이터 종류 표시가 없다 (ADM-04, 2026-12-23 PM 결정)', async ({ page, watch }) => {
    watch.allow(401) // 로그인 전의 내 정보 조회
    await page.goto('/login')
    await expect(page.getByRole('button', { name: '로그인' })).toBeVisible()
    await expectNoSyntheticWords(page)
  })

  test('00b 로그인 화면 — 회사 로고만 있고 이름·시스템 이름 글자가 없다, 탭 제목은 회사 이름 (ADM-01)', async ({ page, watch }) => {
    watch.allow(401)
    await page.goto('/login')
    await expect(page).toHaveTitle('원터치')
    const brand = page.getByTestId('company-brand')
    const logo = brand.getByRole('img', { name: '원터치', exact: true })
    await expect(logo).toBeVisible()
    // 로고 안에 회사 이름이 있으므로 글자를 따로 적지 않는다
    await expect(brand).toHaveText('')
    await expect(page.getByText('제조 업무 시스템')).toHaveCount(0)
    // 원래 비율(850:200)대로 크게 보인다: 깨지지도, 늘어나지도 않았다. 좁은 화면에서도 넘치지 않는다
    expect(await logo.boundingBox()).toMatchObject({ width: 272, height: 64 })
    expect(await logo.evaluate((img) => (img as unknown as { naturalWidth: number }).naturalWidth)).toBe(850)
    for (const [width, shown] of [[390, 272], [320, 238]]) {
      await page.setViewportSize({ width, height: 844 })
      const box = await logo.boundingBox()
      expect(box?.width).toBeCloseTo(shown, 0)
      expect(box!.width / box!.height).toBeCloseTo(4.25, 1)
      expect(await page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')).toBe(0)
    }
    await page.setViewportSize({ width: 1440, height: 900 })
    // 계정·비밀번호를 보여 주는 빠른 로그인은 없다: 입력 칸은 비어 있고 단추는 로그인 하나뿐이다
    await expect(page.getByLabel('아이디')).toHaveValue('')
    await expect(page.getByLabel('비밀번호')).toHaveValue('')
    await expect(page.getByRole('button', { name: /로그인/ })).toHaveCount(1)
    await page.screenshot({ path: join(OUT, 'brand-login.png'), fullPage: true })
  })
})

test.describe('관리자', () => {
  test.use({ storageState: stateOf('admin') })

  test('01 입고관리 — 코일 입고 등록·수정·입력 거부', async ({ page, watch }) => {
    watch.allow(422)
    await open(page, '/inb-01', '입고관리')
    await page.getByLabel('오늘 입고', { exact: true }).getByRole('button', { name: '입고 등록' }).click()
    const form = dialog(page)
    await choose(page, form, '공급처', ctx.supplierName)
    await fill(form, '재질', 'SS400')
    const spec = `E2E ${ctx.runId} COIL 1.6T x 150W`
    await fill(form, '규격', spec)
    await fill(form, '중량(kg)', '0')
    await save(page)
    await expect(
      form.getByText('0보다 큰 숫자를 입력하세요.').or(page.getByText('입력값을 확인해 주세요.')).first(),
    ).toBeVisible()
    await fill(form, '중량(kg)', '1250.5')
    await save(page)
    await expect(toast(page, /저장했습니다\. 원자재 LOT RM-\d{6}-\d{3}/)).toBeVisible()
    const created = row(page, spec)
    await expect(created).toContainText('검사 전')
    await created.getByRole('button', { name: '수정' }).click()
    await expect(field(dialog(page), '원자재 LOT 번호').locator('input')).toBeDisabled()
    await fill(dialog(page), '중량(kg)', '1300')
    await save(page)
    await expect(row(page, spec)).toContainText('1300')
  })

  test('02 공정실적관리 — 수주 1건에 작업지시를 한 건 더 등록(계획 수량)', async ({ page, watch }) => {
    watch.allow(409) // 이미 작업지시가 있는 수주라 먼저 묻는다
    await open(page, '/prc-01', '공정실적관리')
    await page.getByRole('button', { name: `${UNIT} 등록` }).click()
    // 이미 작업지시가 있는 수주도 후보에 나온다(양산형)
    await choose(page, dialog(page), '수주번호', ctx.shipped.orderNo)
    await setDate(dialog(page), '수주 확정 시각', kst(5))
    await fill(dialog(page), '계획 수량', '-1')
    await save(page, '등록')
    await expect(dialog(page).getByText('0보다 큰 수를 넣으세요.')).toBeVisible()
    await fill(dialog(page), '계획 수량', '1200')
    await save(page, '등록')
    // 실수로 두 번 만들지 않게 묻는다. "하나 더 만들기"를 골라야 만든다
    const asked = page.locator('.ant-modal').filter({ hasText: '이미 있습니다' })
    await expect(asked).toBeVisible()
    await asked.getByRole('button', { name: '하나 더 만들기' }).click()
    await expect(toast(page, `${UNIT}을 등록했습니다. 수주번호 ${ctx.shipped.orderNo}`)).toBeVisible()
    await search(page, ctx.shipped.orderNo)
    // 같은 수주번호의 줄이 두 개다(작업지시 두 건). 새 줄에 계획 수량이 보인다
    const rows = page.locator('tr.ant-table-row').filter({ hasText: ctx.shipped.orderNo })
    await expect(rows).toHaveCount(2)
    await expect(rows.filter({ hasText: '1200' })).toHaveCount(1)
    await expect(page.getByRole('columnheader', { name: '계획 수량' })).toBeVisible()
  })

  test('03 출하관리 — 작업지시 1건에 제품 LOT 두 개(수량)', async ({ page, watch }) => {
    await open(page, '/shp-01', '출하관리')
    for (const quantity of ['600', '400']) {
      await page.getByRole('button', { name: '출하 등록' }).click()
      // 출하가 이미 있는 건도 후보에 나온다(제품 LOT을 여러 개 낸다)
      await choose(page, dialog(page), `${UNIT}(수주번호)`, ctx.open.orderNo)
      await fill(dialog(page), '수량', quantity)
      // 400은 오늘 예정(오늘 나갈 것에 뜬다), 600은 며칠 뒤
      await setDate(dialog(page), '출하 예정일', kst(quantity === '400' ? 0 : -3, false))
      await save(page)
      await expect(toast(page, /저장했습니다\. 출하 SH-\d{6}-\d{3}, 제품 LOT FG-\d{6}-\d{3}/)).toBeVisible()
      await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
    }
    await search(page, ctx.open.orderNo)
    const rows = page.locator('tr.ant-table-row').filter({ hasText: ctx.open.orderNo })
    await expect(rows).toHaveCount(2)
    await expect(rows.filter({ hasText: '600' })).toHaveCount(1)
    await expect(rows.filter({ hasText: '400' })).toHaveCount(1)
    // 수량 칸은 "오늘 나갈 것"과 전체 목록 두 곳에 있다
    // 지난 줄이 있으면 "지난 예정"과 "오늘" 두 표로 갈라져 나온다(머리글이 둘일 수 있다)
    await expect(page.getByLabel('오늘 나갈 것', { exact: true }).getByRole('columnheader', { name: '수량' }).first()).toBeVisible()
    await expect(page.getByRole('columnheader', { name: '수량' }).last()).toBeVisible()
    // 오늘 나갈 것의 한 줄에서 바로 "출하 완료"를 누른다. 검사가 끝나지 않은 건은 그 줄에 이유가 뜬다
    watch.allow(409)
    const today = page.getByLabel('오늘 나갈 것', { exact: true })
    // 지난 예정이 맨 위에 따로 묶여 있다(빨강). 방금 등록한 오늘 예정은 그 아래 "오늘" 묶음에 있다
    await expect(today.getByText(/지난 예정 \d+건/)).toBeVisible()
    const line = page.getByLabel('오늘 나갈 것 오늘').locator('tr.ant-table-row').filter({ hasText: 'FG-' }).filter({ hasText: '400' }).first()
    await line.getByRole('button', { name: '출하 완료' }).click()
    await expect(today.getByText(/출하에 필요한 검사에 합격하지 않았습니다/).first()).toBeVisible()
    await page.screenshot({ path: join(OUT, '03-today.png'), fullPage: true })
  })

  test('04 생산현황 분석 — 이 회사의 말과 공정', async ({ page }) => {
    await open(page, '/dsh-01', '생산현황 분석')
    await expect(page.getByText(`진행 중인 ${UNIT}`).first()).toBeVisible()
    // 수주번호만으로는 구분되지 않아 작업지시 열이 있다
    await expect(page.getByRole('columnheader', { name: '작업지시' }).first()).toBeVisible()
    // 공정별 재공 표에 이 회사의 공정이 모두 나온다(칸에는 공정 코드와 이름이 함께 적힌다)
    for (const name of Object.values(ctx.processNames)) {
      await expect(page.locator('tr.ant-table-row').filter({ hasText: name }).first()).toBeVisible()
    }
    // 위쪽: 핵심 숫자 4개, 계산한 한 줄 요약, 그래프 3개. 상태를 누르면 목록이 걸러지고 다시 풀 수 있다
    await expect(page.getByTestId('kpi-tiles').locator('.ant-card')).toHaveCount(4)
    await expect(page.getByTestId('chart-summary')).toContainText(/만들고 있습니다/)
    for (const title of ['공정별 진행량', '날짜별 생산량', '상태별 비율']) {
      await expect(page.locator('.ant-card').filter({ hasText: title }).first()).toBeVisible()
    }
    const list = page.getByTestId('picked-list')
    await page.getByRole('button', { name: /^진행 중 \d/ }).first().click()
    await expect(list.getByTestId('picked')).toContainText('진행 중')
    await expect(list.locator('tr.ant-table-row').first()).toContainText('진행 중')
    await expect(list.locator('tr.ant-table-row').filter({ hasText: '시작 전' })).toHaveCount(0)
    await list.getByRole('button', { name: '전체 보기' }).click()
    await expect(list.getByTestId('picked')).toHaveCount(0)
    // 화면에 맞는 질문이 Agent 입력 칸으로 넘어간다(자동으로 보내지 않는다)
    await page.getByRole('button', { name: 'AI에게 물어보기' }).click()
    await expect(page.getByRole('heading', { name: '통합 AI질의' })).toBeVisible()
    await expect(page.locator('textarea').first()).toHaveValue(/생산 현황을 알려 줘/)
  })

  test('04a 품질·출하현황과 KPI 그래프 — 그래프를 누르면 목록이 걸러진다 (DSH-02, DSH-04, KPI-01, KPI-02)', async ({ page }) => {
    await open(page, '/dsh-02', '품질현황 분석')
    const list = page.getByTestId('picked-list')
    await expect(page.getByTestId('chart-summary')).toContainText(/불량률 \d/)
    await expect(page.locator('.ant-card').filter({ hasText: '주별 불량률 추이' }).first().locator('svg.recharts-surface').first()).toBeVisible()
    await page.locator('.ant-card').filter({ hasText: '불량 유형(많은 순서와 누적 비율)' }).locator('.recharts-bar-rectangle').first().click()
    await expect(list.getByTestId('picked')).toBeVisible()
    await expect(list.locator('tr.ant-table-row').first()).toBeVisible()

    await open(page, '/dsh-04', '출하현황 분석')
    await expect(page.getByTestId('chart-summary')).toContainText(/출하했습니다/)
    await expect(page.getByText('납기보다 며칠 빠르거나 늦었나')).toBeVisible()
    await page.locator('.ant-card').filter({ hasText: /거래처별 출하/ }).locator('.recharts-bar-rectangle').first().click()
    await expect(list.getByTestId('picked')).toBeVisible()
    await expect(list.locator('tr.ant-table-row').first()).toBeVisible()
    await expectNoSyntheticWords(page)

    await open(page, '/kpi-01', '생산성 KPI 조회')
    const kpi = page.getByTestId('kpi-compare').filter({ hasText: '수주출하 리드타임' })
    for (const word of ['기준값', '현재값(평균)', '목표값']) await expect(kpi).toContainText(word)
    await expect(kpi.getByTestId('kpi-gap')).toBeVisible()
    await open(page, '/kpi-02', '품질 KPI 조회')
    await expect(page.getByTestId('kpi-compare').first()).toBeVisible()
  })

  test('04c Agent가 늦거나 끊겨도 화면이 멈추지 않는다 (AGT-01)', async ({ page, watch }) => {
    // 실제 AI는 부르지 않는다. 켜진 상태, 답이 오지 않는 질문, 서버가 답하지 못하는 질문을 흉내 낸다
    watch.allow(504)
    await page.route('**/api/agt/status', (route) =>
      route.fulfill({ json: { enabled: true, reason: null, model: 'test', data_kind: 'synthetic', timeout_seconds: 60, examples: ['추천 질문입니다'] } }),
    )
    let mode: 'hang' | 'gateway' = 'hang'
    await page.route('**/api/agt/questions', async (route) => {
      if (route.request().method() !== 'POST') return route.fallback()
      if (mode === 'gateway') return route.fulfill({ status: 504, contentType: 'text/html', body: '<html></html>' })
    })
    await open(page, '/agt-01', '통합 AI질의')
    await page.getByRole('button', { name: '추천 질문입니다' }).click()
    await page.getByRole('button', { name: '질문하기' }).click()
    await expect(page.getByTestId('agent-waiting')).toBeVisible()
    await page.getByRole('button', { name: '그만 기다리기' }).click()
    await expect(page.getByText('기다리기를 멈췄습니다')).toBeVisible()
    await expect(page.locator('textarea').first()).toHaveValue('추천 질문입니다')
    mode = 'gateway'
    await page.getByRole('button', { name: '질문하기' }).click()
    await expect(page.getByTestId('agent-error')).toContainText('다시 물어 주세요')
    await expect(page.getByRole('button', { name: '질문하기' })).toBeEnabled()
  })

  test('04b설비상태 모니터링 — 라인 상태 묶음: 상태 꼬리표, 가공 중인 값, 알람 이력 (DSH-03, REQ-IOT)', async ({ page }) => {
    // 자료: scripts/dev.sh e2e가 먼저 돌리는 현장 흐름(simulator.site_flow)이 라인 상태 흉내 자료도 넣는다
    // (지어낸 비트표 + 최근 60분의 스냅샷). 수집기는 돌지 않으므로 넣은 뒤 30초가 지나면 "통신 끊김"이 된다.
    await open(page, '/dsh-03', '설비상태 모니터링')
    const panel = page.getByTestId('ext-status-panel')
    await expect(panel).toBeVisible()
    await expect(panel.getByRole('heading', { name: '라인 상태' })).toBeVisible()
    for (const line of PUNCH_LINES) {
      const card = page.getByTestId(`ext-line-${line}`)
      await expect(card).toBeVisible()
      // 상태 꼬리표는 색만이 아니라 글자로 보인다: 가동·대기·알람·통신 끊김 가운데 하나
      await expect(card.locator('.ant-tag').first()).toHaveText(/^(가동|대기|알람|통신 끊김)$/)
      // 제품 길이·제품 수량·생산 속도·작업지시서 번호·코일 코드가 채워져 있다. 파일 이름은 나오지 않는다
      await expect(card).toContainText(/작업\s*(가공 중|-)\s*제품 길이/)
      await expect(card).not.toContainText('.csv')
      await expect(card).toContainText(/제품 길이\s*\d+(\.\d+)?/)
      await expect(card).toContainText(/제품 수량\s*\d+/)
      await expect(card).toContainText(/생산 속도\s*\d+(\.\d+)?/)
      await expect(card).toContainText(/작업지시서 번호\s*VWO-\d+/)
      await expect(card).toContainText(/코일 코드\s*VCOIL-\d+/)
    }
    // 위쪽 그래프: 신호가 온 라인마다 띠가 하나, 띠를 누르면 그 라인의 기록만 남는다
    const strips = page.getByTestId('state-strips')
    await expect(strips).toBeVisible()
    // 라인 카드가 맨 위다. 기록이 없는 시간은 띠와 범례에 "기록 없음"으로 나온다(자료는 최근 60분뿐이다)
    const top = async (target: typeof strips) => (await target.boundingBox())?.y ?? Number.NaN
    expect(await top(panel)).toBeLessThan(await top(strips))
    await expect(strips.getByText('기록 없음', { exact: true })).toBeVisible()
    await expect(strips.getByRole('button', { name: / 기록 없음 / }).first()).toBeVisible()
    await strips.getByRole('button').first().click()
    await expect(page.getByTestId('picked-list').getByTestId('picked')).toBeVisible()
    // 값을 받은 적이 없는 라인(수집 시각이 비어 있고 비트표에도 없다)은 접혀 있다. 펼치면 상태만 보이고 값은 "-"다
    await expect(page.getByTestId('ext-line-조관2호')).toHaveCount(0)
    await page.getByTestId('ext-lines-never').getByText(/아직 신호가 없는 라인 1대/).click()
    const empty = page.getByTestId('ext-line-조관2호')
    await expect(empty.locator('.ant-tag').first()).toHaveText('통신 끊김')
    await expect(empty).toContainText(/작업\s*-\s*제품 길이/)
    await expect(empty).toContainText(/수집 시각\s*-/)
    // 알람 이력 표: 비트의 이름(라인별 비트표)과 시작·끝·길이
    const alarms = page.locator('.ant-card').filter({ hasText: '알람 이력' })
    for (const column of ['라인', '알람', '설명', '시작', '끝', '길이']) {
      await expect(alarms.getByRole('columnheader', { name: column, exact: true })).toBeVisible()
    }
    await expect(alarms.locator('tr.ant-table-row').first()).toBeVisible()
    await expect(alarms.locator('tr.ant-table-row').first()).toContainText(/윤활유압력낮음|안전커버열림|소재걸림/)
    await expect(alarms.getByText('기록된 알람이 없습니다.')).toHaveCount(0)
    await expectNoSyntheticWords(page)
    await page.screenshot({ path: join(OUT, '04b-line-status.png'), fullPage: true })
  })

  test('04c설비상태 모니터링 — 상태가 2,000번 바뀌어도 띠는 가볍고, 알람과 기록 수는 그대로다 (DSH-03)', async ({ page }) => {
    // 서버 응답의 첫 라인만 짧은 구간 2,000개로 바꾼다. 알람은 그 가운데 하나뿐이다
    await page.route('**/api/dsh/equipment-charts*', async (route) => {
      const response = await route.fetch()
      const data = await response.json()
      const from = Date.parse(data.started_at)
      const step = (Date.parse(data.ended_at) - from) / 2000
      const names = ['가동', '대기']
      data.lines = data.lines.slice(0, 1)
      data.lines[0].segments = Array.from({ length: 2000 }, (_, i) => ({
        state: i === 1000 ? 'ALARM' : ['RUN', 'IDLE'][i % 2],
        state_name: i === 1000 ? '알람' : names[i % 2],
        started_at: new Date(from + i * step).toISOString(),
        ended_at: new Date(from + (i + 1) * step).toISOString(),
      }))
      await route.fulfill({ response, json: data })
    })
    await open(page, '/dsh-03', '설비상태 모니터링')
    const pieces = page.getByTestId('state-strips').getByRole('button')
    await expect(pieces.first()).toBeVisible()
    expect(await pieces.count()).toBeLessThanOrEqual(302)
    const alarm = page.getByTestId('state-strips').getByRole('button', { name: / 알람 / })
    await expect(alarm).toHaveCount(1)
    // 알람은 제 길이의 가는 선이다. 묶인 칸 전체를 알람 색으로 칠하면 알람이 부풀려 보인다
    expect((await alarm.boundingBox())?.width ?? 99).toBeLessThanOrEqual(2.5)
    await expect(page.getByTestId('picked-list')).toContainText('상태가 바뀐 기록 2,000건')
    await alarm.click()
    await expect(page.getByTestId('picked-list')).toContainText('상태가 바뀐 기록 1건')
  })

  test('05 데이터시각화 — 데이터 유효성 5종과 목표', async ({ page }) => {
    await page.goto('/hub-03')
    const section = page.getByTestId('data-quality')
    await expect(section).toBeVisible()
    for (const name of ['데이터 정확성', '데이터 정합성', '데이터 연계성', 'AI 학습 적합성']) {
      await expect(section.getByText(name).first()).toBeVisible()
    }
    await expect(section.getByText('95% 이상').first()).toBeVisible()
    // 데이터 종류 표시는 없다(2026-12-23 PM 결정)
    await expectNoSyntheticWords(page)
  })

  test('06 데이터통합관리 — 다른 회사의 양식 탭이 없다', async ({ page }) => {
    await page.goto('/hub-01')
    await expect(page.getByRole('heading', { name: '수주·자료 올리기' }).first()).toBeVisible()
    await expect(page.getByRole('tab', { name: '기초데이터 양식 업로드' })).toHaveCount(0)
    await expect(page.getByRole('tab', { name: '자료 요청 표 가져오기' })).toHaveCount(0)
  })

  test('07 AI학습 데이터관리 — 이 회사가 받는 종류만', async ({ page }) => {
    await open(page, '/hub-05', 'AI학습 데이터관리')
    await expect(page.getByText('사람이 확정한 도면 값').first()).toBeVisible()
    await expect(page.getByText('도면 확인표 정답')).toHaveCount(0)
  })

  test('08 ML분석·영향요인분석 — 이 회사에서는 닫혀 있다(메뉴에 없고, 직접 열면 안내)', async ({ page }) => {
    for (const path of ['/qte-05', '/qte-06']) {
      await page.goto(path)
      await expect(page.getByText('이 회사에서는 쓰지 않는 화면입니다.')).toBeVisible()
      await expect(page.getByText('견적이 식으로 계산되어 금액 예측을 쓰지 않습니다.')).toBeVisible()
    }
    await page.getByRole('menuitem', { name: '수주견적AI관리' }).click()
    // 메뉴 이름은 이 회사의 말(화면 제목과 같다). 기능 목록의 이름은 마우스를 올리면 보인다
    await expect(page.getByRole('menuitem', { name: '견적', exact: true })).toBeVisible()
    await expect(page.getByRole('menuitem', { name: '현장 · 현장 도면' })).toBeVisible()
    // 부재 목록은 메뉴에 한 줄이다(자재 목록 기능과 같은 화면). 그 기능의 주소는 부재 목록 화면으로 간다
    await expect(page.getByRole('menuitem', { name: /부재 목록/ })).toHaveCount(1)
    await expect(page.getByRole('menuitem', { name: '부재 목록', exact: true })).toBeVisible()
    await page.goto('/qte-04?site=1')
    await expect(page).toHaveURL(/\/qte-02\?site=1$/)
    await expect(page.getByRole('heading', { name: '부재 목록', exact: true })).toBeVisible()
    await expect(page.getByRole('menuitem', { name: '견적자동산출' })).toHaveCount(0)
    await expect(page.getByRole('menuitem', { name: 'ML분석' })).toHaveCount(0)
    await expect(page.getByRole('menuitem', { name: '영향요인분석' })).toHaveCount(0)
    await expect(page.getByRole('menuitem', { name: '견적 금액 예측' })).toHaveCount(0)
  })

  // 09~11은 이어진 흐름이다(scripts/dev.sh e2e가 먼저 돌리는 가상 현장 흐름의 현장: 도면 2장, 초안 6줄).
  test('09 현장 · 현장 도면 — 처리된 도면의 부재 줄, 현장 등록, 도면 올리기', async ({ page }) => {
    await open(page, '/qte-01', '현장 · 현장 도면', false)
    await pickSite(page, SEED_SITE)
    const table = row(page, TABLE_FILE)
    await expect(table).toContainText('고객 원본')
    await expect(table).toContainText('완료')
    await expect(table).toContainText('4줄 (규칙 r6)')
    await expect(row(page, PIECE_FILE)).toContainText('2줄 (규칙 r6)')
    // 현장을 고른 뒤(현장 이름·도면 파일 이름이 보이는 상태)에도 데이터 종류 표시가 없다
    await expectNoSyntheticWords(page)
    // 새 현장을 등록하면 번호가 만들어지고 그 현장이 골라진다
    await fill(page, '거래처 코드', 'C-0002')
    await fill(page, '현장 이름', `E2E ${ctx.runId} 현장`)
    await page.getByRole('button', { name: /등\s?록/ }).click()
    await expect(toast(page, /현장을 등록했습니다\(C-0002-\d{4}-\d{3}\)/)).toBeVisible()
    await expect(page.getByText('올린 도면이 없습니다.')).toBeVisible()
    // 도면을 올리면 처리 대기로 들어간다(테스트 스택에는 도면 처리기가 떠 있지 않다)
    await page.locator('input[type="file"]').setInputFiles(join(FIXTURES, 'site', TABLE_FILE))
    await page.getByRole('button', { name: '올리기' }).click()
    await expect(toast(page, '도면을 올렸습니다')).toBeVisible()
    await expect(row(page, TABLE_FILE)).toContainText('대기')
  })

  test('09b 견적 작성 — 부재 목록이 확정되지 않은 현장을 고르면 먼저 할 일과 그 화면으로 가는 단추가 보인다 (QTE-03)', async ({ page }) => {
    await page.goto('/qte-03')
    await page.getByLabel('견적을 시작할 자료').click()
    await page.keyboard.type(SEED_SITE)
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: SEED_SITE }).first().click()
    const step = page.getByTestId('first-step')
    await expect(step).toContainText('부재 목록을 먼저 확정해 주세요')
    await page.screenshot({ path: join(OUT, '09b-first-step.png'), fullPage: true })
    await step.getByRole('button').click()
    await expect(page.getByRole('heading', { name: '부재 목록', exact: true })).toBeVisible()
    await expect(page.getByTestId('member-confirm-first')).toBeVisible()
  })

  test('10 부재 목록 검토 — 초안의 출처·대응표, 고친 줄·넣은 줄 표시, 확정', async ({ page }) => {
    await open(page, '/qte-02', '부재 목록', false)
    await pickSite(page, SEED_SITE)
    await expect(page.getByText('고객 원본 도면 2개로 만들었습니다.')).toBeVisible()
    const lines = page.locator('tr.ant-table-row')
    await expect(lines).toHaveCount(6)
    // 확정 전에는 먼저 할 일을 알려 준다. 출처·근거 칸은 읽을 수 있는 폭이다
    await expect(page.getByTestId('member-confirm-first')).toContainText('부재 목록을 먼저 확정해 주세요')
    expect((await page.getByTestId('member-basis').first().boundingBox())?.width ?? 0).toBeGreaterThan(200)
    await expect(lines.filter({ hasText: '초안' })).toHaveCount(6)
    await expect(lines.filter({ hasText: `자동(표) · ${TABLE_FILE}` })).toHaveCount(4)
    await expect(lines.filter({ hasText: `자동(치수) · ${PIECE_FILE}` })).toHaveCount(2)
    // 대응표: 도면 규격 3.0t 세 줄은 견적 규격 2.8t로 보인다(지은 값)
    await expect(lines.filter({ hasText: 'C-120x60x2.8' })).toHaveCount(3)
    await expectNoSyntheticWords(page)
    // 수량을 고치면 "고침", 줄을 넣으면 "넣은 줄"
    const g1 = lines.filter({ has: page.locator('input[value="G1"]') })
    const quantity = g1.locator('.ant-input-number input').nth(1)
    await quantity.fill('30')
    await quantity.press('Tab')
    await expect(g1).toContainText('고침(저장 전)')
    await page.getByRole('button', { name: '줄 더하기' }).click()
    const added = lines.last()
    await added.locator('td').nth(3).locator('input').fill('E2E 추가')
    await added.locator('.ant-select').first().click()
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option', { hasText: 'SQ-80x80x3.0' }).click()
    await added.locator('.ant-input-number input').nth(0).fill('1000')
    await added.locator('.ant-input-number input').nth(1).fill('2')
    await added.locator('.ant-input-number input').nth(1).press('Tab')
    // 표에서 복사해 붙여넣기: 머리글 줄은 건너뛰고, 규격 글자가 규격 코드와 같으면 자동으로 골라진다
    await page.getByRole('button', { name: '표에서 붙여넣기' }).click()
    await page
      .getByLabel('붙여 넣을 내용')
      .fill('이름\t규격\t길이\t수량\nE2E 붙임\tc-120X60X2.6\t1,500\t3EA\n')
    await page.getByRole('button', { name: '1줄 넣기' }).click()
    const pasted = lines.filter({ has: page.locator('input[value="E2E 붙임"]') })
    await expect(pasted).toContainText('붙여넣기')
    await expect(pasted).toContainText('C-120x60x2.6')
    // 고른 줄의 수량을 한 번에 바꾸고, 한 줄을 복제한다
    await pasted.locator('input[type="checkbox"]').check()
    await page.getByLabel('일괄 변경할 수량').fill('9')
    await page.getByRole('button', { name: '고른 줄 수량 바꾸기' }).click()
    await expect(pasted.locator('.ant-input-number input').nth(1)).toHaveValue('9')
    await pasted.getByRole('button', { name: /복\s?제/ }).click()
    // 견적 규격: 기본은 대응표 값(G1)이고, 줄마다 사람이 고를 수 있다(B1)
    await expect(g1.getByText('규칙', { exact: true })).toBeVisible()
    const b1 = lines.filter({ has: page.locator('input[value="B1"]') })
    const quoteSpec = b1.getByLabel('견적 규격')
    await quoteSpec.click()
    await quoteSpec.fill('SQ-80x80x3.0')
    await quoteSpec.press('Enter')
    await expect(b1).toContainText('고름')
    await expect(lines).toHaveCount(9)
    await page.getByRole('button', { name: /^저\s?장$/ }).click()
    await expect(toast(page, '부재 목록을 저장했습니다.')).toBeVisible()
    await expect(lines).toHaveCount(9)
    await expect(lines.filter({ hasText: '고침' })).toHaveCount(2)
    await expect(lines.filter({ hasText: '고름' })).toHaveCount(1)
    await expect(lines.filter({ hasText: '넣은 줄' })).toHaveCount(2)
    await expect(lines.filter({ hasText: '붙여넣기' })).toHaveCount(1)
    await expect(page.getByText('9줄 · 고치거나 넣은 줄 5 · 자동 줄 6 가운데 그대로 4')).toBeVisible()
    // 확정하면 고칠 수 없다
    await page.getByRole('button', { name: /^확\s?정$/ }).click()
    await page.locator('.ant-popconfirm button', { hasText: /확\s?정/ }).click()
    await expect(toast(page, '부재 목록을 확정했습니다')).toBeVisible()
    await expect(page.getByTestId('member-confirm-first')).toHaveCount(0)
    await expect(page.getByRole('button', { name: '줄 더하기' })).toHaveCount(0)
    await expect(lines.locator('input')).toHaveCount(0)
  })

  test('10b 키가 없는 서버에서는 Autodesk 비교가 보이지 않는다 (QTE-02)', async ({ page }) => {
    await open(page, '/qte-02', '부재 목록', false)
    await pickSite(page, SEED_SITE)
    await expect(page.locator('tr.ant-table-row').first()).toBeVisible()
    await expect(page.locator('body')).not.toContainText('Autodesk')
    await expect(page.getByText('도면 인식 비교')).toHaveCount(0)
  })

  test('11 현장 견적 — 단가 출처(협의·일반·직접 입력), 차감 줄, 판·최종 표시', async ({ page }) => {
    await open(page, '/qte-03?view=rule', '견적', false)
    await pickSite(page, SEED_SITE)
    await expect(page.getByText('저장한 견적이 없습니다.')).toBeVisible()
    const card = page.locator('.ant-card').filter({ hasText: '새 견적 만들기' })
    // P1 줄은 kg당 단가를 직접 넣는다
    await card.locator('tr.ant-table-row').filter({ hasText: 'P1' }).locator('.ant-input-number input').fill('1500')
    await card.getByRole('button', { name: '운반비 줄 더하기' }).click()
    await card.getByLabel('운반비 내용').fill('5톤 운반 1대')
    await card.getByLabel('운반비 금액').fill('300000')
    await card.getByRole('button', { name: '차감 줄 더하기' }).click()
    await card.getByLabel('차감 내용').fill('잔재 차감')
    await card.getByLabel('차감 금액').fill('50000')
    await card.getByLabel('차감 금액').press('Tab')
    await card.getByRole('button', { name: '견적 저장' }).click()
    await expect(toast(page, '견적 1판을 저장했습니다.')).toBeVisible()
    const detail = page.locator('.ant-card').filter({ hasText: /견적 C-0001-\d{4}-\d{3} · 1판/ }).last()
    const rows = detail.locator('tr.ant-table-row')
    await expect(rows.filter({ hasText: '협의 단가' })).toHaveCount(3)
    await expect(rows.filter({ hasText: '직접 입력' })).toHaveCount(1)
    await expect(rows.filter({ hasText: '일반 단가' })).toHaveCount(5)
    await expect(rows.filter({ hasText: 'C-120x60x3.0 → C-120x60x2.8' })).toHaveCount(3)
    await expect(rows.filter({ hasText: '잔재 차감' })).toContainText('-50,000')
    await expect(detail.getByText('직접 입력한 단가(단가표를 쓰지 않음)')).toBeVisible()
    await expect(detail.getByText(/합계 [\d,]+ 원/)).toBeVisible()
    await expect(detail.getByText('빠진 입력값 있음')).toHaveCount(0)
    // 최종 표시
    await detail.getByRole('button', { name: '최종으로 표시' }).click()
    await page.locator('.ant-popconfirm button', { hasText: /표\s?시/ }).click()
    await expect(toast(page, '1판을 최종 견적으로 표시했습니다.')).toBeVisible()
    await expect(detail.getByText('최종', { exact: true }).first()).toBeVisible()
    // 최종 견적 → 작업지시: 구역 × 견적 규격으로 묶인다(이 현장은 구역이 없어 규격 셋 = 3건)
    const orders = page.locator('.ant-card').filter({ hasText: /작업지시 \(C-0001-\d{4}-\d{3}\)/ }).last()
    await expect(orders.getByText('만든 작업지시가 없습니다.')).toBeVisible()
    await orders.getByRole('button', { name: '최종 견적으로 작업지시 만들기' }).click()
    await expect(toast(page, '작업지시 3건을 만들었습니다.')).toBeVisible()
    const mapped = orders.locator('tr.ant-table-row').filter({ hasText: 'C-120x60x2.8' })
    await expect(mapped).toContainText('3줄')
    await expect(mapped).toContainText('구역 없음')
    await expect(orders.getByRole('button', { name: '최종 견적으로 작업지시 만들기' })).toHaveCount(0)
    const changed = orders.getByText('견적이 바뀌었습니다. 작업지시는 아직 앞 견적의 것입니다.')
    await expect(changed).toHaveCount(0)
    // 견적을 한 판 더 만들어 최종으로 바꾸면 먼저 알린다(자동으로 바꾸지 않는다)
    await card.getByRole('button', { name: '견적 저장' }).click()
    await expect(toast(page, '견적 2판을 저장했습니다.')).toBeVisible()
    const second = page.locator('.ant-card').filter({ hasText: /견적 C-0001-\d{4}-\d{3} · 2판/ }).last()
    await second.getByRole('button', { name: '최종으로 표시' }).click()
    await page.locator('.ant-popconfirm button', { hasText: /표\s?시/ }).click()
    await expect(toast(page, '2판을 최종 견적으로 표시했습니다.')).toBeVisible()
    await expect(changed).toBeVisible()
    // 어떻게 바뀌는지 보고 나서 새 판으로 맞춘다
    await orders.getByRole('button', { name: '작업지시 새 판 만들기' }).click()
    const plan = page.locator('.ant-modal').filter({ hasText: '이렇게 바뀝니다' })
    await expect(plan.locator('tr.ant-table-row')).toHaveCount(3)
    await plan.getByRole('button', { name: '이대로 바꾸기' }).click()
    await expect(toast(page, '작업지시를 마지막 견적에 맞췄습니다.')).toBeVisible()
    await expect(changed).toHaveCount(0)
  })
})

test.describe('관리자 — 견적 작성', () => {
  test.use({ storageState: stateOf('admin') })

  test('11a 출하관리 — 칸 순서와 말은 받은 송장과 같다(날짜·납품처, 줄은 NO·품명·규격·길이·수량·비고) (SHP-01)', async ({ page }) => {
    // 앞의 11에서 만든 현장 작업지시로 오늘 나갈 출하와 출하 줄 두 개를 API로 넣는다(출하 줄을 넣는 화면은 없다)
    const sites = (await (await page.request.get('/api/qte/sites')).json()) as { items: { name: string; site_no: string }[] }
    const siteNo = sites.items.find((s) => s.name === SEED_SITE)?.site_no ?? ''
    expect(siteNo).not.toBe('')
    const options = (await (await page.request.get(`/api/shp/shippable-orders?q=${encodeURIComponent(siteNo)}`)).json()) as { id: number }[]
    expect(options.length).toBeGreaterThan(0)
    const headers = { 'X-CSRF-Protection': '1' }
    const made = await page.request.post('/api/shp/shipments', {
      headers,
      data: { production_order_id: options[0].id, planned_ship_date: kst(0, false), quantity: '14', remarks: '1차 출하' },
    })
    expect(made.status()).toBe(201)
    const shipment = (await made.json()) as { id: number; shipment_no: string }
    const lines = await page.request.put(`/api/shp/shipments/${shipment.id}/lines`, {
      headers,
      data: {
        lines: [
          { name: '포스트 P-1', length_mm: '2400', quantity: '8', bundle_no: '다발 B-1' },
          { name: '거더 G-1', length_mm: '4900', quantity: '6' },
        ],
      },
    })
    expect(lines.status()).toBe(200)
    await open(page, '/shp-01', '출하관리')
    const today = page.getByLabel('오늘 나갈 것', { exact: true })
    const line = today.locator('tr.ant-table-row').filter({ hasText: shipment.shipment_no })
    await expect(line).toContainText('1차 출하')
    // 머리글의 순서(펼침 단추 칸처럼 글자가 없는 칸은 뺀다)
    const titles = async (scope: typeof today) => (await scope.locator('thead').first().locator('th').allTextContents()).map((t) => t.trim()).filter(Boolean)
    expect(await titles(today)).toEqual(['날짜', '납품처', '품명', '수량', '비고', '출하번호', '제품 LOT', '처리'])
    await line.locator('.ant-table-row-expand-icon').click()
    const detail = page.getByLabel(`출하 줄 ${shipment.shipment_no}`).first()
    await expect(detail.locator('tr.ant-table-row').first()).toBeVisible()
    expect(await titles(detail)).toEqual(['NO', '품명', '규격', '길이', '수량', '비고'])
    await expect(detail.locator('tr.ant-table-row').first()).toContainText('포스트 P-1')
    await expect(detail.locator('tr.ant-table-row').first()).toContainText('다발 B-1')
    await page.screenshot({ path: join(OUT, '11a-invoice.png'), fullPage: true })
  })

  test('11b 견적 작성 — 추정·없음 표시, 값 넣기, 추정 한꺼번에 확인, 확정, 새 판', async ({ page }) => {
    // 생성기가 만든 현장의 부재 목록에서 시작한다
    await estimateFlow(page, SEED_SITE, '11b')
    // 이 회사 견적서의 순서: 부재 줄 → 볼트 → 운반비 → 합계
    for (const title of ['부재', '볼트', '운반비']) {
      await expect(page.locator('.ant-card-head-title').filter({ hasText: new RegExp(`^${title}$`) })).toBeVisible()
    }
    const summary = page.getByLabel('합계 표')
    for (const label of ['부재 계', '볼트', '운반비', '합계(부가세 별도)']) {
      await expect(summary.getByRole('cell', { name: label, exact: true })).toBeVisible()
    }
    await expect(page.getByRole('columnheader', { name: 'kg 단가(원)' })).toBeVisible()
  })

  test('11c 견적 작성 — 부재 100줄: 줄 높이 일정, 구역 소계, 같은 이유의 추정은 묶음으로 확인 (QTE-03)', async ({ page }) => {
    await page.goto('/qte-03')
    const source = page.getByLabel('견적을 시작할 자료')
    await source.click()
    await page.keyboard.type(LARGE_SITE)
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: LARGE_SITE }).first().click()
    await page.getByRole('button', { name: '견적 작성 시작' }).click()
    await expect(page).toHaveURL(/estimate=\d+/)
    const members = page.locator('[data-section="members"]')
    const lines = members.locator('tr.ant-table-row:not(.estimate-subtotal)')
    await expect(lines).toHaveCount(100)
    // 칸이 글자 단위로 쪼개지지 않는다: 100줄의 높이가 모두 같다
    const heights = await lines.evaluateAll((rows) => rows.map((row) => Math.round(row.getBoundingClientRect().height)))
    expect(new Set(heights).size, `줄 높이 ${[...new Set(heights)].join(', ')}`).toBe(1)
    expect(heights[0]).toBeLessThan(48)
    // 표가 옆으로 넘치지 않는다(1440 폭 화면에서 모든 칸이 보인다)
    const overflow = await members.locator('.ant-table-content, .ant-table-body').first().evaluate((el) => el.scrollWidth - el.clientWidth)
    expect(overflow).toBeLessThanOrEqual(1)
    // 구역(동)별로 묶이고 묶음마다 소계가 있다
    await expect(members.locator('tr.estimate-subtotal')).toHaveCount(4)
    await expect(members.locator('tr.estimate-subtotal').first()).toContainText('가동 소계 (25줄)')
    // 확인할 것은 줄 수가 아니라 묶음 수다
    const side = page.getByLabel('확인 필요')
    const groups = side.locator('.estimate-group')
    const groupCount = await groups.count()
    expect(groupCount).toBeLessThanOrEqual(10)
    test.info().annotations.push({ type: '100줄 견적의 확인 묶음 수', description: String(groupCount) })
    await page.screenshot({ path: join(OUT, '11c-1-hundred-lines.png'), fullPage: true })
    // 규격별 kg 단가를 한 번에 바꾼다: 묶음을 펼쳐 값을 넣으면 그 묶음의 줄이 모두 바뀐다
    const priceGroup = groups.filter({ hasText: 'kg 단가' }).first()
    await priceGroup.click()
    const countText = (await priceGroup.textContent()) ?? ''
    const many = Number(/· (\d+)줄/.exec(countText)?.[1] ?? '0')
    expect(many).toBeGreaterThan(10)
    await priceGroup.getByLabel('묶음에 넣을 값').fill('1234')
    await priceGroup.getByRole('button', { name: `${many}줄에 한 번에 넣기` }).click()
    await expect(members.locator('input[aria-label="kg 단가"][value="1,234"]')).toHaveCount(many)
    await expect(groups).toHaveCount(groupCount - 1)
    await page.screenshot({ path: join(OUT, '11c-2-bulk-price.png'), fullPage: true })
  })

})

// 견적 담당 계정으로 견적을 직접 확정한다(11e가 이 견적으로 작업지시를 만든다)
test.describe('영업·견적 역할', () => {
  test.use({ storageState: stateOf('estimator') })

  test('11d 끝까지 가는 한 건(앞) — 현장 부재 목록에서 견적을 확정하면 다음 할 일이 보인다 (QTE-03)', async ({ page, watch }) => {
    watch.allow(409) // 11c가 같은 현장으로 견적을 이미 만들었다: 서버가 먼저 묻고, 하나 더 만든다
    // 부재 100줄짜리 현장이라 없는 값을 하나씩 넣는 데 오래 걸린다(느린 날 3분을 넘겨 중간에 끊겼다)
    test.setTimeout(420_000)
    await confirmEstimate(page, LARGE_SITE, CASE_TITLE, '11d')
    // 견적 담당은 금액을 본다
    await expect(page.getByLabel('합계 요약')).toContainText(/[\d,]+\s*원/)
  })

  test('17b 첫 화면(영업·견적) — 견적 묶음과 도면·부재 목록·견적 단계의 현장만, 작업지시·출하 단추가 없다 (HUB-02)', async ({ page }) => {
    await homeScreen(page, 'home-estimator', ['확인 필요한 견적', '최근 확정'])
    for (const section of ['만들 작업지시', '진행 중', '오늘 들어올 것', '오늘 나갈 것']) {
      await expect(page.getByLabel(section, { exact: true })).toHaveCount(0)
    }
    for (const name of ['작업지시 만들기', '공정 실적 넣기', '입고 등록', '출하 처리', '출하 등록·완료']) {
      await expect(page.locator('.ant-layout-content').getByRole('button', { name, exact: true })).toHaveCount(0)
    }
  })

  test('17 역할 확인(영업·견적) — 입고·출하·작업지시 등록 단추는 없다', async ({ page }) => {
    const checks: [string, string, string[]][] = [
      ['/inb-01', '입고관리', ['입고 등록', '수정']],
      ['/shp-01', '출하관리', ['출하 등록', '수정', '출하 완료']],
      ['/prc-01', '공정실적관리', [`${UNIT} 등록`, '작업지시 만들기']],
    ]
    for (const [path, title, buttons] of checks) {
      await page.goto(path)
      await expect(page.getByRole('heading', { name: title })).toBeVisible()
      await expect(page.locator('tr.ant-table-row').first()).toBeVisible()
      for (const name of buttons) {
        await expect(page.getByRole('button', { name, exact: true })).toHaveCount(0)
      }
    }
    await page.goto('/adm-01')
    await expect(page.getByText('이 기능을 사용할 권한이 없습니다.')).toBeVisible()
  })
})

test.describe('관리자 — 첫 화면', () => {
  test.use({ storageState: stateOf('admin') })

  test('14 첫 화면(관리자) — 역할의 할 일 묶음, 현장은 단계별로 묶여 있고 한 줄을 누르면 서류가 열린다', async ({ page }) => {
    await homeScreen(page, 'home-admin', ['확인 필요한 견적', '만들 작업지시', '납기 지남', '진행 중', '오늘 입고', '오늘 나갈 것'])
    // 왼쪽 위: 회사 로고만 있다(이름이 로고 안에 있다). 탭 제목은 회사 이름(ADM-01)
    await expect(page).toHaveTitle('원터치')
    const brand = page.getByRole('banner').getByTestId('company-brand')
    const logo = brand.getByRole('img', { name: '원터치', exact: true })
    await expect(brand).toHaveText('')
    expect(await logo.boundingBox()).toMatchObject({ width: 161.5, height: 38 })
    // 휴대폰 폭에서도 로고가 그대로이고 화면이 옆으로 넘치지 않는다
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(page.getByRole('button', { name: '메뉴 열기' })).toBeVisible()
    expect(await logo.boundingBox()).toMatchObject({ width: 161.5, height: 38 })
    expect(await page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')).toBe(0)
    await page.setViewportSize({ width: 1440, height: 900 })
    const board = page.getByLabel('지금 처리할 것', { exact: true })
    // 견적을 확정한 현장은 "작업지시 만들기" 단계에 있다
    const line = board.locator('tr.ant-table-row').filter({ hasText: LARGE_SITE }).first()
    await expect(line).toContainText('작업지시 만들기')
    await line.click()
    const docs = page.locator('.ant-drawer').getByLabel('이 건의 서류')
    await expect(docs).toContainText('다음 할 일')
    // 현장 창: 견적 합계·확정일·부재 줄 수가 한 줄로 보인다
    const facts = docs.getByLabel('이 건의 요약')
    await expect(facts).toContainText(/견적 합계\s*[\d,]+원/)
    await expect(facts).toContainText(/견적 확정일\s*\d{4}-\d{2}-\d{2}/)
    await expect(facts).toContainText(/부재 줄 수\s*[\d,]+줄/)
    await expect(docs.getByRole('link', { name: '부재 목록' })).toBeVisible()
    await expect(docs.getByLabel('이어진 서류')).toBeVisible()
    await expect(docs.getByText('견적서 보기')).toBeVisible()
    await docs.scrollIntoViewIfNeeded()
    await page.locator('.ant-drawer').screenshot({ path: join(OUT, 'home-admin-docs.png') })
    await page.locator('.ant-drawer-close').click()
    // 묶는 기준을 바꾸고, 이름 일부만 넣어도 찾는다
    await board.getByText('거래처별', { exact: true }).click()
    await board.getByLabel('처리할 것 찾기').fill(LARGE_SITE.slice(3))
    await expect(board.locator('tr.ant-table-row')).toHaveCount(1)
    // 현장 화면의 기본도 같은 목록이다
    await page.goto('/qte-01')
    await expect(page.getByLabel('지금 처리할 것', { exact: true })).toBeVisible()
  })
})

test.describe('생산 역할 — 할 일', () => {
  test.use({ storageState: stateOf('production') })

  test('15 첫 화면(생산) — 만들 작업지시의 줄에서 그 건의 서류로 간다', async ({ page }) => {
    await homeScreen(page, 'home-production', ['만들 작업지시', '납기 지남', '진행 중'])
    // 생산 담당의 첫 화면: 입고·출하·견적 묶음이 없고, 처리할 것에는 작업지시·생산 단계의 현장만 있다
    for (const section of ['오늘 들어올 것', '오늘 나갈 것', '확인 필요한 견적']) {
      await expect(page.getByLabel(section, { exact: true })).toHaveCount(0)
    }
    const board = page.getByLabel('지금 처리할 것', { exact: true })
    for (const name of ['도면 올리기', '부재 목록 확인·확정', '견적 작성·확정']) {
      await expect(board.getByRole('button', { name, exact: true })).toHaveCount(0)
    }
    await page.getByLabel('만들 작업지시', { exact: true }).getByRole('button', { name: '작업지시 만들기' }).first().click()
    await expect(page).toHaveURL(/\/prc-01\?todo=\d+/)
    await expect(page.locator('.ant-drawer').getByLabel('이어진 서류')).toBeVisible()
  })

  test('11e끝까지 가는 한 건(뒤) — 확정한 견적이 할 일에 뜨고 작업지시가 된다 (PRC-01)', async ({ page }) => {
    await makeWorkOrdersFromTodo(page, CASE_TITLE, '11e')
  })
})

test.describe('입고·출하 역할', () => {
  test.use({ storageState: stateOf('logistics') })

  test('18 오늘 나갈 것 — 검사가 끝난 건은 한 줄의 "출하 완료"로 저장된다', async ({ page }) => {
    await open(page, '/shp-01', '출하관리')
    // 준비 단계에서 출하에 필요한 검사에 합격해 둔 작업지시로 오늘 나갈 출하 예정을 하나 더 낸다
    await page.getByRole('button', { name: '출하 등록' }).click()
    // 후보는 수주번호로 찾고(작업지시 번호로는 찾지 않는다), 같은 수주의 두 작업지시 가운데 검사한 쪽을 고른다
    const picker = field(dialog(page), `${UNIT}(수주번호)`).locator('.ant-select')
    await picker.click()
    await page.keyboard.type(ctx.shipped.orderNo)
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option').filter({ hasText: ctx.shipped.workOrderNo }).first().click()
    await expect(picker).toContainText(ctx.shipped.workOrderNo)
    await fill(dialog(page), '수량', '250')
    await setDate(dialog(page), '출하 예정일', kst(0, false))
    await save(page)
    const saved = toast(page, /저장했습니다\. 출하 SH-\d{6}-\d{3}, 제품 LOT FG-\d{6}-\d{3}/)
    await expect(saved).toBeVisible()
    const shipmentNo = /SH-\d{6}-\d{3}/.exec((await saved.textContent()) ?? '')?.[0] ?? ''
    expect(shipmentNo).not.toBe('')
    const today = page.getByLabel('오늘 나갈 것', { exact: true })
    const line = today.locator('tr.ant-table-row').filter({ hasText: shipmentNo })
    await expect(line).toContainText('250')
    await line.getByRole('button', { name: '출하 완료' }).click()
    await expect(toast(page, `출하 완료로 저장했습니다. 출하 ${shipmentNo}`)).toBeVisible()
    // 저장됐다: 오늘 나갈 것에서 빠지고, 다시 열어도 전체 목록에 납기 판정이 있다
    await expect(line).toHaveCount(0)
    await page.reload()
    await search(page, shipmentNo)
    const listed = page.locator('tr.ant-table-row').filter({ hasText: shipmentNo }).last()
    await expect(listed).toContainText(/납기 안|납기 넘김/)
    await expect(listed).not.toContainText('출하 전')
    await expect(today.locator('tr.ant-table-row').filter({ hasText: shipmentNo })).toHaveCount(0)
    await page.screenshot({ path: join(OUT, '18.png'), fullPage: true })
  })

  test('18b 오늘 들어올 것 — 입고 예정의 줄에서 입고를 등록하면 줄이 빠진다 (INB-01)', async ({ page }) => {
    await homeScreen(page, 'home-logistics', ['오늘 들어올 것', '오늘 입고', '오늘 나갈 것'])
    // 입고·출하 담당의 첫 화면: 작업지시·실적·견적 묶음과 그 단추가 없다
    for (const section of ['만들 작업지시', '진행 중', '확인 필요한 견적']) {
      await expect(page.getByLabel(section, { exact: true })).toHaveCount(0)
    }
    for (const name of ['작업지시 만들기', '공정 실적 넣기', '도면 올리기', '부재 목록 확인·확정', '견적 작성·확정']) {
      await expect(page.locator('.ant-layout-content').getByRole('button', { name, exact: true })).toHaveCount(0)
    }
    await receiveFromPlan(page, '18b')
  })

  test('19 역할 확인(입고·출하) — 단가는 없고 작업지시 등록 단추도 없다', async ({ page }) => {
    await open(page, '/inb-01', '입고관리')
    await expect(page.getByText('단가는 권한이 있는 역할에만 보입니다.')).toBeVisible()
    await expect(page.getByRole('columnheader', { name: /단가/ })).toHaveCount(0)
    await expect(page.getByLabel('오늘 입고', { exact: true }).getByRole('button', { name: '입고 등록' })).toBeVisible()
    await page.goto('/prc-01')
    await expect(page.getByRole('heading', { name: '공정실적관리' })).toBeVisible()
    await expect(page.locator('tr.ant-table-row').first()).toBeVisible()
    await expect(page.getByRole('button', { name: `${UNIT} 등록`, exact: true })).toHaveCount(0)
  })
})

test.describe('관리자 — 기준정보', () => {
  test.use({ storageState: stateOf('admin') })

  test('13 기준정보 — 규격·단중, kg 단가 엑셀 올리기(미리보기 → 확정), 거래처별 대응표', async ({ page, watch }) => {
    watch.allow(409)
    await open(page, '/qte-03?view=rule', '견적', false)
    const card = page.locator('.ant-card').filter({ hasText: '기준정보 (규격 · 단가 · 거래처별 대응표)' })
    // 규격: 단중 없이 등록하면 "단중 없음", 단중을 넣어 저장하면 사라진다
    const code = `E2E-${ctx.runId}`
    await fill(card, '규격 코드', code)
    await fill(card, '높이', '90')
    await fill(card, '폭', '45')
    await fill(card, '두께', '2.2')
    await card.getByRole('button', { name: '규격 등록' }).click()
    await expect(toast(page, '규격을 등록했습니다.')).toBeVisible()
    const spec = row(card, code)
    await expect(spec).toContainText('단중 없음')
    await spec.getByLabel(`${code} 단중`).fill('3.3')
    await spec.getByRole('button', { name: /저\s?장/ }).click()
    await expect(toast(page, `${code}의 단중을 저장했습니다.`)).toBeVisible()
    await expect(row(card, code)).not.toContainText('단중 없음')
    // kg 단가: 엑셀 미리보기 → 확정
    await card.getByRole('tab', { name: 'kg 단가(일반 · 거래처)' }).click()
    await expect(card.getByText('협의 단가 · C-0001')).toBeVisible()
    await card.locator('input[type="file"]').setInputFiles(join(FIXTURES, 'site', RATE_FILE))
    await card.getByRole('button', { name: '미리보기' }).click()
    await expect(card.getByText('읽은 줄 4개, 오류가 있는 줄 0개')).toBeVisible()
    await card.getByRole('button', { name: '확정해서 넣기' }).click()
    await expect(toast(page, '단가 4줄을 넣었습니다.')).toBeVisible()
    await expect(card.getByText('협의 단가 · C-0002')).toBeVisible()
    // 같은 파일을 다시 올리면 모두 "이미 있음"이라 확정할 수 없다
    await card.locator('input[type="file"]').setInputFiles(join(FIXTURES, 'site', RATE_FILE))
    await card.getByRole('button', { name: '미리보기' }).click()
    await expect(card.getByText('읽은 줄 4개, 오류가 있는 줄 4개')).toBeVisible()
    await expect(card.getByRole('button', { name: '확정해서 넣기' })).toBeDisabled()
    // 대응표는 거래처별이다
    await card.getByRole('tab', { name: '거래처별 대응표' }).click()
    const pane = card.getByRole('tabpanel').filter({ visible: true })
    await expect(row(pane, 'C-0001')).toContainText('C-120x60x2.8')
    await fill(pane, '거래처 코드', 'C-0002')
    // 규격은 글자를 쳐서 걸러 낸 뒤 고른다
    for (const [label, code] of [
      ['도면 규격', 'C-120x60x3.0'],
      ['견적 규격', 'C-120x60x2.6'],
    ]) {
      const input = pane.getByLabel(label)
      await input.click()
      await input.fill(code)
      await input.press('Enter')
    }
    await card.getByRole('button', { name: '대응표 줄 등록' }).click()
    await expect(toast(page, '대응표 줄을 등록했습니다.')).toBeVisible()
    await expect(row(pane, 'C-0002')).toContainText('C-120x60x2.6')
  })
})

test.describe('조회 역할', () => {
  test.use({ storageState: stateOf('viewer') })

  test('16 첫 화면(조회) — 진행 중과 오늘 나갈 것만 보인다', async ({ page }) => {
    await homeScreen(page, 'home-viewer', ['납기 지남', '진행 중', '오늘 나갈 것'])
    await expect(page.getByLabel('확인 필요한 견적', { exact: true })).toHaveCount(0)
    await expect(page.getByLabel('만들 작업지시', { exact: true })).toHaveCount(0)
    // 조회는 읽기만: 처리할 것 목록에 다음 할 일은 글로만 있고 단추가 없다
    const board = page.getByLabel('지금 처리할 것', { exact: true })
    await expect(board.locator('tr.ant-table-row').first()).toBeVisible()
    for (const name of ['작업지시 만들기', '공정 실적 넣기', '도면 올리기', '부재 목록 확인·확정', '견적 작성·확정', '출하 등록·완료']) {
      await expect(page.locator('.ant-layout-content').getByRole('button', { name, exact: true })).toHaveCount(0)
    }
  })

  test('12 현장 견적 — 금액 권한이 없으면 중량까지만 보인다', async ({ page }) => {
    await open(page, '/qte-03?view=rule', '견적', false)
    await pickSite(page, SEED_SITE)
    await expect(page.getByText('금액은 금액 권한이 있는 역할에만 보입니다.')).toBeVisible()
    await expect(row(page, '1판')).toContainText('권한 없음')
    await expect(page.getByText(/총중량 [\d,]+ kg/)).toBeVisible()
    await expect(page.getByText(/합계 [\d,]+ 원/)).toHaveCount(0)
    await expect(page.getByText('단가 출처')).toHaveCount(0)
    await expect(page.getByText('협의 단가')).toHaveCount(0)
    await expect(page.getByText('새 견적 만들기')).toHaveCount(0)
  })
})

test.describe('관리자(마무리)', () => {
  test.use({ storageState: stateOf('admin') })

  test('50 점검 그림 — 기능 45개의 화면을 메뉴 순서대로 한 장씩 남긴다(점검표 45줄과 대조)', async ({ page }) => {
    test.setTimeout(300_000)
    expect(await auditShots(page, { 'QTE-03-rule': '/qte-03?view=rule' })).toBe(46)
  })
})
