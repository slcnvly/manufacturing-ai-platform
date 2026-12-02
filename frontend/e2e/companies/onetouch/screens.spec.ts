// 이 회사(양산형: 수주 1건 → 작업지시 여러 건 → 제품 LOT 여러 개)의 가상 시나리오로 등록·수정까지 하는
// 화면 테스트. 테스트 전용 스택(DB는 실행할 때마다 새로 만든다)에서만 돈다: scripts/dev.sh e2e
// 테스트 이름 맨 앞의 번호가 캡처 파일 이름이고 결과표의 번호다. 값은 모두 가상 데이터다.
import { join } from 'node:path'
import type { Page } from '@playwright/test'
import {
  FIXTURES,
  choose,
  dialog,
  expect,
  field,
  fill,
  kst,
  open,
  row,
  runContext,
  save,
  setDate,
  stateOf,
  test,
  toast,
} from '../../helpers.ts'

const ctx = runContext()
const YEAR = kst(0, false).slice(2, 4)
// scripts/dev.sh e2e가 먼저 돌리는 가상 도면 → 견적 흐름(simulator.quote_flow)의 첫 도면
const FLOW_DRAWING = `VPD-${YEAR}-0001`
// 이 회사가 "만드는 일의 단위"를 부르는 말(회사 프로필)
const UNIT = '작업지시 건'

// scripts/dev.sh e2e가 먼저 돌리는 가상 현장 흐름(simulator.site_flow)의 현장 이름
const SEED_SITE = '가상 현장 A동'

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

  test('00 로그인 화면 — 가상 데이터 표시', async ({ page, watch }) => {
    watch.allow(401) // 로그인 전의 내 정보 조회
    await page.goto('/login')
    await expect(page.getByText('가상 데이터').first()).toBeVisible()
    await expect(page.getByRole('button', { name: '로그인' })).toBeVisible()
  })
})

test.describe('관리자', () => {
  test.use({ storageState: stateOf('admin') })

  test('01 입고관리 — 코일 입고 등록·수정·입력 거부', async ({ page, watch }) => {
    watch.allow(422)
    await open(page, '/inb-01', '입고관리')
    await page.getByRole('button', { name: '입고 등록' }).click()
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

  test('02 공정실적관리 — 수주 1건에 작업지시를 한 건 더 등록(계획 수량)', async ({ page }) => {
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
    await expect(toast(page, `${UNIT}을 등록했습니다. 수주번호 ${ctx.shipped.orderNo}`)).toBeVisible()
    await search(page, ctx.shipped.orderNo)
    // 같은 수주번호의 줄이 두 개다(작업지시 두 건). 새 줄에 계획 수량이 보인다
    const rows = page.locator('tr.ant-table-row').filter({ hasText: ctx.shipped.orderNo })
    await expect(rows).toHaveCount(2)
    await expect(rows.filter({ hasText: '1200' })).toHaveCount(1)
    await expect(page.getByRole('columnheader', { name: '계획 수량' })).toBeVisible()
  })

  test('03 출하관리 — 작업지시 1건에 제품 LOT 두 개(수량)', async ({ page }) => {
    await open(page, '/shp-01', '출하관리')
    for (const quantity of ['600', '400']) {
      await page.getByRole('button', { name: '출하 등록' }).click()
      // 출하가 이미 있는 건도 후보에 나온다(제품 LOT을 여러 개 낸다)
      await choose(page, dialog(page), `${UNIT}(수주번호)`, ctx.open.orderNo)
      await fill(dialog(page), '수량', quantity)
      await setDate(dialog(page), '출하 예정일', kst(-3, false))
      await save(page)
      await expect(toast(page, /저장했습니다\. 출하 SH-\d{6}-\d{3}, 제품 LOT FG-\d{6}-\d{3}/)).toBeVisible()
      await expect(page.locator('.ant-modal:visible')).toHaveCount(0)
    }
    await search(page, ctx.open.orderNo)
    const rows = page.locator('tr.ant-table-row').filter({ hasText: ctx.open.orderNo })
    await expect(rows).toHaveCount(2)
    await expect(rows.filter({ hasText: '600' })).toHaveCount(1)
    await expect(rows.filter({ hasText: '400' })).toHaveCount(1)
    await expect(page.getByRole('columnheader', { name: '수량' })).toBeVisible()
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
  })

  test('05 데이터시각화 — 데이터 유효성 5종과 목표', async ({ page }) => {
    await page.goto('/hub-03')
    const section = page.getByTestId('data-quality')
    await expect(section).toBeVisible()
    for (const name of ['데이터 정확성', '데이터 정합성', '데이터 연계성', 'AI 학습 적합성']) {
      await expect(section.getByText(name).first()).toBeVisible()
    }
    await expect(section.getByText('95% 이상').first()).toBeVisible()
    await expect(section.getByText('가상 데이터').first()).toBeVisible()
  })

  test('06 데이터통합관리 — 다른 회사의 양식 탭이 없다', async ({ page }) => {
    await page.goto('/hub-01')
    await expect(page.getByRole('heading', { name: '데이터통합관리' }).first()).toBeVisible()
    await expect(page.getByRole('tab', { name: '기초데이터 양식 업로드' })).toHaveCount(0)
    await expect(page.getByRole('tab', { name: '자료 요청 표 가져오기' })).toHaveCount(0)
  })

  test('07 AI학습 데이터관리 — 이 회사가 받는 종류만', async ({ page }) => {
    await open(page, '/hub-05', 'AI학습 데이터관리')
    await expect(page.getByText('사람이 확정한 도면 값').first()).toBeVisible()
    await expect(page.getByText('도면 확인표 정답')).toHaveCount(0)
  })

  test('08 ML분석 — 가상 도면의 원가 예측(가상 데이터 학습)', async ({ page }) => {
    await page.goto('/qte-05')
    await expect(page.getByText('가상 데이터 학습').first()).toBeVisible()
    await expect(page.getByText('홀 수량·절단 길이').first()).toBeVisible()
    await expect(row(page, FLOW_DRAWING)).toBeVisible()
  })

  // 09~11은 이어진 흐름이다(scripts/dev.sh e2e가 먼저 돌리는 가상 현장 흐름의 현장: 도면 2장, 초안 6줄).
  test('09 현장 · 현장 도면 — 처리된 도면의 부재 줄, 현장 등록, 도면 올리기', async ({ page }) => {
    await open(page, '/qte-01', '현장 · 현장 도면', false)
    await pickSite(page, SEED_SITE)
    await expect(page.getByText('가상 데이터').first()).toBeVisible()
    const table = row(page, '가상현장_부재표.dxf')
    await expect(table).toContainText('고객 원본')
    await expect(table).toContainText('완료')
    await expect(table).toContainText('4줄 (규칙 r5)')
    await expect(row(page, '가상현장_단품도.dxf')).toContainText('2줄 (규칙 r5)')
    // 새 현장을 등록하면 번호가 만들어지고 그 현장이 골라진다
    await fill(page, '거래처 코드', 'C-0002')
    await fill(page, '현장 이름', `E2E ${ctx.runId} 현장`)
    await page.getByRole('button', { name: /등\s?록/ }).click()
    await expect(toast(page, /현장을 등록했습니다\(C-0002-\d{4}-\d{3}\)/)).toBeVisible()
    await expect(page.getByText('올린 도면이 없습니다.')).toBeVisible()
    // 도면을 올리면 처리 대기로 들어간다(테스트 스택에는 도면 처리기가 떠 있지 않다)
    await page.locator('input[type="file"]').setInputFiles(join(FIXTURES, 'site', '가상현장_부재표.dxf'))
    await page.getByRole('button', { name: '올리기' }).click()
    await expect(toast(page, '도면을 올렸습니다')).toBeVisible()
    await expect(row(page, '가상현장_부재표.dxf')).toContainText('대기')
  })

  test('10 부재 목록 검토 — 초안의 출처·대응표, 고친 줄·넣은 줄 표시, 확정', async ({ page }) => {
    await open(page, '/qte-02', '부재 목록 검토', false)
    await pickSite(page, SEED_SITE)
    await expect(page.getByText('고객 원본 도면 2개로 만들었습니다.')).toBeVisible()
    const lines = page.locator('tr.ant-table-row')
    await expect(lines).toHaveCount(6)
    await expect(lines.filter({ hasText: '초안' })).toHaveCount(6)
    await expect(lines.filter({ hasText: '표 · 가상현장_부재표.dxf' })).toHaveCount(4)
    await expect(lines.filter({ hasText: '치수 · 가상현장_단품도.dxf' })).toHaveCount(2)
    // 대응표: 도면 규격 3.0t 세 줄은 견적 규격 2.8t로 보인다(가상 값)
    await expect(lines.filter({ hasText: '가상-C-120x60x2.8' })).toHaveCount(3)
    // 수량을 고치면 "고침", 줄을 넣으면 "넣은 줄"
    const g1 = lines.filter({ has: page.locator('input[value="G1"]') })
    const quantity = g1.locator('.ant-input-number input').nth(1)
    await quantity.fill('30')
    await quantity.press('Tab')
    await expect(g1).toContainText('고침(저장 전)')
    await page.getByRole('button', { name: '줄 더하기' }).click()
    const added = lines.last()
    await added.locator('input').nth(1).fill('E2E 추가')
    await added.locator('.ant-select').click()
    await page.locator('.ant-select-dropdown:visible .ant-select-item-option', { hasText: '가상-SQ-80x80x3.0' }).click()
    await added.locator('.ant-input-number input').nth(0).fill('1000')
    await added.locator('.ant-input-number input').nth(1).fill('2')
    await added.locator('.ant-input-number input').nth(1).press('Tab')
    await page.getByRole('button', { name: /^저\s?장$/ }).click()
    await expect(toast(page, '부재 목록을 저장했습니다.')).toBeVisible()
    await expect(lines).toHaveCount(7)
    await expect(lines.filter({ hasText: '고침' })).toHaveCount(1)
    await expect(lines.filter({ hasText: '넣은 줄' })).toHaveCount(1)
    await expect(page.getByText('7줄 · 고치거나 넣은 줄 2')).toBeVisible()
    // 확정하면 고칠 수 없다
    await page.getByRole('button', { name: /^확\s?정$/ }).click()
    await page.locator('.ant-popconfirm button', { hasText: /확\s?정/ }).click()
    await expect(toast(page, '부재 목록을 확정했습니다')).toBeVisible()
    await expect(page.getByRole('button', { name: '줄 더하기' })).toHaveCount(0)
    await expect(lines.locator('input')).toHaveCount(0)
  })

  test('11 현장 견적 — 단가 출처(협의·일반·직접 입력), 차감 줄, 판·최종 표시', async ({ page }) => {
    await open(page, '/qte-03', '현장 견적', false)
    await pickSite(page, SEED_SITE)
    await expect(page.getByText('저장한 견적이 없습니다.')).toBeVisible()
    const card = page.locator('.ant-card').filter({ hasText: '새 견적 만들기' })
    // P1 줄은 kg당 단가를 직접 넣는다
    await card.locator('tr.ant-table-row').filter({ hasText: 'P1' }).locator('.ant-input-number input').fill('1500')
    await card.getByRole('button', { name: '운반비 줄 더하기' }).click()
    await card.getByLabel('운반비 내용').fill('가상 운반 1대')
    await card.getByLabel('운반비 금액').fill('300000')
    await card.getByRole('button', { name: '차감 줄 더하기' }).click()
    await card.getByLabel('차감 내용').fill('가상 차감')
    await card.getByLabel('차감 금액').fill('50000')
    await card.getByLabel('차감 금액').press('Tab')
    await card.getByRole('button', { name: '견적 저장' }).click()
    await expect(toast(page, '견적 1판을 저장했습니다.')).toBeVisible()
    const detail = page.locator('.ant-card').filter({ hasText: /견적 C-0001-\d{4}-\d{3} · 1판/ }).last()
    const rows = detail.locator('tr.ant-table-row')
    await expect(rows.filter({ hasText: '협의 단가' })).toHaveCount(3)
    await expect(rows.filter({ hasText: '직접 입력' })).toHaveCount(1)
    await expect(rows.filter({ hasText: '일반 단가' })).toHaveCount(3)
    await expect(rows.filter({ hasText: '가상-C-120x60x3.0 → 가상-C-120x60x2.8' })).toHaveCount(3)
    await expect(rows.filter({ hasText: '차감' }).filter({ hasText: '가상 차감' })).toContainText('-50,000')
    await expect(detail.getByText('직접 입력한 단가(단가표를 쓰지 않음)')).toBeVisible()
    await expect(detail.getByText(/합계 [\d,]+ 원/)).toBeVisible()
    await expect(detail.getByText('빠진 입력값 있음')).toHaveCount(0)
    // 최종 표시
    await detail.getByRole('button', { name: '최종으로 표시' }).click()
    await page.locator('.ant-popconfirm button', { hasText: /표\s?시/ }).click()
    await expect(toast(page, '1판을 최종 견적으로 표시했습니다.')).toBeVisible()
    await expect(detail.getByText('최종', { exact: true }).first()).toBeVisible()
  })
})

test.describe('조회 역할', () => {
  test.use({ storageState: stateOf('viewer') })

  test('12 현장 견적 — 금액 권한이 없으면 중량까지만 보인다', async ({ page }) => {
    await open(page, '/qte-03', '현장 견적', false)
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
