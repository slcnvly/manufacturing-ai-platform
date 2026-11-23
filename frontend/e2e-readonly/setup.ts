// 준비 단계: 받은 계정으로 한 번 로그인해 세션을 임시 폴더에 둔다. 자료는 만들지 않는다.
// 계정과 비밀번호는 scripts/dev.sh e2e-readonly가 환경변수로 넘긴다. 파일·로그에 쓰지 않는다.
import { request, type FullConfig } from '@playwright/test'
import { mkdirSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

export const STATE_DIR = join(tmpdir(), 'kd-e2e-readonly')
export const STATE = join(STATE_DIR, 'session.json')
export const ENVIRONMENT = join(STATE_DIR, 'environment.json')

export default async function globalSetup(config: FullConfig): Promise<void> {
  const baseURL = config.projects[0].use.baseURL ?? 'http://127.0.0.1:5173'
  const loginId = process.env.E2E_LOGIN_ID ?? ''
  const password = process.env.E2E_PASSWORD ?? ''
  const expectedKind = process.env.E2E_EXPECT_KIND ?? ''
  if (!loginId || !password || !expectedKind) {
    throw new Error('E2E_LOGIN_ID, E2E_PASSWORD, E2E_EXPECT_KIND가 필요합니다(scripts/dev.sh e2e-readonly로 실행).')
  }
  mkdirSync(STATE_DIR, { recursive: true })
  const context = await request.newContext({ baseURL })
  const environment = (await (await context.get('/api/auth/environment')).json()) as { data_kind: string; company_name: string }
  if (environment.data_kind !== expectedKind) {
    throw new Error(`기대한 데이터 환경(${expectedKind})이 아닙니다(지금: ${environment.data_kind}). 점검을 멈춥니다.`)
  }
  writeFileSync(ENVIRONMENT, JSON.stringify(environment))
  const response = await context.post('/api/auth/login', {
    data: { login_id: loginId, password },
    headers: { 'X-CSRF-Protection': '1' },
  })
  if (!response.ok()) {
    throw new Error(`로그인 실패: ${response.status()}`)
  }
  await context.storageState({ path: STATE })
}
