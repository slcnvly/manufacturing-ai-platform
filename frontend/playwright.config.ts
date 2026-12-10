// 브라우저 자동 테스트(Playwright). 실행은 `scripts/dev.sh e2e` 한 줄로 한다(README "브라우저 자동 테스트").
// - 가상 데이터 환경에서만 돈다(scripts/dev.sh가 확인). 테스트 계정·비밀번호는 실행할 때 만들어 환경변수로 받는다.
// - 캡처와 결과표(index.html)는 저장소 밖 E2E_OUT 폴더에 쓴다.
import { defineConfig } from '@playwright/test'

const out = process.env.E2E_OUT ?? '/tmp/e2e-out'

// 돌릴 테스트 묶음. 묶음은 회사 폴더(e2e/companies/<회사>/)에만 있고, scripts/dev.sh가 지금 회사의
// 폴더를 E2E_SPEC으로 넘긴다. 회사 폴더가 없는 브랜치(공통만 있는 main)에는 돌릴 묶음이 없다.
const spec = process.env.E2E_SPEC
if (!spec) {
  throw new Error('E2E_SPEC이 비어 있습니다. 회사 브랜치에서 scripts/dev.sh e2e로 실행하세요.')
}

export default defineConfig({
  testDir: './e2e',
  testMatch: spec,
  // 화면들이 같은 DB를 쓰므로 한 번에 하나씩, 번호 순서대로 돈다. 앞 화면이 실패해도 뒤 화면은 돈다.
  fullyParallel: false,
  workers: 1,
  retries: 0,
  // 노트북에서 다른 작업(도면 일괄 처리 등)과 함께 돌면 화면 하나에 15~30초가 걸린다
  timeout: 180_000,
  expect: { timeout: 20_000 },
  globalSetup: './e2e/global-setup.ts',
  reporter: [['list'], ['./e2e/report.ts']],
  outputDir: `${out}/playwright`,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://127.0.0.1:5173',
    // 배포용 이미지를 로컬에서 확인할 때만(자체 서명 인증서, scripts/dev.sh e2e-prod)
    ignoreHTTPSErrors: process.env.E2E_IGNORE_HTTPS_ERRORS === 'true',
    locale: 'ko-KR',
    timezoneId: 'Asia/Seoul',
    viewport: { width: 1440, height: 900 },
    actionTimeout: 30_000,
    trace: 'off',
    video: 'off',
  },
})
