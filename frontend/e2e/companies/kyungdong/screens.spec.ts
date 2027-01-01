// 화면 확인 순서(docs/demo/kd-trace-demo.md 0~21)와 기존 화면을 브라우저로 그대로 따라 한다.
// 테스트 이름 맨 앞의 번호가 캡처 파일 이름이고 결과표의 번호다. 한 화면이 실패해도 다음 화면은 돈다.
import type { Page } from '@playwright/test'
import { join } from 'node:path'
import {
  FIXTURES,
  OUT,
  auditShots,
  choose,
  clearDate,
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
// scripts/dev.sh e2e가 먼저 돌리는 가상 도면·견적 흐름 생성기(simulator.quote_flow)의 첫 건
const YEAR = kst(0, false).slice(2, 4)
const FLOW = { orderNo: `VQO-${YEAR}-0001`, drawingNo: `VQD-${YEAR}-0001` }
// 도면 → 견적 확정 → 작업지시까지 끝까지 가는 한 건의 건명(29c에서 적고 29d에서 찾는다)
const CASE_TITLE = 'e2e 끝까지 가는 건'

async function search(page: Page, text: string): Promise<void> {
  const input = page.locator('.ant-input-search input').first()
  await input.fill(text)
  await input.press('Enter')
}

test.describe('로그인 전', () => {
  test.use({ storageState: { cookies: [], origins: [] } })

  test('00 로그인 화면 — 회사 표시, 데이터 종류 표시는 없다', async ({ page, watch }) => {
    watch.allow(401) // 로그인 전의 내 정보 조회
    await page.goto('/login')
    await expect(page.getByText('계정은 환경마다 따로입니다')).toBeVisible()
    await expect(page.getByRole('button', { name: '로그인' })).toBeVisible()
    // 2026-12-23 PM 결정: 화면 표시는 없애고 내부 표식만 유지한다
    await expectNoSyntheticWords(page)
  })

  test('00b 로그인 화면 — 회사 문양과 이름만 있고 시스템 이름은 없다, 탭 제목은 회사 이름 (ADM-01)', async ({ page, watch }) => {
    watch.allow(401)
    await page.goto('/login')
    await expect(page).toHaveTitle('경동글로벌텍')
    const brand = page.getByTestId('company-brand')
    await expect(brand.getByRole('heading', { name: '경동글로벌텍' })).toBeVisible()
    await expect(page.getByText('제조 업무 시스템')).toHaveCount(0)
    // 회사 문양이 실제로 읽혔다(깨진 그림이면 가로 크기가 0이다). 이름은 글자로 쓴다
    const logo = brand.getByTestId('company-logo')
    await expect(logo).toBeVisible()
    expect(await logo.evaluate((img) => (img as unknown as { naturalWidth: number }).naturalWidth)).toBeGreaterThan(0)
    // 계정·비밀번호를 보여 주는 빠른 로그인은 없다: 입력 칸은 비어 있고 단추는 로그인 하나뿐이다
    await expect(page.getByLabel('아이디')).toHaveValue('')
    await expect(page.getByLabel('비밀번호')).toHaveValue('')
    await expect(page.getByRole('button', { name: /로그인/ })).toHaveCount(1)
    await page.screenshot({ path: join(OUT, 'brand-login.png'), fullPage: true })
  })
})

test.describe('관리자', () => {
  test.use({ storageState: stateOf('admin') })

  test('01 입고관리 — 등록·자동 LOT·수정·입력 거부', async ({ page, watch }) => {
    watch.allow(422)
    await open(page, '/inb-01', '입고관리')
    await page.getByLabel('오늘 입고', { exact: true }).getByRole('button', { name: '입고 등록' }).click()
    const form = dialog(page)
    await choose(page, form, '공급처', ctx.supplierName)
    await fill(form, '재질', 'STS316L')
    const spec = `E2E ${ctx.runId} UI PLATE 8T`
    await fill(form, '규격', spec)
    await fill(form, '중량(kg)', '0')
    await save(page)
    await expect(form.getByText('0보다 큰 숫자를 입력하세요.').or(page.getByText('입력값을 확인해 주세요.')).first()).toBeVisible()
    await fill(form, '중량(kg)', '850.5')
    await fill(form, '단가(원/kg)', '4200')
    await save(page)
    await expect(toast(page, /저장했습니다\. 원자재 LOT RM-\d{6}-\d{3}/)).toBeVisible()
    // 새 입고는 두 곳에 뜬다: 위의 "오늘 입고" 카드(단가 칸 없음)와 아래 전체 목록(단가 칸 있음).
    // 단가는 전체 목록의 줄에서 본다(첫 줄을 잡으면 어느 표가 먼저 그려졌는지에 따라 달라진다)
    await expect(row(page.getByLabel('오늘 입고', { exact: true }), spec)).toBeVisible()
    const created = page.locator('tr.ant-table-row').filter({ hasText: spec }).last()
    await expect(created).toContainText('검사 전')
    await expect(created).toContainText('4200')
    await created.getByRole('button', { name: '수정' }).click()
    await expect(field(dialog(page), '원자재 LOT 번호').locator('input')).toBeDisabled()
    await fill(dialog(page), '중량(kg)', '900')
    await save(page)
    await expect(created).toContainText('900')
    await search(page, 'STS316L')
    await expect(row(page, spec)).toBeVisible()
  })

  test('02 원자재 이력조회 — LOT 검색과 영향 범위', async ({ page }) => {
    await page.goto('/inb-02')
    await expect(page.getByRole('heading', { name: '원자재 이력조회' })).toBeVisible()
    // 찾기 전에도 빈 화면이 아니다: 최근 입고한 LOT이 보인다
    await expect(page.getByText('최근 입고한 원자재 LOT')).toBeVisible()
    await expect(page.locator('tr.ant-table-row').first()).toBeVisible()
    await search(page, ctx.materialLotNo)
    await row(page, ctx.materialLotNo).click()
    await expect(page.getByText('영향 범위(이 LOT을 쓴 곳)')).toBeVisible()
    await expectNoSyntheticWords(page)
    await expect(page.getByText('이 LOT을 쓴 제작 건이 없습니다.')).toBeVisible()
    await search(page, `NO-SUCH-${ctx.runId}`)
    await expect(page.getByText('찾는 원자재 LOT이 없습니다.')).toBeVisible()
  })

  test('32 입고 데이터관리 — 정합성 점검 6개와 표준화 후보, LOT 이력으로 이동', async ({ page }) => {
    await open(page, '/inb-03', '입고 데이터관리')
    await expect(page.getByText('걸린 점검이 없는 LOT')).toBeVisible()
    for (const name of ['불합격 LOT 사용', '입고 전 사용', '입고량 초과 사용', '이중 등록 의심', '입고검사 없음', '성적서 번호 없음']) {
      await expect(page.locator('.ant-collapse-header').filter({ hasText: name })).toBeVisible()
    }
    await expect(page.locator('.ant-card').filter({ hasText: '재질 표기 표준화 후보' }).first()).toBeVisible()
    // 자동 테스트가 등록한 원자재 LOT은 입고검사가 없으므로 이 점검에 한 건 이상 걸린다
    const panel = page.locator('.ant-collapse-item').filter({ hasText: '입고검사 없음' })
    await panel.locator('.ant-collapse-header').click()
    const first = panel.locator('tr.ant-table-row').first()
    await expect(first).toContainText('입고검사 기록 없음')
    const lotNo = (await first.locator('a').first().textContent()) ?? ''
    // 묶음이 펼쳐지는 중에 누르면 누르기가 빗나가 화면이 넘어가지 않을 때가 있다(전체 실행에서 한 번 실패).
    // 넘어갈 때까지 다시 누른다.
    await expect(async () => {
      if (await first.locator('a').first().isVisible()) await first.locator('a').first().click({ timeout: 3_000 })
      await expect(page.getByRole('heading', { name: '원자재 이력조회' })).toBeVisible({ timeout: 3_000 })
    }).toPass({ timeout: 30_000 })
    await expect(page.getByText('영향 범위(이 LOT을 쓴 곳)')).toBeVisible()
    await expect(page.getByText(lotNo).first()).toBeVisible()
  })

  test('33 품질기준 관리 — 등록·중복 거부·수정·삭제', async ({ page, watch }) => {
    watch.allow(409)
    await open(page, '/mst-01', '품질기준 관리')
    const item = `자동 테스트 두께 ${ctx.runId}`
    const type = ctx.requiredInspections[0].name
    const register = async () => {
      await page.getByRole('button', { name: '기준 등록' }).click()
      await choose(page, dialog(page), '검사 종류', type)
      await fill(dialog(page), '검사 항목', item)
      await fill(dialog(page), '판정 기준', '시험 기준: 허용 범위 안일 것')
      await fill(dialog(page), '하한', '5.8')
      await fill(dialog(page), '상한', '6.2')
      await fill(dialog(page), '단위', 'mm')
      await save(page)
    }
    await register()
    await expect(toast(page, `저장했습니다. ${type} · ${item}`)).toBeVisible()
    const created = row(page, item)
    await expect(created).toContainText('공통')
    await expect(created).toContainText('5.8 ~ 6.2 mm')
    // 같은 검사 종류·모델·항목은 다시 등록할 수 없다
    await register()
    await expect(dialog(page).getByText('기준이 이미 있습니다')).toBeVisible()
    await dialog(page).locator('.ant-modal-close').click()
    await expect(dialog(page)).toBeHidden()
    await created.getByRole('button', { name: '수정' }).click()
    await fill(dialog(page), '상한', '6.5')
    await save(page)
    await expect(row(page, item)).toContainText('5.8 ~ 6.5 mm')
    await row(page, item).getByRole('button', { name: '삭제' }).click()
    await page.locator('.ant-popconfirm button').filter({ hasText: '삭제' }).click()
    await expect(toast(page, `삭제했습니다. ${type} · ${item}`)).toBeVisible()
    await expect(row(page, item)).toHaveCount(0)
  })

  test('34 작업표준관리 — 단계 등록·중복 거부·수정·삭제', async ({ page, watch }) => {
    watch.allow(409)
    await open(page, '/mst-02', '작업표준관리')
    const title = `자동 테스트 준비 ${ctx.runId}`
    const process = ctx.processNames[ctx.processCodes[4]]
    // 실행마다 다른 순서 번호를 쓴다(같은 공정·공통 모델의 같은 순서는 하나만 등록된다)
    const step = String(100 + (Number(ctx.runId.slice(-4)) % 800))
    const register = async () => {
      await page.getByRole('button', { name: '단계 등록' }).click()
      await choose(page, dialog(page), '공정', process)
      await fill(dialog(page), '순서', step)
      await fill(dialog(page), '작업', title)
      await fill(dialog(page), '절차', '시험 절차: 도면과 자재 LOT을 확인한다')
      await save(page)
    }
    await register()
    await expect(toast(page, `저장했습니다. ${process} ${step}단계 · ${title}`)).toBeVisible()
    const created = row(page, title)
    await expect(created).toContainText('공통')
    await expect(created).toContainText(process)
    await register()
    await expect(dialog(page).getByText('같은 순서의 단계가 이미 있습니다')).toBeVisible()
    await dialog(page).locator('.ant-modal-close').click()
    await expect(dialog(page)).toBeHidden()
    await created.getByRole('button', { name: '수정' }).click()
    await fill(dialog(page), '주의 사항', '시험 주의: 보호구 착용')
    await save(page)
    await expect(row(page, title)).toContainText('시험 주의: 보호구 착용')
    await row(page, title).getByRole('button', { name: '삭제' }).click()
    await page.locator('.ant-popconfirm button').filter({ hasText: '삭제' }).click()
    await expect(toast(page, `삭제했습니다. ${process} ${step}단계 · ${title}`)).toBeVisible()
    await expect(row(page, title)).toHaveCount(0)
  })

  test('35 시스템 설정 — 환경·한도 조회, 업무 설정 변경·범위 거부·기본값으로', async ({ page, watch }) => {
    watch.allow(422)
    await open(page, '/adm-04', '시스템 설정')
    // 2026-12-23 PM 결정: 실행 환경 칸에 데이터 종류를 표시하지 않는다(open이 화면 글자를 본다)
    await expect(page.locator('.ant-card').filter({ hasText: '실행 환경' }).first()).not.toContainText(/가상|synthetic/i)
    await expect(page.locator('.ant-card').filter({ hasText: '한도와 번호 접두어' }).first()).toContainText('유휴 만료')
    // 비밀값은 화면에 없다
    await expect(page.getByText(/api[ _]?key|postgresql:\/\//i)).toHaveCount(0)
    const setting = row(page, '납기 임박 일수')
    await expect(setting).toContainText('기본값')
    await setting.getByRole('button', { name: '바꾸기' }).click()
    await fill(dialog(page), '값(일)', '999')
    await save(page)
    await expect(dialog(page).getByText('0 이상 365 이하로 입력해 주세요.')).toBeVisible()
    await fill(dialog(page), '값(일)', '9')
    await save(page)
    await expect(toast(page, '저장했습니다. 납기 임박 일수 9일')).toBeVisible()
    await expect(row(page, '납기 임박 일수')).toContainText('화면에서 바꿈')
    // 다른 화면의 계산에 영향을 주지 않게 기본값으로 되돌린다(값을 비워 저장)
    await row(page, '납기 임박 일수').getByRole('button', { name: '바꾸기' }).click()
    await fill(dialog(page), '값(일)', '')
    await save(page)
    await expect(dialog(page)).toBeHidden()
    await expect(row(page, '납기 임박 일수')).toContainText('기본값')
    await expect(row(page, '납기 임박 일수')).not.toContainText('화면에서 바꿈')
  })

  test('36 작업조건관리 — 조건 등록·실제 값 비교·중복 거부·삭제', async ({ page, watch }) => {
    watch.allow(409)
    await open(page, '/prc-03', '작업조건관리')
    await expect(page.getByText('차이 기준')).toBeVisible()
    const name = `자동 테스트 표준 시간 ${ctx.runId}`
    const process = ctx.processNames[ctx.processCodes[4]]
    const register = async () => {
      await page.getByRole('button', { name: '조건 등록' }).click()
      await choose(page, dialog(page), '공정', process)
      await fill(dialog(page), '조건 이름', name)
      await fill(dialog(page), '표준값', '1')
      await save(page)
    }
    await register()
    await expect(toast(page, `저장했습니다. ${process} · ${name}`)).toBeVisible()
    const created = row(page, name)
    await expect(created).toContainText('공정 실적의 소요 시간')
    // 가상 공정 실적이 있으므로 평균과 차이가 나온다(표준 1시간보다 훨씬 길다)
    await expect(created).toContainText('평균')
    await expect(created.locator('.ant-tag-red')).toBeVisible()
    await register()
    await expect(dialog(page).getByText('같은 이름의 조건이 이미 있습니다')).toBeVisible()
    await dialog(page).locator('.ant-modal-close').click()
    await expect(dialog(page)).toBeHidden()
    await row(page, name).getByRole('button', { name: '삭제' }).click()
    await page.locator('.ant-popconfirm button').filter({ hasText: '삭제' }).click()
    await expect(toast(page, `삭제했습니다. ${process} · ${name}`)).toBeVisible()
    await expect(row(page, name)).toHaveCount(0)
  })

  test('37 알림 설정 — 규칙 켜기·끄기, 내 알림과 모두 읽음', async ({ page }) => {
    await open(page, '/adm-03', '알림 설정')
    for (const name of ['납기 위험', '검사 불합격', '설비 수신 끊김', '클레임 등록', '출하가 막힌 건']) {
      await expect(row(page, name).first()).toBeVisible()
    }
    const toggle = page.getByRole('switch', { name: '설비 수신 끊김 사용' })
    await expect(toggle).toBeChecked()
    await toggle.click()
    await expect(toast(page, '저장했습니다. 설비 수신 끊김')).toBeVisible()
    await expect(toggle).not.toBeChecked()
    await toggle.click()
    await expect(toggle).toBeChecked()
    // 가상 데이터에 납기가 지난 건과 클레임이 있으므로 알림이 만들어져 있다
    const inbox = page.locator('.ant-card').filter({ hasText: '내 알림' }).last()
    await expect(inbox.locator('tr.ant-table-row').first()).toBeVisible()
    await expect(inbox.getByText('새 알림').first()).toBeVisible()
    await inbox.getByRole('button', { name: '모두 읽음' }).click()
    await expect(inbox).toContainText('읽지 않음 0건')
  })

  test('38 알림 및 추천 — 알림에서 Agent 질문으로 이어진다(보내지는 않는다)', async ({ page }) => {
    await open(page, '/agt-04', '알림 및 추천')
    const first = page.locator('tr.ant-table-row').first()
    await expect(first).toBeVisible()
    await expect(first.getByRole('link', { name: '관련 화면' })).toBeVisible()
    await first.getByRole('link', { name: 'Agent에게 설명 요청' }).click()
    await expect(page.getByRole('heading', { name: '통합 AI질의' })).toBeVisible()
    await expect(page.locator('textarea').first()).toHaveValue(/다음 알림을 설명해 줘/)
  })

  test('39 의사결정 지원 — 납기 위험 건과 근거', async ({ page }) => {
    await open(page, '/agt-03', '의사결정 지원')
    await expect(page.getByText('납기 지남').first()).toBeVisible()
    const first = page.locator('tr.ant-table-row').first()
    await expect(first).toBeVisible()
    await expect(first).toContainText(/지남|일/)
    // 위험 판단 규칙과 이 화면에 없는 것의 설명은 도움말 단추 뒤에 있다
    await page.locator('.ant-layout-content').getByRole('button', { name: '도움말' }).first().click()
    await expect(page.getByText('설비 셋업값 추천은 이 화면에 없습니다')).toBeVisible()
    await page.getByRole('heading', { name: '의사결정 지원' }).click()
    await page.getByLabel('납기 임박 일수').fill('30')
    await page.getByLabel('납기 임박 일수').press('Tab')
    await expect(page.getByText(/지금 30일/)).toBeVisible()
  })

  test('40 메뉴별 Agent 화면 — 입고·출하·생산/품질(도구 묶음과 예시 질문, OpenAI 호출 없음)', async ({ page }) => {
    for (const [path, title, tool] of [
      ['/inb-05', '입고 AI Agent', 'trace_material_lot'],
      ['/shp-05', '출하 AI Agent', 'trace_lot'],
      ['/agt-02', '생산/품질 분석', 'get_lead_time_kpis'],
    ]) {
      await open(page, path, title)
      // 도구의 영문 이름은 화면 글에 나오지 않는다(무엇을 찾아보는지만 적는다)
      const tools = page.locator('.ant-card').filter({ hasText: '이 화면에서 찾아볼 수 있는 것' }).first()
      await expect(tools.locator(`[data-tool="${tool}"]`)).toBeVisible()
      await expect(tools).not.toContainText(tool)
      await expect(page.getByRole('button', { name: '질문하기' })).toBeVisible()
      // 예시 질문을 누르면 입력 칸에 채워진다(보내지 않는다)
      const example = page.locator('.ant-card button.ant-btn-sm').first()
      await example.click()
      await expect(page.locator('textarea').first()).not.toHaveValue('')
    }
  })

  test('41 AI학습 데이터관리 — 종류별 현황과 내보내기(버전 기록)', async ({ page }) => {
    await open(page, '/hub-05', '학습용 자료 내보내기')
    for (const name of ['사람이 확정한 도면 값', '견적과 실제 원가의 짝', '도면 확인표 정답']) {
      await expect(row(page, name).first()).toBeVisible()
    }
    // 도면 확인표 정답은 자료 요청 표의 도면 확인 시트로 받는다(받기 전에는 0건)
    await expect(row(page, '도면 확인표 정답').first()).toContainText('정답이 있는 칸')
    // 가상 도면·견적 흐름이 확정한 도면 값이 있으므로 내보낼 수 있다
    const drawing = row(page, '사람이 확정한 도면 값').first()
    await expect(drawing).toContainText('확정·수정한 칸')
    const download = page.waitForEvent('download')
    await drawing.getByRole('button', { name: '내보내기' }).click()
    expect((await download).suggestedFilename()).toMatch(/^training_drawing_values_v1_\d{8}\.xlsx$/)
    const history = page.locator('.ant-card').filter({ hasText: '내보내기 기록' }).last()
    await expect(history.locator('tr.ant-table-row').first()).toContainText('v1')
    await expect(row(page, '사람이 확정한 도면 값').first()).toContainText('v1 ·')
  })

  test('42 ML분석·영향요인분석 — 규칙 원가 안내, 검증 지표, 도면별 예측과 기여 입력', async ({ page }) => {
    await open(page, '/qte-05', '견적 금액 예측')
    // 2026-12-23 PM 결정: 무엇으로 학습했는지는 화면에 표시하지 않는다. "학습 데이터" 줄까지 다 뜬 뒤에 본다
    await expect(page.getByText('규칙 원가를 대체하지 않습니다').first()).toBeVisible()
    await expect(page.getByText(/학습 데이터: /).first()).toBeVisible()
    await expectNoSyntheticWords(page)
    await expect(page.getByText('평균 오차율(검증)')).toBeVisible()
    await expect(page.getByText('±5% 안에 든 비율(검증)')).toBeVisible()
    const predicted = row(page, `VQD-${YEAR}-0001`).first()
    await expect(predicted).toBeVisible()
    await expect(predicted).toContainText('원')
    await open(page, '/qte-06', '금액에 영향을 준 항목')
    await expect(page.getByText('규칙 원가를 대체하지 않습니다').first()).toBeVisible()
    await expectNoSyntheticWords(page)
    const importance = page.locator('.ant-card').filter({ hasText: '입력별 비중(모델 전체)' }).first()
    await expect(importance.locator('tr.ant-table-row').first()).toContainText('%')
    const contributions = page.locator('.ant-card').filter({ hasText: '도면별 상위 기여 입력 5개' }).last()
    await expect(contributions.getByText('예측 원가(모델)')).toBeVisible()
    await expect(contributions.locator('tr.ant-table-row')).toHaveCount(5)
  })

  test('06 생산성 KPI 조회 — 기준·목표·현재값과 빠진 건수', async ({ page }) => {
    await open(page, '/kpi-01', '생산성 KPI 조회')
    // [가정] 표시는 화면에 늘 보이지 않고 도움말(물음표) 안에 있다
    await expect(page.locator('.ant-layout-content').getByText('[가정]')).toHaveCount(0)
    for (const name of ['제조 리드타임', '수주출하 리드타임', '납기 준수율']) {
      await expect(page.locator('.ant-card').filter({ hasText: name }).first()).toBeVisible()
    }
    const card = page.locator('.ant-card').filter({ hasText: '현재값(평균)' }).first()
    await expect(card).toContainText('기준')
    await expect(card).toContainText('목표')
    await expect(card).toContainText(/대상 \d+건 · 시각 누락 등으로 빠진 건 \d+건/)
    await expect(card).not.toContainText(/가상|synthetic/i)
    await expect(page.getByText('정의와 월별 값').first()).toBeVisible()
  })

  test('07 LOT추적관리 — 제품 LOT에서 클레임·검사·공정까지', async ({ page, watch }) => {
    watch.allow(404)
    await page.goto('/shp-02')
    await expect(page.getByRole('heading', { name: 'LOT추적관리' })).toBeVisible()
    // 찾기 전에도 빈 화면이 아니다: 최근 출하가 보인다
    await expect(page.getByText('최근 출하(눌러서 추적)')).toBeVisible()
    await expect(page.locator('tr.ant-table-row').first()).toBeVisible()
    await search(page, ctx.shipped.productLotNo)
    await row(page, ctx.shipped.productLotNo).click()
    await expect(page.getByText('제품 LOT 번호로 찾음')).toBeVisible()
    await expect(page.getByText(ctx.shipped.orderNo).first()).toBeVisible()
    await expect(page.locator('.ant-card').filter({ hasText: /클레임 \d+건/ }).first()).toContainText(ctx.shipped.claimNo)
    const processes = page.locator('.ant-card').filter({ hasText: '공정 실적' }).last()
    await expect(processes.locator('tr.ant-table-row')).toHaveCount(ctx.processCodes.length)
    const inspections = page.locator('.ant-card').filter({ hasText: '검사 기록' }).last()
    for (const type of ctx.requiredInspections) {
      await expect(inspections).toContainText(type.name)
    }
    // 수주번호의 일부만 넣어도 후보에서 골라 추적한다(출하 전인 건도 이렇게 찾는다)
    await search(page, ctx.shipped.orderNo.slice(2))
    await page.getByLabel('번호 후보').getByText(ctx.shipped.orderNo).first().click()
    await expect(page.locator('.ant-card').filter({ hasText: '공정 실적' }).last()).toBeVisible()
    await expect(page.getByText(ctx.shipped.productLotNo).first()).toBeVisible()
    await search(page, `NO-SUCH-${ctx.runId}`)
    await page.getByText('번호 그대로 조회').click()
    await expect(page.getByText('일치하는 것이 없습니다').first()).toBeVisible()
  })

  test('10 생산현황 분석 — 상태별 건수와 공정별 재공', async ({ page }) => {
    await open(page, '/dsh-01', '생산현황 분석')
    await expect(page.getByText(/제작 건 \d+건 \(기준일/)).toBeVisible()
    const wip = page.locator('.ant-card').filter({ hasText: '공정별 재공' })
    await expect(wip.locator('tr.ant-table-row')).toHaveCount(ctx.processCodes.length)
    await expect(wip).toContainText('공정 사이에서 기다리는 건')
    await expect(page.locator('.ant-card').filter({ hasText: '진행 중인 제작 건' }).last()).toContainText('지금 공정')
  })

  test('11 품질현황 분석 — 검사 종류별 불량률', async ({ page }) => {
    await open(page, '/dsh-02', '품질현황 분석')
    const table = page.locator('.ant-card').filter({ hasText: '검사 종류별' })
    for (const type of ctx.requiredInspections) {
      await expect(table).toContainText(`${type.name} (출하 필수)`)
    }
    await expect(table).toContainText(ctx.lotInspection.name)
    await expect(page.getByText('출하가 막혀 있는 제작 건')).toBeVisible()
    await expect(page.getByText('최근 불합격(10건까지)')).toBeVisible()
  })

  test('12 출하현황 분석 — 납기 준수와 미출하 건', async ({ page }) => {
    await open(page, '/dsh-04', '출하현황 분석')
    await expect(page.getByText('납기 준수율').first()).toBeVisible()
    await expect(page.getByText(/아직 출하하지 않은 제작 건 \d+건/)).toBeVisible()
    await expect(page.getByText('납기 7일 이내')).toBeVisible()
    await expect(page.getByText('월별 출하(출하 완료일 기준)')).toBeVisible()
  })

  test('13 품질 KPI 조회 — 계산식과 자료 없음 안내', async ({ page }) => {
    await open(page, '/kpi-02', '품질 KPI 조회')
    const table = page.locator('.ant-card').filter({ hasText: '품질 KPI' }).first()
    // 검사 종류마다 불량률·첫 검사 합격률 두 줄, 그리고 클레임 발생률 한 줄
    const kinds = ['입고검사', '수압 Test', '기밀 Test', '진공 Test', '출하검사']
    await expect(table.locator('tr.ant-table-row')).toHaveCount(kinds.length * 2 + 1)
    for (const kind of kinds) {
      await expect(table).toContainText(`${kind} 불량률`)
      await expect(table).toContainText(`${kind} 첫 검사 합격률`)
    }
    await expect(table).toContainText('클레임 발생률')
    await expect(table).toContainText(/\d+ ÷ \d+/)
    await expect(page.getByText('공정별 불량 유형은 계산하지 않습니다')).toBeVisible()
  })

  test('14 KPI 관리 — 목표값 설정이 품질 KPI에 반영되고 이력이 남는다', async ({ page, watch }) => {
    watch.allow(422)
    await page.goto('/kpi-03')
    await expect(page.getByRole('heading', { name: 'KPI 관리' })).toBeVisible()
    await expect(row(page, '제조 리드타임')).toContainText('시간')
    const claimRow = row(page, '클레임 발생률')
    await claimRow.getByRole('button', { name: '설정' }).click()
    await fill(dialog(page), '목표값(%)', '101')
    await save(page)
    await expect(dialog(page).getByText('100을 넘을 수 없습니다')).toBeVisible()
    await fill(dialog(page), '목표값(%)', '2')
    await fill(dialog(page), '메모', `자동 테스트 ${ctx.runId}`)
    await save(page)
    await expect(toast(page, '저장했습니다. 클레임 발생률')).toBeVisible()
    await expect(row(page, '클레임 발생률')).toContainText('2%')
    await row(page, '클레임 발생률').getByRole('button', { name: '이력' }).click()
    await expect(dialog(page)).toContainText(`자동 테스트 ${ctx.runId}`)
    await page.keyboard.press('Escape')
    await page.goto('/kpi-02')
    await expect(row(page, '클레임 발생률')).toContainText('2%')
    // 다음 실행과 다른 화면에 남지 않게 "정하지 않음"으로 되돌린다(이력에는 남는다)
    await page.goto('/kpi-03')
    await row(page, '클레임 발생률').getByRole('button', { name: '설정' }).click()
    await fill(dialog(page), '목표값(%)', '')
    await save(page)
    await expect(toast(page, '저장했습니다. 클레임 발생률')).toBeVisible()
  })

  test('15 공급처 품질분석 — 공급처 표와 납품 이력', async ({ page }) => {
    await open(page, '/inb-04', '공급처 품질분석')
    await expect(page.getByText('전체 불합격률')).toBeVisible()
    const supplier = row(page, ctx.supplierName)
    await expect(supplier).toBeVisible()
    await supplier.click()
    const history = page.locator('.ant-card').filter({ hasText: '납품 이력' }).last()
    await expect(history).toContainText(ctx.supplierName)
    await expect(history.locator('tr.ant-table-row').first()).toBeVisible()
    await expect(page.getByText('단가')).toHaveCount(0)
  })

  test('16 공정이력조회 — 수주번호·작업지시번호·제품 LOT으로 찾기', async ({ page, watch }) => {
    watch.allow(404)
    await page.goto('/prc-04')
    await expect(page.getByRole('heading', { name: '공정이력조회' })).toBeVisible()
    // 찾기 전에도 빈 화면이 아니다: 최근 건이 보인다
    await expect(page.getByLabel('최근 건').locator('tr.ant-table-row').first()).toBeVisible()
    await search(page, ctx.shipped.orderNo)
    await expect(page.getByText('수주번호로 찾음 · 제작 건 1건')).toBeVisible()
    const card = page.locator('.ant-card').filter({ hasText: ctx.shipped.orderNo }).first()
    await expect(card.locator('tr.ant-table-row')).toHaveCount(ctx.processCodes.length)
    await expect(card).toContainText(/클레임 \d+건/)
    await expect(card).toContainText('앞 공정 뒤 대기')
    await search(page, ctx.shipped.workOrderNo)
    await expect(page.getByText('작업지시번호로 찾음')).toBeVisible()
    await search(page, ctx.shipped.productLotNo)
    await expect(page.getByText('제품 LOT 번호로 찾음')).toBeVisible()
    // 번호의 일부만 넣으면 후보가 나오고, 누르면 그 번호로 조회한다
    await search(page, ctx.shipped.orderNo.slice(2))
    const candidates = page.getByLabel('번호 후보')
    await expect(candidates).toContainText('정확히 같은 번호는 없습니다')
    await candidates.locator('tr.ant-table-row').filter({ hasText: ctx.shipped.orderNo }).filter({ hasText: '수주번호' }).first().click()
    await expect(page.getByText('수주번호로 찾음 · 제작 건 1건')).toBeVisible()
    await search(page, `없는번호-${ctx.runId}`)
    await expect(page.getByLabel('번호 후보').getByText('일치하는 번호가 없습니다')).toBeVisible()
  })

  test('17 공정데이터 분석 — 공정별 소요 시간', async ({ page }) => {
    await open(page, '/prc-05', '공정데이터 분석')
    await expect(page.locator('tr.ant-table-row')).toHaveCount(ctx.processCodes.length)
    await expect(page.getByText('평균 소요 시간이 가장 긴 공정', { exact: true })).toBeVisible()
    await expect(page.getByText('가장 긺')).toBeVisible()
    await expect(page.locator('tr.ant-table-row').first()).toContainText('시간')
  })

  test('18 데이터 다운로드 — 엑셀 내려받기(관리자, 금액 열 포함)', async ({ page }) => {
    await open(page, '/hub-04', '데이터 다운로드')
    await expect(page.locator('tr.ant-table-row')).toHaveCount(7)
    const lots = row(page, '입고(원자재 LOT)')
    await expect(lots).toContainText('포함')
    const download = page.waitForEvent('download')
    await lots.getByRole('button', { name: '엑셀 내려받기' }).click()
    expect((await download).suggestedFilename()).toBe('data_material_lots.xlsx')
    await expect(toast(page, '내려받았습니다. 입고(원자재 LOT)')).toBeVisible()
  })

  test('19 데이터시각화 — 리드타임 KPI 요약', async ({ page }) => {
    await page.goto('/hub-03')
    const section = page.locator('.ant-card').filter({ hasText: '5. 리드타임 KPI' }).first()
    await expect(section).toContainText('제조 리드타임')
    // 2026-12-23 PM 결정: 데이터 종류를 알리는 줄은 화면에 없다
    await expect(page.getByText('데이터 환경:')).toHaveCount(0)
    await expect(section).toContainText('수주출하 리드타임')
    await expect(section.getByRole('link', { name: 'KPI 화면에서 자세히' })).toBeVisible()
    await expect(page.getByText('1. 수주')).toBeVisible()
  })

  test('45 자료 요청 표 가져오기 — 미리보기·확정, 견적 이력 고치기, 시스템 계산 vs 최종 견적', async ({ page }) => {
    // 가상 값으로 채운 표(simulator.request_table). 실제 회사 값이 아니다
    await page.goto('/hub-01')
    await page.getByRole('tab', { name: '자료 요청 표 가져오기' }).click()
    const card = page.locator('.ant-card').filter({ hasText: '채운 표 선택' }).first()
    await expect(card).toBeVisible()
    // 2026-12-23 PM 결정: 출처 선택 칸은 없다(환경의 값이 그대로 간다)
    await expect(card.locator('.ant-select')).toHaveCount(0)
    const inputs = card.locator('input[type="file"]')
    await inputs.nth(0).setInputFiles(join(FIXTURES, 'request', '자료요청_표_채운것.xlsx'))
    await inputs.nth(1).setInputFiles(join(FIXTURES, 'request', '자료요청_표_보낸것.xlsx'))
    await card.getByRole('button', { name: '업로드·검증' }).click()
    await expect(toast(page, /업로드했습니다/)).toBeVisible()
    const detail = page.locator('.ant-card').filter({ hasText: '검증 결과' }).first()
    await expect(detail).toContainText('대조함')
    for (const sheet of ['① 견적-도면 짝', '② 자재 구매 단가', '③ 제작 작업량', '④ 옵션·제어반 가격', '⑤ 실제 원가', '⑥ 도면 20개 확인']) {
      await expect(row(detail, sheet).first()).toBeVisible()
    }
    // 답이 없는 줄은 "동일"로 남고, 품목에 이어지지 않은 단가에는 경고가 붙는다
    await expect(row(detail, '② 자재 구매 단가').first()).toContainText('2')
    await detail.locator('thead .ant-checkbox-input').first().check()
    await detail.getByRole('button', { name: '선택 시트 확정' }).click()
    await page.locator('.ant-popconfirm:visible, .ant-popover:visible').getByRole('button').last().click()
    await expect(toast(page, /선택한 시트를 확정했습니다/)).toBeVisible()
    await expect(detail).toContainText('완료')

    // 견적 이력: 가져온 견적에 도면·최종·수주·실제 원가가 붙어 있다
    await open(page, '/qte-05', '견적 금액 예측')
    await page.getByRole('tab', { name: '견적 이력' }).click()
    const first = row(page, 'VQ-R-01').first()
    await expect(first).toContainText('최종')
    await expect(first).toContainText('시스템에 있음')
    await expect(first).toContainText('23,000,000원')
    // 고치기: 2번 견적을 수주로 바꾸고 실제 원가 세 칸을 적는다. 합계만 있던 건이라 합계 칸에 값이 남아 있지만
    // 세 칸을 모두 적으면 합계는 그 합(6,000,000원)으로 저장된다
    const second = row(page, 'VQ-R-02').first()
    await expect(second).toContainText('35,000,000원')
    await second.getByRole('button', { name: '고치기' }).click()
    await choose(page, dialog(page), '수주했습니까', '예')
    await fill(dialog(page), '자재비(원)', '1000000')
    await fill(dialog(page), '외주비(원)', '2000000')
    await fill(dialog(page), '인건비(원)', '3000000')
    await dialog(page).locator('.ant-modal-footer button').last().click()
    await expect(toast(page, /VQ-R-02 견적 이력을 저장했습니다/)).toBeVisible()
    await expect(row(page, 'VQ-R-02').first()).toContainText('수주')
    await expect(row(page, 'VQ-R-02').first()).toContainText('6,000,000원')

    // 시스템 계산 vs 최종 견적: 최종·수주 표시가 있는 건만. 데이터 종류 표시는 없다(2026-12-23 PM 결정)
    await page.getByRole('tab', { name: '시스템 계산 vs 최종 견적' }).click()
    await expect(page.getByText('평균 오차율', { exact: true })).toBeVisible()
    await expectNoSyntheticWords(page)
    await expect(page.getByText('±10% 안에 든 비율')).toBeVisible()
    // 앞의 탭(견적 이력)의 표가 DOM에 남아 있으므로 지금 보이는 탭 안에서만 찾는다
    const accuracy = page.getByRole('tabpanel', { name: '시스템 계산 vs 최종 견적' })
    await expect(row(accuracy, 'VQ-R-01').first()).toContainText('비교함')
    await expect(row(accuracy, 'VQ-R-01').first()).toContainText('%')
    await expect(row(accuracy, 'VQ-R-02').first()).toContainText('비교함')

    // 작업량 기준 탭: 건별 작업량이 "쓰지 않음" 후보 줄로 들어와 있다
    await page.goto('/qte-03?view=rule')
    await page.getByRole('tab', { name: '작업량 기준' }).click()
    await expect(row(page, '연마').first()).toContainText('쓰지 않음')
  })

  test('22 수주 업로드·확정·조회 (기존 화면)', async ({ page }) => {
    await page.goto('/hub-01')
    const card = page.locator('.ant-card').filter({ hasText: '수주 엑셀 업로드' }).first()
    await expect(card).toBeVisible()
    // 2026-12-23 PM 결정: 출처 선택 칸은 없다(환경의 값이 그대로 간다)
    await expect(card.locator('.ant-select')).toHaveCount(0)
    await card.locator('input[type="file"]').setInputFiles(join(FIXTURES, 'b', '01_normal.xlsx'))
    await card.getByRole('button', { name: /업로드/ }).last().click()
    const uploaded = toast(page, /업로드했습니다/)
    await expect(uploaded).toBeVisible()
    const batchId = /배치 #(\d+)/.exec((await uploaded.textContent()) ?? '')?.[1] ?? ''
    expect(batchId).not.toBe('')
    await page.getByRole('button', { name: '확정', exact: true }).first().click()
    await page.locator('.ant-popconfirm:visible, .ant-popover:visible').getByRole('button').last().click()
    await expect(toast(page, /확정했습니다/)).toBeVisible()
    await page.goto('/hub-02')
    // 기본 화면은 "지금 처리할 것"이다(끝난 것은 접혀 있다). 한 줄을 누르면 그 건의 서류가 옆에 열린다
    const board = page.getByLabel('지금 처리할 것', { exact: true })
    await expect(board.locator('tr.ant-table-row').first()).toBeVisible()
    await expect(board.getByText(/끝난 것 \d+건\(접어 둠\)/)).toBeVisible()
    await board.locator('tr.ant-table-row').first().click()
    await expect(page.locator('.ant-drawer').getByLabel('이 건의 서류')).toContainText('다음 할 일')
    await page.locator('.ant-drawer-close').click()
    await page.screenshot({ path: join(OUT, '22-board.png'), fullPage: true })
    // 수주 줄 전체와 검색은 한 번 더 들어가면 나온다
    await page.getByText('전체 목록·검색(수주 줄 전체)').click()
    // 수주가 많으면 첫 쪽에 없을 수 있으므로 방금 올린 배치 번호로 거른다
    const batchFilter = page.getByPlaceholder('업로드 배치 번호')
    await batchFilter.fill(batchId)
    await batchFilter.press('Tab')
    await expect(page.getByText(ctx.prefixB).first()).toBeVisible()
  })

  test('43 Agent 문서 — 등록·목록·내용 보기, 색인을 못 하면 "색인 대기"', async ({ page, watch }) => {
    await page.goto('/hub-01')
    await page.getByRole('tab', { name: 'Agent 문서' }).click()
    await expect(page.getByRole('heading', { name: 'Agent 문서' })).toBeVisible()
    await expectNoSyntheticWords(page)
    // 이 스택은 임베딩 모델을 비워 두었으므로(OpenAI 호출 없음) 색인을 만들 수 없다는 안내가 보인다
    await expect(page.getByText('지금은 색인을 만들 수 없습니다')).toBeVisible()
    const card = page.locator('.ant-card').filter({ hasText: '문서 등록' }).first()
    const docNo = `E2E-${ctx.runId}`
    const body = '# 자동 테스트 문서\n\n> 자동 테스트가 올린 문서입니다.\n\n## 1. 기준\n\n시험 압력은 설계 압력의 1.5배로 한다.\n'
    // 글 문서가 아닌 파일은 화면에서 막는다
    await card.locator('input[type="file"]').setInputFiles({ name: 'a.pdf', mimeType: 'application/pdf', buffer: Buffer.from('%PDF-') })
    await expect(card.getByText('.txt 또는 .md 파일만 올릴 수 있습니다.')).toBeVisible()
    await fill(card, '문서번호', docNo)
    await choose(page, card, '문서 종류', '검사기준서')
    await fill(card, '제목', '자동 테스트 문서')
    await fill(card, '개정 번호', '1')
    const file = { name: 'e2e.md', mimeType: 'text/markdown', buffer: Buffer.from(body, 'utf-8') }
    await card.locator('input[type="file"]').setInputFiles(file)
    await card.getByRole('button', { name: '등록' }).click()
    await expect(toast(page, /등록했습니다.*색인은 대기 중/)).toBeVisible()
    const line = row(page, docNo)
    await expect(line).toContainText('최근 개정')
    await expect(line).toContainText('색인 대기 0/2')
    // 같은 문서번호·개정 번호를 다시 올리면 거부된다
    watch.allow(409)
    await fill(card, '문서번호', docNo)
    await choose(page, card, '문서 종류', '검사기준서')
    await fill(card, '제목', '자동 테스트 문서')
    await fill(card, '개정 번호', '1')
    await card.locator('input[type="file"]').setInputFiles(file)
    await card.getByRole('button', { name: '등록' }).click()
    await expect(card.getByText(/같은 문서번호·개정 번호가 이미 있습니다/)).toBeVisible()
    await line.getByRole('button', { name: '내용 보기' }).click()
    const drawer = page.locator('.ant-drawer:visible')
    await expect(drawer).toContainText('자동 테스트 문서 › 1. 기준')
    await expect(drawer).toContainText('1.5배')
  })

  test('23 사용자 관리(로그인 잠금 해제)·로그 관리·코드관리', async ({ page, playwright, baseURL }) => {
    // 이번 실행 전용 계정을 만들고, 로그인하지 않은 다른 접속에서 틀린 비밀번호로 5번 두드려 잠근다
    const lockedId = `lock${ctx.runId}`
    const created = await page.request.post('/api/admin/users', {
      headers: { 'X-CSRF-Protection': '1' },
      data: { login_id: lockedId, display_name: '잠금 확인용', role: 'viewer', password: `Lock-Check-${ctx.runId}-pw` },
    })
    expect(created.ok()).toBeTruthy()
    const visitor = await playwright.request.newContext({
      baseURL,
      ignoreHTTPSErrors: process.env.E2E_IGNORE_HTTPS_ERRORS === 'true',
    })
    for (let n = 0; n < 5; n += 1) {
      const failed = await visitor.post('/api/auth/login', {
        headers: { 'X-CSRF-Protection': '1' },
        data: { login_id: lockedId, password: 'Wrong-Passphrase-000' },
      })
      expect(failed.status()).toBe(401)
    }
    await visitor.dispose()

    await page.goto('/adm-01')
    await expect(page.getByText('사용자 관리').first()).toBeVisible()
    // 점검용 계정의 아이디는 화면에 나오지 않는다(이름과 "점검용 계정"으로 보인다)
    await expect(row(page, '테스트 관리자')).toContainText('점검용 계정')
    await expect(page.locator('body')).not.toContainText('e2e_')
    await expect(row(page, '테스트 관리자').getByRole('button', { name: '잠금 해제' })).toHaveCount(0)
    await expect(page.getByRole('button', { name: '사용자 추가' })).toBeVisible()
    await expect(row(page, lockedId)).toContainText('로그인 잠김')
    await row(page, lockedId).getByRole('button', { name: '잠금 해제' }).click()
    await expect(toast(page, /로그인 잠금을 풀었습니다/)).toBeVisible()
    await expect(row(page, lockedId)).not.toContainText('로그인 잠김')
    await expect(row(page, lockedId).getByRole('button', { name: '잠금 해제' })).toHaveCount(0)
    await page.goto('/mst-03')
    await expect(page.locator('tr.ant-table-row').first()).toBeVisible()
  })

  test('24 AI Agent 화면 열림 (OpenAI 호출 없음)', async ({ page }) => {
    await page.goto('/agt-01')
    await expect(page.locator('.ant-layout-content, main').first()).toContainText(/Agent|질문/)
    await page.goto('/agt-05')
    await expect(page.locator('.ant-layout-content, main').first()).toContainText(/질문|이력/)
  })

  test('25 설비상태·공정 데이터 모니터링 (기존 화면)', async ({ page }) => {
    await page.goto('/dsh-03')
    await expect(page.locator('.ant-layout-content, main').first()).toContainText(/설비/)
    await page.goto('/prc-02')
    // 제목은 이 회사의 메뉴 이름이다
    await expect(page.getByRole('heading', { name: '설비 수집 값' })).toBeVisible()
  })

  test('26 도면·BOM·원가 화면 열림 (기존 화면)', async ({ page }) => {
    await page.goto('/qte-01')
    await expect(page.getByText('도면 업로드').first()).toBeVisible()
    await expect(page.getByText('도면 목록').first()).toBeVisible()
    await page.goto('/qte-02')
    await expect(page.getByText('검토할 도면을 고르세요').first()).toBeVisible()
    await page.goto('/qte-04')
    await expect(page.getByText('도면을 고르세요').first()).toBeVisible()
    await page.goto('/qte-03?view=rule')
    await expect(page.getByText('도면을 고르세요').first()).toBeVisible()
  })

  test('44 PDF 도면 업로드 — 형식 확인과 목록 표시', async ({ page, watch }) => {
    await page.goto('/qte-01')
    const card = page.locator('.ant-card').filter({ hasText: '도면 업로드' }).first()
    await expect(card).toContainText('.pdf')
    // 내용이 PDF가 아닌 파일은 거부된다
    watch.allow(400)
    // 2026-12-23 PM 결정: 출처 선택 칸은 없다(환경의 값이 그대로 간다)
    await expect(card.locator('.ant-select')).toHaveCount(0)
    await card.locator('input[type="file"]').setInputFiles({ name: 'fake.pdf', mimeType: 'application/pdf', buffer: Buffer.from('not a pdf') })
    await card.getByRole('button', { name: /업로드/ }).last().click()
    await expect(page.getByText(/형식이 아니거나 확장자와 다릅니다/).first()).toBeVisible()
    // 가상 PDF 도면은 올라가고 목록에 PDF로 보인다(이 스택에는 도면 처리기가 없어 "대기"로 남는다)
    await card.locator('input[type="file"]').setInputFiles(join(FIXTURES, 'cad', 'VD-0003_vessel.pdf'))
    await card.getByRole('button', { name: /업로드/ }).last().click()
    const uploaded = row(page, 'VD-0003_vessel.pdf')
    await expect(uploaded).toBeVisible()
    await expect(uploaded).toContainText('PDF')
  })

  test('29 도면·견적 흐름 — 도면 목록에서 Feature·BOM·원가·견적서까지', async ({ page }) => {
    await page.goto('/qte-01')
    await expect(page.getByText('도면 목록').first()).toBeVisible()
    const drawing = row(page, `${FLOW.drawingNo}_vessel.dxf`)
    await expect(drawing).toBeVisible()
    await drawing.click()
    await expect(page).toHaveURL(/\/qte-02\?file=\d+/)
    const fileId = new URL(page.url()).searchParams.get('file')
    await expect(page.getByText('Feature 검토·수정')).toBeVisible()
    await expect(page.getByText('미리보기', { exact: true })).toBeVisible()
    // 규칙 값과 Vision 값을 나란히 보여 주는 열. 이 스택은 Vision을 부르지 않으므로 규칙 값만 있다
    await expect(page.getByRole('columnheader', { name: '규칙 값 / Vision 값' })).toBeVisible()
    await expect(page.getByText('Vision 없음').first()).toBeVisible()
    await expect(page.getByText('분류 안 됨')).toBeVisible()
    await expect(page.getByText(/부르지 않음: Vision이 꺼져 있습니다/)).toBeVisible()
    await expect(page.getByText('BOM 필수').first()).toBeVisible()
    await expect(page.locator('.ant-tag').filter({ hasText: /^확정$/ }).first()).toBeVisible()
    await expect(page.getByText(FLOW.drawingNo).first()).toBeVisible()
    // 키가 없는 서버에서는 Autodesk 비교 탭이 없다(키를 넣으면 나타난다)
    await expect(page.getByRole('tab').first()).toBeVisible()
    await expect(page.locator('body')).not.toContainText('Autodesk')
    await page.goto(`/qte-04?file=${fileId}`)
    await expect(page.getByRole('heading', { name: '자재 목록(BOM) 만들기' })).toBeVisible()
    await expect(page.getByText(/BOM #\d+ · /).first()).toBeVisible()
    await expect(page.locator('tr.ant-table-row').first()).toBeVisible()
    await page.goto(`/qte-03?file=${fileId}`)
    await expect(page.getByRole('heading', { name: '견적서 작성' })).toBeVisible()
    await expect(page.getByRole('tab', { name: '규칙 원가·기준' })).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByText(/규칙 원가 · 단가 기준일/).first()).toBeVisible()
    await expectNoSyntheticWords(page)
    // 견적 구조(QTE-03): 운반·설치, 일반관리비·기업이윤 줄과 견적별 입력. 값을 바꿔 다시 계산한다
    const inputs = page.locator('.ant-card').filter({ hasText: '견적별 입력' }).last()
    await expect(inputs.getByLabel('곱하는 바탕')).toBeVisible()
    await expect(page.getByRole('cell', { name: '운반·설치', exact: true }).first()).toBeVisible()
    await expect(page.getByRole('cell', { name: '관리비', exact: true })).toBeVisible()
    await inputs.getByLabel('운반·설치(원)').fill('700000')
    await inputs.getByRole('button', { name: '다시 계산' }).click()
    await expect(page.getByText('원가를 다시 계산했습니다.')).toBeVisible()
    await expect(page.getByRole('cell', { name: '700,000', exact: true })).toBeVisible()
    // 가상 견적 흐름이 고른 제어반 줄이 다시 계산한 뒤에도 남아 있다
    await expect(page.getByRole('cell', { name: '제어반', exact: true }).first()).toBeVisible()
    // 옵션·제어반 가격 탭: 가상 가격 기준이 보이고, 새 기준을 추가할 수 있다
    await page.getByRole('tab', { name: '옵션·제어반 가격' }).click()
    await expect(row(page, 'VO-CP-STD')).toContainText('제어반(기본)')
    await expectNoSyntheticWords(page)
    await page.getByRole('button', { name: '가격 기준 추가' }).click()
    const dialog = page.getByRole('dialog')
    const code = `E2E-OPT-${Date.now() % 100000}`
    await dialog.getByLabel('코드').fill(code)
    await dialog.getByLabel('이름').fill('화면 테스트 옵션')
    await dialog.getByLabel('금액(원)').fill('123000')
    await dialog.getByRole('button', { name: '저장' }).click()
    await expect(row(page, code)).toContainText('123,000원')
    // 작업량 기준 탭: 가상 기준이 보이고, 원가 계산에는 제작 줄(인원 × 일수)이 있다
    await page.getByRole('tab', { name: '작업량 기준' }).click()
    await expect(page.getByText('용접·조립 (VW-WELD)').first()).toBeVisible()
    await expectNoSyntheticWords(page)
    await page.getByRole('tab', { name: '원가 계산' }).click()
    await expect(page.getByRole('cell', { name: '제작', exact: true }).first()).toBeVisible()
    await expect(page.getByText(/제작 · 용접·조립 · 2명 × \d+(\.\d+)?일/)).toBeVisible()
    const quote = page.locator('.ant-card').filter({ hasText: '견적서' }).last()
    await expect(quote).toContainText(/QT-\d{8}-\d{5}/)
    await expect(quote).toContainText('금액(원)')
    // 견적서 양식(견적 구조): 본체와 그 안의 항목, 운반·설치, 관리비·이윤이 나뉘어 보인다
    await expect(quote).toContainText('금액 구성(1대 기준)')
    for (const label of ['본체', '원재료비', '제작비', '제어반', '운반·설치', '일반관리비 10%', '기업이윤 5%', '합계(1대)']) {
      await expect(quote.getByRole('cell', { name: label, exact: true }).first()).toBeVisible()
    }
  })

  test('29b 견적 작성 — 추정·없음 표시, 값 넣기, 추정 한꺼번에 확인, 확정, 새 판', async ({ page }) => {
    // 가상 견적 흐름의 첫 도면 BOM에서 시작한다
    await estimateFlow(page, `${FLOW.drawingNo}_vessel.dxf`, '29b')
    // 이 회사 견적서의 순서: 합계 표(본체 → 운반·설치 → 관리비 → 이윤 → 합계)가 앞, 명세가 뒤
    const summary = page.getByLabel('합계 표')
    for (const label of ['원재료비', '제작비', '제어반', '본체 계', '운반·설치', '일반관리비', '기업이윤', '합계(부가세 별도)']) {
      await expect(summary.getByRole('cell', { name: label, exact: true })).toBeVisible()
    }
    await expect(page.locator('.ant-card-head-title').filter({ hasText: /^제작비$/ })).toBeVisible()
    await expect(page.getByAltText(/도면 미리보기/).first()).toBeVisible()
  })

  test('30 견적까지 추적 — LOT추적·공정이력에서 도면·견적서로', async ({ page }) => {
    await page.goto('/shp-02')
    await search(page, FLOW.orderNo)
    await row(page, FLOW.orderNo).click()
    const header = page.locator('.ant-card').filter({ hasText: '출하와 제작 건' }).first()
    await expect(header).toContainText(FLOW.drawingNo)
    await expect(header).toContainText(/QT-\d{8}-\d{5}/)
    await expect(header).toContainText(/\d+(\.\d+)?원/)
    await expect(header.getByRole('link', { name: '도면 보기' })).toBeVisible()
    await header.getByRole('link', { name: '견적 원가 보기' }).click()
    await expect(page).toHaveURL(/\/qte-03\?file=\d+/)
    await expect(page.getByRole('heading', { name: '견적서 작성' })).toBeVisible()
    await expect(page.getByRole('tab', { name: '규칙 원가·기준' })).toHaveAttribute('aria-selected', 'true')
    await page.goto('/prc-04')
    await search(page, FLOW.orderNo)
    const card = page.locator('.ant-card').filter({ hasText: FLOW.orderNo }).first()
    await expect(card).toContainText(`도면 ${FLOW.drawingNo} (시스템에 있음)`)
    await expect(card).toContainText(/견적 QT-\d{8}-\d{5} \(시스템에 있음\)/)
  })

  test('46 첫 화면(관리자) — 역할의 할 일 묶음과 지금 처리할 것', async ({ page }) => {
    await homeScreen(page, 'home-admin', ['확인 필요한 견적', '만들 작업지시', '납기 지남', '진행 중', '오늘 입고', '오늘 나갈 것'])
    // 왼쪽 위: 회사 문양과 회사 이름만 있다. 탭 제목은 회사 이름(ADM-01)
    await expect(page).toHaveTitle('경동글로벌텍')
    const brand = page.getByRole('banner').getByTestId('company-brand')
    await expect(brand).toHaveText('경동글로벌텍')
    await expect(brand.getByTestId('company-logo')).toBeVisible()
    // 휴대폰 폭에서도 문양과 이름이 그대로이고 화면이 옆으로 넘치지 않는다
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(page.getByRole('button', { name: '메뉴 열기' })).toBeVisible()
    await expect(brand).toHaveText('경동글로벌텍')
    expect(await page.evaluate('document.documentElement.scrollWidth - document.documentElement.clientWidth')).toBe(0)
    await page.setViewportSize({ width: 1440, height: 900 })
    // 한 건은 한 묶음에만 나온다: 납기 지남·납기 임박·진행 중의 줄(번호)이 겹치지 않는다
    const shown: string[] = []
    for (const label of ['납기 지남', '진행 중']) {
      shown.push(...(await page.getByLabel(label, { exact: true }).locator('.ant-typography').allInnerTexts()).filter((t) => /^V?SO-|^[A-Z]+-\d/.test(t)))
    }
    shown.push(...(await page.locator('[aria-label^="납기 임박"] .ant-typography').allInnerTexts()).filter((t) => /^V?SO-|^[A-Z]+-\d/.test(t)))
    expect(new Set(shown).size).toBe(shown.length)
    // 확인 필요한 견적의 줄에서 바로 그 견적으로 간다
    await page.getByLabel('확인 필요한 견적', { exact: true }).getByRole('button', { name: '확인하기' }).first().click()
    await expect(page).toHaveURL(/\/qte-03\?estimate=\d+/)
    await expect(page.getByLabel('견적 상태')).toBeVisible()
  })

  test('27 없는 주소', async ({ page }) => {
    // 45개 기능 모두 화면이 생겨 "준비 중" 화면은 더 없다. 없는 주소만 확인한다.
    await page.goto('/no-such-page')
    await expect(page.getByText('페이지를 찾을 수 없습니다.')).toBeVisible()
  })
})

// 03은 08(검사 합격 등록)보다 먼저 돌아야 "검사 미합격 → 출하 거부"를 볼 수 있다(선언 순서 = 실행 순서).
// 견적 담당 계정으로 견적을 직접 확정한다(29d가 이 견적으로 작업지시를 만든다)
test.describe('영업·견적 역할', () => {
  test.use({ storageState: stateOf('estimator') })

  test('29c 끝까지 가는 한 건(앞) — 도면 BOM에서 견적을 확정하면 다음 할 일이 보인다 (QTE-03)', async ({ page, watch }) => {
    watch.allow(409) // 29b가 같은 도면으로 견적을 이미 만들었다: 서버가 먼저 묻고, 하나 더 만든다
    await confirmEstimate(page, `${FLOW.drawingNo}_vessel.dxf`, CASE_TITLE, '29c', true)
    // 견적 담당은 금액을 본다
    await expect(page.getByLabel('합계 요약')).toContainText(/[\d,]+\s*원/)
  })

  test('46b 첫 화면(영업·견적) — 견적 묶음만, 작업지시·실적·출하 단추와 처리할 것 표가 없다 (HUB-02)', async ({ page }) => {
    await homeScreen(page, 'home-estimator', ['확인 필요한 견적', '최근 확정'], false)
    for (const section of ['만들 작업지시', '진행 중', '오늘 들어올 것', '오늘 나갈 것']) {
      await expect(page.getByLabel(section, { exact: true })).toHaveCount(0)
    }
    for (const name of ['작업지시 만들기', '공정 실적 넣기', '입고 등록', '출하 처리']) {
      await expect(page.locator('.ant-layout-content').getByRole('button', { name, exact: true })).toHaveCount(0)
    }
  })

  test('21c 역할 확인(영업·견적) — 단가는 보이고, 입고·출하·검사·제작 건 등록 단추는 없다', async ({ page }) => {
    await open(page, '/inb-01', '입고관리')
    await expect(page.getByRole('columnheader', { name: /단가/ }).first()).toBeVisible()
    const checks: [string, string, string[]][] = [
      ['/inb-01', '입고관리', ['입고 등록', '수정']],
      ['/shp-01', '출하관리', ['출하 등록', '수정', '출하 완료']],
      ['/shp-03', '검사결과관리', ['검사 결과 등록']],
      ['/shp-04', '클레임분석', ['클레임 등록', '수정']],
      ['/prc-01', '공정실적관리', ['제작 건 등록', '작업지시 만들기']],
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

test.describe('입고·출하 역할(검사 전)', () => {
  test.use({ storageState: stateOf('logistics') })

  test('03 출하관리 — 검사 미합격 건은 출하 완료 거부, 예정 등록은 된다', async ({ page, watch }) => {
    watch.allow(409)
    await open(page, '/shp-01', '출하관리')
    // 출하 조건 설명은 도움말 단추 뒤에 있다
    await page.locator('.ant-layout-content').getByRole('button', { name: '도움말' }).first().click()
    await expect(page.getByText('[가정] 출하 완료는')).toBeVisible()
    await page.keyboard.press('Escape')
    await page.getByRole('heading', { name: '출하관리' }).click()
    await page.getByRole('button', { name: '출하 등록' }).click()
    await choose(page, dialog(page), '제작 건(수주번호)', ctx.open.orderNo)
    await setDate(dialog(page), '출하 완료 시각', kst(0.1))
    await save(page)
    await expect(dialog(page).getByText('출하에 필요한 검사에 합격하지 않았습니다')).toBeVisible()
    await clearDate(dialog(page), '출하 완료 시각')
    await setDate(dialog(page), '출하 예정일', kst(-3, false))
    await save(page)
    await expect(toast(page, /저장했습니다\. 출하 SH-\d{6}-\d{3}, 제품 LOT FG-\d{6}-\d{3}/)).toBeVisible()
    await search(page, ctx.open.orderNo)
    await expect(row(page, ctx.open.orderNo)).toContainText('출하 전')
    await search(page, ctx.shipped.orderNo)
    await expect(row(page, ctx.shipped.orderNo)).toContainText(/납기 안|납기 넘김/)
    await expect(row(page, ctx.shipped.orderNo)).toContainText('1건')
  })
})

test.describe('생산·품질 역할', () => {
  test.use({ storageState: stateOf('production') })

  test('04 공정실적관리 — 공정 등록·시각 거부', async ({ page, watch }) => {
    watch.allow(422)
    await open(page, '/prc-01', '공정실적관리')
    await search(page, ctx.open.orderNo)
    await expect(row(page, ctx.open.orderNo)).toContainText('진행 중')
    await row(page, ctx.open.orderNo).click()
    const drawer = page.locator('.ant-drawer-body').last()
    await expect(drawer.locator('tr.ant-table-row')).toHaveCount(ctx.processCodes.length)
    const next = ctx.processCodes[3]
    const target = drawer.locator('tr.ant-table-row').filter({ hasText: `${next} ${ctx.processNames[next]}` })
    await target.getByRole('button', { name: '등록' }).click()
    await setDate(dialog(page), '시작 시각', kst(3))
    await setDate(dialog(page), '종료 시각', kst(4))
    await save(page)
    await expect(dialog(page).getByText('종료 시각은 시작 시각보다 앞설 수 없습니다.')).toBeVisible()
    await clearDate(dialog(page), '종료 시각')
    await save(page)
    await expect(toast(page, '공정 실적을 저장했습니다.')).toBeVisible()
    await expect(target.getByRole('button', { name: '수정' })).toBeVisible()
    await expect(target).toContainText('없음')
  })

  test('05 제작 건 등록·작업지시 확정', async ({ page, watch }) => {
    watch.allow(422)
    await open(page, '/prc-01', '공정실적관리')
    await page.getByRole('button', { name: '제작 건 등록' }).click()
    await choose(page, dialog(page), '수주번호', ctx.candidateOrderNo)
    await setDate(dialog(page), '수주 확정 시각', kst(5))
    await save(page, '등록')
    await expect(toast(page, `제작 건을 등록했습니다. 수주번호 ${ctx.candidateOrderNo}`)).toBeVisible()
    // 창이 닫히는 움직임이 끝나기 전에 바로 찾는다. 창이 닫히며 초점을 등록 단추로 돌려 Enter를 그 단추가
    // 받으면 창이 다시 열렸다(2026-12-27에 한 번 실패한 까닭). 창이 다시 열리지 않는지까지 본다
    await search(page, ctx.candidateOrderNo)
    await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
    await expect(page.locator('.ant-input-search input').first()).toBeFocused()
    await expect(row(page, ctx.candidateOrderNo)).toContainText('시작 전')
    await row(page, ctx.candidateOrderNo).click()
    const drawer = page.locator('.ant-drawer-body').last()
    await drawer.getByRole('button', { name: '작업지시 확정' }).click()
    await setDate(dialog(page), '작업지시 확정 시각', kst(9))
    await save(page)
    // 같은 문구가 입력 칸 안내문에도 있으므로 오류 알림만 본다
    await expect(
      dialog(page).locator('.ant-alert').getByText('수주 확정 시각보다 앞설 수 없습니다'),
    ).toBeVisible()
    await setDate(dialog(page), '작업지시 확정 시각', kst(1))
    await save(page)
    await expect(toast(page, /작업지시를 확정했습니다\. WO-\d{6}-\d{3}/)).toBeVisible()
    await expect(drawer.getByRole('button', { name: '작업지시 확정 시각 고치기' })).toBeVisible()
  })

  test('47 첫 화면(생산) — 만들 작업지시의 줄에서 그 건의 서류로 간다', async ({ page }) => {
    await homeScreen(page, 'home-production', ['만들 작업지시', '납기 지남', '진행 중'])
    // 생산 담당의 첫 화면: 입고·출하·견적 묶음이 없고, 처리할 것에 출하 대기 단계가 없다
    for (const section of ['오늘 들어올 것', '오늘 나갈 것', '확인 필요한 견적']) {
      await expect(page.getByLabel(section, { exact: true })).toHaveCount(0)
    }
    await expect(page.locator('.ant-layout-content').getByRole('button', { name: '출하 등록·완료', exact: true })).toHaveCount(0)
    await page.getByLabel('만들 작업지시', { exact: true }).getByRole('button', { name: '작업지시 만들기' }).first().click()
    await expect(page).toHaveURL(/\/prc-01\?todo=\d+/)
    await expect(page.locator('.ant-drawer').getByLabel('이어진 서류')).toBeVisible()
  })

  test('29d 끝까지 가는 한 건(뒤) — 확정한 견적이 할 일에 뜨고 작업지시가 된다 (PRC-01)', async ({ page }) => {
    await makeWorkOrdersFromTodo(page, CASE_TITLE, '29d')
    // 만든 작업지시는 공정실적관리 목록에서 견적번호로 찾을 수 있다
    await page.locator('.ant-input-search input').first().fill('ES-')
    await page.locator('.ant-input-search input').first().press('Enter')
    await expect(row(page, CASE_TITLE)).toBeVisible()
  })

  test('08 검사결과관리 — 불합격이면 막히고 재검사 합격이면 풀린다', async ({ page }) => {
    await open(page, '/shp-03', '검사결과관리')
    const register = async (type: string, result: '합격' | '불합격', daysAgo: number) => {
      await page.getByRole('button', { name: '검사 결과 등록' }).click()
      await choose(page, dialog(page), '검사 종류', type)
      await fill(dialog(page), '수주번호', ctx.open.orderNo)
      await dialog(page).getByText(result, { exact: true }).click()
      await setDate(dialog(page), '검사 시각', kst(daysAgo))
      await fill(dialog(page), '내용', `자동 테스트 ${result}`)
      await save(page)
      await expect(toast(page, `저장했습니다. ${type} ${ctx.open.orderNo}`)).toBeVisible()
      await expect(dialog(page)).toBeHidden()
    }
    const [first, ...rest] = ctx.requiredInspections
    await register(first.name, '불합격', 0.5)
    const blocked = page.locator('.ant-card').filter({ hasText: '출하가 막혀 있는 제작 건' }).first()
    await expect(row(blocked, ctx.open.orderNo)).toContainText(`${first.name} 불합격`)
    await register(first.name, '합격', 0.3)
    for (const type of rest) {
      await register(type.name, '합격', 0.2)
    }
    await expect(row(blocked, ctx.open.orderNo)).toHaveCount(0)
    await search(page, ctx.open.orderNo)
    await expect(page.locator('tr.ant-table-row').filter({ hasText: ctx.open.orderNo }).filter({ hasText: '불합격' }).first()).toBeVisible()
    // 검사 등록 권한이 있어도 출하 등록 버튼은 없다
    await page.goto('/shp-01')
    await expect(page.getByRole('heading', { name: '출하관리' })).toBeVisible()
    await expect(page.getByRole('button', { name: '출하 등록' })).toHaveCount(0)
  })
})

test.describe('입고·출하 역할', () => {
  test.use({ storageState: stateOf('logistics') })

  test('48 첫 화면(입고·출하) — 오늘 입고에서 입고 등록 창까지, 출하는 오늘 나갈 것이 먼저', async ({ page }) => {
    await homeScreen(page, 'home-logistics', ['오늘 들어올 것', '오늘 입고', '오늘 나갈 것'])
    // 입고·출하 담당의 첫 화면: 작업지시·실적·견적 묶음과 그 단추가 없다. 처리할 것은 출하 대기만
    for (const section of ['만들 작업지시', '진행 중', '확인 필요한 견적']) {
      await expect(page.getByLabel(section, { exact: true })).toHaveCount(0)
    }
    for (const name of ['작업지시 만들기', '공정 실적 넣기']) {
      await expect(page.locator('.ant-layout-content').getByRole('button', { name, exact: true })).toHaveCount(0)
    }
    await expect(page.getByLabel('지금 처리할 것', { exact: true }).getByText(/작업지시 만들기 전|생산 시작 전|생산 중/)).toHaveCount(0)
    await page.getByLabel('오늘 입고', { exact: true }).getByRole('button', { name: '입고 등록' }).click()
    await expect(page).toHaveURL(/\/inb-01\?new=1/)
    await expect(dialog(page)).toBeVisible()
    await page.goto('/shp-01')
    await expect(page.getByLabel('오늘 나갈 것', { exact: true })).toBeVisible()
    await page.screenshot({ path: join(OUT, 'home-logistics-shipments.png'), fullPage: true })
  })

  test('48b 오늘 들어올 것 — 첫 화면의 줄에서 그 예정의 입고 등록 창으로, 등록하면 줄이 빠진다 (INB-01)', async ({ page }) => {
    await page.goto('/')
    await page.getByLabel('오늘 들어올 것', { exact: true }).getByRole('button', { name: '입고 등록' }).first().click()
    await expect(page).toHaveURL(/\/inb-01\?plan=\d+/)
    await expect(dialog(page).getByText(/입고 예정 \S+의 값이 들어 있습니다/)).toBeVisible()
    await receiveFromPlan(page, '48b')
  })

  test('09 클레임분석 — 등록·수정과 집계, 출하 전 LOT 거부', async ({ page, watch }) => {
    watch.allow(409, 422)
    await open(page, '/shp-04', '클레임분석')
    await expect(page.getByText('클레임률').first()).toBeVisible()
    for (const title of ['유형별', '원인 공정별', '고객사별', '접수 월별']) {
      await expect(page.locator('.ant-card').filter({ hasText: title }).first()).toBeVisible()
    }
    await page.getByRole('button', { name: '클레임 등록' }).click()
    await fill(dialog(page), '제품 LOT 번호', `NO-SUCH-${ctx.runId}`)
    await choose(page, dialog(page), '유형', ctx.claimType.name)
    const text = `자동 테스트 클레임 ${ctx.runId}`
    await fill(dialog(page), '내용', text)
    await save(page)
    await expect(dialog(page).getByText('제품 LOT 번호를 찾을 수 없습니다.')).toBeVisible()
    await fill(dialog(page), '제품 LOT 번호', ctx.shipped.productLotNo)
    await save(page)
    await expect(toast(page, /저장했습니다\. 클레임 CL-\d{6}-\d{3}/)).toBeVisible()
    const created = row(page, text)
    await expect(created).toContainText('미정')
    await expect(created).toContainText('처리 중')
    await created.getByRole('button', { name: '수정' }).click()
    const process = ctx.processCodes[4]
    await choose(page, dialog(page), '원인 공정', ctx.processNames[process])
    await choose(page, dialog(page), '상태', '종결')
    await save(page)
    await expect(row(page, text)).toContainText(ctx.processNames[process])
    await expect(row(page, text)).toContainText('종결')
    await expect(page.locator('.ant-card').filter({ hasText: '원인 공정별' }).first()).toContainText(ctx.processNames[process])
  })

  test('20a 오늘 나갈 것 — 검사가 끝난 건은 한 줄의 "출하 완료"로 저장된다', async ({ page }) => {
    await open(page, '/shp-01', '출하관리')
    const today = page.getByLabel('오늘 나갈 것', { exact: true })
    // 전체 목록(오늘 나갈 것 카드 밖)의 그 건. 예정일을 오늘로 고치면 "오늘 나갈 것"에 뜬다
    const listed = page.locator('tr.ant-table-row').filter({ hasText: ctx.open.orderNo }).last()
    await search(page, ctx.open.orderNo)
    await expect(listed).toContainText('출하 전')
    await listed.getByRole('button', { name: '수정' }).click()
    await setDate(dialog(page), '출하 예정일', kst(0, false))
    await save(page)
    const saved = toast(page, /저장했습니다\. 출하 (SH-\d{6}-\d{3})/)
    await expect(saved).toBeVisible()
    const shipmentNo = /SH-\d{6}-\d{3}/.exec((await saved.textContent()) ?? '')?.[0] ?? ''
    expect(shipmentNo).not.toBe('')
    const line = today.locator('tr.ant-table-row').filter({ hasText: shipmentNo })
    await line.getByRole('button', { name: '출하 완료' }).click()
    await expect(toast(page, `출하 완료로 저장했습니다. 출하 ${shipmentNo}`)).toBeVisible()
    // 저장됐다: 오늘 나갈 것에서 빠지고, 다시 열어도 전체 목록에 납기 판정과 완료 시각이 있다
    await expect(line).toHaveCount(0)
    await page.reload()
    await search(page, ctx.open.orderNo)
    await expect(listed).toContainText(/납기 안|납기 넘김/)
    await expect(listed).not.toContainText('출하 전')
    await expect(today.locator('tr.ant-table-row').filter({ hasText: shipmentNo })).toHaveCount(0)
    await page.screenshot({ path: join(OUT, '20a.png'), fullPage: true })
  })

  test('20 출하 완료 등록 — 검사 합격 뒤에는 저장된다', async ({ page }) => {
    await open(page, '/shp-01', '출하관리')
    await search(page, ctx.open.orderNo)
    // 전체 목록의 줄(위의 "오늘 나갈 것" 카드가 아니다)
    const listed = page.locator('tr.ant-table-row').filter({ hasText: ctx.open.orderNo }).last()
    await listed.getByRole('button', { name: '수정' }).click()
    await setDate(dialog(page), '출하 완료 시각', kst(0.05))
    await save(page)
    await expect(toast(page, /저장했습니다\. 출하 SH-/)).toBeVisible()
    await expect(listed).toContainText(/납기 안|납기 넘김/)
  })

  test('21a 역할 확인(입고·출하) — 단가는 없고 검사 등록 버튼도 없다', async ({ page }) => {
    await open(page, '/inb-01', '입고관리')
    await expect(page.getByText('단가는 권한이 있는 역할에만 보입니다.')).toBeVisible()
    await expect(page.getByRole('columnheader', { name: /단가/ })).toHaveCount(0)
    await expect(page.getByLabel('오늘 입고', { exact: true }).getByRole('button', { name: '입고 등록' })).toBeVisible()
    await page.goto('/shp-03')
    await expect(page.getByRole('heading', { name: '검사결과관리' })).toBeVisible()
    await expect(page.getByRole('button', { name: '검사 결과 등록' })).toHaveCount(0)
    await page.goto('/hub-04')
    await expect(row(page, '입고(원자재 LOT)')).toContainText('권한 없음(열을 빼고 내려받음)')
    const download = page.waitForEvent('download')
    await row(page, '입고(원자재 LOT)').getByRole('button', { name: '엑셀 내려받기' }).click()
    expect((await download).suggestedFilename()).toBe('data_material_lots.xlsx')
  })

  test('31 견적 금액 권한 — 금액 권한이 없는 역할은 LOT추적에서 견적 금액을 못 본다', async ({ page }) => {
    await page.goto('/shp-02')
    await search(page, FLOW.orderNo)
    await row(page, FLOW.orderNo).click()
    const header = page.locator('.ant-card').filter({ hasText: '출하와 제작 건' }).first()
    await expect(header).toContainText('금액은 권한이 있는 역할에만 보입니다')
    await expect(header).toContainText(/QT-\d{8}-\d{5}/)
    // 수주견적 메뉴 권한이 없어 링크 대신 "시스템에 있음" 표시만 나온다
    await expect(header.getByRole('link', { name: '견적 원가 보기' })).toHaveCount(0)
    await expect(header.getByText('시스템에 있음').first()).toBeVisible()
  })
})

test.describe('조회 역할', () => {
  test.use({ storageState: stateOf('viewer') })

  test('49 첫 화면(조회) — 진행 중과 오늘 나갈 것만, 처리 단추는 "보기"', async ({ page }) => {
    await homeScreen(page, 'home-viewer', ['납기 지남', '진행 중', '오늘 나갈 것'])
    await expect(page.getByLabel('확인 필요한 견적', { exact: true })).toHaveCount(0)
    await expect(page.getByLabel('만들 작업지시', { exact: true })).toHaveCount(0)
    // 조회는 읽기만: 처리할 것 목록에 다음 할 일은 글로만 있고 단추가 없다
    const board = page.getByLabel('지금 처리할 것', { exact: true })
    await expect(board.locator('tr.ant-table-row').first()).toBeVisible()
    for (const name of ['작업지시 만들기', '공정 실적 넣기', '출하 등록·완료']) {
      await expect(page.locator('.ant-layout-content').getByRole('button', { name, exact: true })).toHaveCount(0)
    }
    // 납기가 지난 건은 "납기 임박"에 없다
    await expect(page.locator('[aria-label^="납기 임박"]')).not.toContainText('지남')
  })

  test('21b 역할 확인(조회) — 등록·수정·설정 버튼이 없다', async ({ page }) => {
    const checks: [string, string, string[]][] = [
      ['/inb-01', '입고관리', ['입고 등록', '수정']],
      ['/shp-01', '출하관리', ['출하 등록', '수정']],
      ['/shp-03', '검사결과관리', ['검사 결과 등록']],
      ['/shp-04', '클레임분석', ['클레임 등록', '수정']],
      ['/prc-01', '공정실적관리', ['제작 건 등록']],
      ['/kpi-03', 'KPI 관리', ['설정']],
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

test.describe('관리자(마무리)', () => {
  test.use({ storageState: stateOf('admin') })

  test('28 로그 관리 — 위에서 한 등록·수정·설정·다운로드 기록', async ({ page }) => {
    await page.goto('/adm-02')
    await expect(page.locator('tr.ant-table-row').first()).toBeVisible()
    const body = page.locator('.ant-table-tbody').first()
    await expect(body).toContainText(/입고 등록|입고 수정|출하 등록|출하 수정|검사 결과 등록|클레임 등록|클레임 수정|공정 실적 저장|제작 건 등록|작업지시 확정|KPI 기준·목표 설정|데이터 다운로드/)
    // 동작과 대상은 우리말 이름으로 보인다(영문 코드가 표에 그대로 나오지 않는다)
    const cells = await body.locator('td').allInnerTexts()
    expect(cells.filter((text) => /^[a-z_]+(\.[a-z_]+)+$|^[a-z_]+ #\d+$/.test(text.trim()))).toEqual([])
  })

  test('51 목록 화면 위의 요약 — 숫자를 누르면 아래 표가 그 조건으로 걸러진다 (PRC-01, SHP-01~04, INB-01~02, HUB-02, QTE-03)', async ({ page }) => {
    test.setTimeout(180_000)
    // 요약을 넣은 화면 9곳(docs/kyungdong/decisions-for-pm.md "목록 화면 위의 요약")
    const screens: [string, string][] = [
      ['/prc-01', 'orders'],
      ['/shp-01', 'shipments'],
      ['/shp-02', 'lot_trace'],
      ['/shp-03', 'inspections'],
      ['/shp-04', 'claims'],
      ['/inb-01', 'lots'],
      ['/inb-02', 'lot_history'],
      ['/hub-02', 'sales_orders'],
      ['/qte-03', 'estimates'],
    ]
    for (const [path, screen] of screens) {
      await page.goto(path)
      // 수주 조회의 요약은 접힌 "전체 목록·검색" 안에 있다(표가 거기 있다)
      if (screen === 'sales_orders') await page.getByText('전체 목록·검색(수주 줄 전체)').click()
      const summary = page.getByTestId(`list-summary-${screen}`)
      const tiles = summary.getByRole('group', { name: '요약 숫자' }).getByRole('button')
      await expect(tiles.first(), `${path} 요약`).toBeVisible()
      await expectNoSyntheticWords(page)
      const labels = await tiles.evaluateAll((nodes) => nodes.map((node) => node.getAttribute('aria-label') ?? ''))
      // 0건이 아닌 첫 칸을 누른다. 그 조건으로 다시 읽은 목록의 건수가 칸의 숫자와 같아야 한다
      const pick = labels.find((label) => !label.endsWith(' 0건'))
      if (!pick) continue
      const count = Number(/ (\d+)건$/.exec(pick)?.[1])
      const filtered = page.waitForResponse((response) => response.url().includes('focus=') && response.request().method() === 'GET')
      await summary.getByRole('button', { name: pick, exact: true }).click()
      const body = (await (await filtered).json()) as { total?: number }
      if (typeof body.total === 'number') expect(body.total, `${path} ${pick}`).toBe(count)
      await expect(summary.getByRole('button', { name: pick, exact: true })).toHaveAttribute('aria-pressed', 'true')
      await expect(summary.getByLabel('걸린 조건')).toContainText('만 보는 중')
      await page.screenshot({ path: join(OUT, `51-summary-${screen}.png`), fullPage: true })
      await summary.getByRole('button', { name: '전체 보기' }).click()
      await expect(summary.getByLabel('걸린 조건')).toHaveCount(0)
    }
    // 급한 순서의 단추는 그 건을 바로 연다(공정실적관리: 그 제작 건의 공정 창)
    await page.goto('/prc-01')
    const urgent = page.getByTestId('list-summary-orders').getByRole('group', { name: '급한 순서' })
    await urgent.getByRole('button').first().click()
    await expect(page.getByRole('dialog').first()).toBeVisible()
  })

  test('50 점검 그림 — 기능 45개의 화면과 탭을 메뉴 순서대로 한 장씩 남긴다', async ({ page }) => {
    test.setTimeout(300_000)
    const count = await auditShots(page, {
      'QTE-03-estimate': '/qte-03',
      'QTE-03-rule': '/qte-03?view=rule',
      'HUB-01-orders': '/hub-01?tab=orders',
    })
    expect(count).toBe(48)
  })
})
