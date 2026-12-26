// 주문 한 건을 도면부터 출하까지 안내서 순서 그대로 눌러 보는 테스트(QTE-01~03, HUB-01, PRC-01, SHP-01~03).
// 테스트 전용 스택(scripts/dev.sh e2e)에는 도면 처리기와 시연 자료가 없어서, 시연 자료를 넣은 개발 환경에서 따로 돈다.
//   1) scripts/demo_reset.sh onetouch                                  시연 자료
//   2) python -m simulator.onetouch.demo_files --out <폴더>            올릴 파일 세 벌
//   3) playwright test -c e2e/companies/onetouch/walk/playwright.config.ts
// 환경변수: WALK_BASE_URL, WALK_LOGIN, WALK_PASSWORD, WALK_FILES(2의 폴더), WALK_OUT(그림과 시간), WALK_ASK=1(AI에게 실제로 묻기)
// 같은 벌은 한 번만 쓸 수 있다(현장 이름·수주번호가 이미 있으면 멈춘다). 다시 돌리려면 1부터 한다.
import { defineConfig } from '@playwright/test'

const out = process.env.WALK_OUT ?? '/tmp/walk-out'

export default defineConfig({
  testDir: '.',
  testMatch: 'demo-walk.spec.ts',
  workers: 1,
  retries: 0,
  timeout: 420_000,
  expect: { timeout: 30_000 },
  reporter: [['list']],
  outputDir: `${out}/playwright`,
  use: {
    baseURL: process.env.WALK_BASE_URL ?? 'http://127.0.0.1:5173',
    locale: 'ko-KR',
    timezoneId: 'Asia/Seoul',
    viewport: { width: 1440, height: 900 },
    actionTimeout: 30_000,
    navigationTimeout: 30_000,
  },
})
