// 읽기 전용 화면 점검(Playwright). 실행은 `scripts/dev.sh e2e-readonly` 한 줄로 한다.
// - 지금 떠 있는 환경(가상·실제 모두)에서 돈다. 자료를 만들거나 고치지 않는다:
//   45개 화면을 열어 보기만 하고, 화면이 조회(GET)가 아닌 요청을 보내면 그 요청을 막고 테스트를 실패시킨다.
// - 로그인 계정과 비밀번호는 실행할 때 환경변수로 받는다(파일·로그에 쓰지 않는다).
// - 캡처와 결과표(index.html)는 저장소 밖 E2E_OUT 폴더에 쓴다.
import { defineConfig } from '@playwright/test'

const out = process.env.E2E_OUT ?? '/tmp/e2e-out'

export default defineConfig({
  testDir: './e2e-readonly',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 120_000,
  expect: { timeout: 20_000 },
  globalSetup: './e2e-readonly/setup.ts',
  reporter: [['list'], ['./e2e/report.ts']],
  outputDir: `${out}/playwright`,
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://127.0.0.1:5173',
    locale: 'ko-KR',
    timezoneId: 'Asia/Seoul',
    viewport: { width: 1440, height: 900 },
    actionTimeout: 30_000,
    trace: 'off',
    video: 'off',
  },
})
