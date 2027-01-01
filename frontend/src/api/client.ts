// 공통 fetch 함수. 모든 API 호출은 이 함수를 거친다.
// - 백엔드 주소를 하드코딩하지 않고 /api 상대 경로만 쓴다(Vite proxy가 전달).
// - 상태를 바꾸는 요청(POST/PUT/PATCH/DELETE)에는 항상 X-CSRF-Protection: 1 헤더를 붙인다.
// - 401(로그인 필요)과 비밀번호 변경 필요(403 + code)는 등록된 리스너에 알린다.

export type HttpMethod = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

const STATE_CHANGING: ReadonlySet<HttpMethod> = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])
export const PASSWORD_CHANGE_REQUIRED = 'password_change_required'

export class ApiError extends Error {
  readonly status: number
  readonly code: string | undefined
  // 이미 있어서 만들지 않은 것(409, code = already_exists): 화면이 "이어서 하기"를 보인다
  readonly existing: Existing | undefined

  constructor(status: number, message: string, code?: string, existing?: Existing) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.existing = existing
  }
}

export interface Existing {
  id: number
  label: string
}

type AuthErrorListener = (error: ApiError) => void
let authErrorListener: AuthErrorListener | null = null

export function setAuthErrorListener(listener: AuthErrorListener | null): void {
  authErrorListener = listener
}

export interface RequestOptions {
  method?: HttpMethod
  body?: unknown
  query?: Record<string, string | number | undefined>
  // 로그인 요청처럼 401이 정상적인 응답인 경우 false로 둔다.
  notifyAuthError?: boolean
  // 오래 걸리는 요청(Agent 질문)을 화면에서 그만 기다릴 때 쓴다
  signal?: AbortSignal
}

function buildUrl(path: string, query: RequestOptions['query']): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== undefined && value !== '') {
      params.set(key, String(value))
    }
  }
  const search = params.toString()
  return `/api${path}${search ? `?${search}` : ''}`
}

const FALLBACK_MESSAGES: Record<number, string> = {
  401: '로그인이 필요합니다.',
  403: '권한이 없습니다.',
  404: '대상을 찾을 수 없습니다.',
  409: '다른 데이터와 충돌합니다.',
  413: '파일이 너무 큽니다.',
  422: '입력값을 확인해 주세요.',
}

async function toApiError(response: Response): Promise<ApiError> {
  let message = FALLBACK_MESSAGES[response.status] ?? '요청을 처리하지 못했습니다.'
  let code: string | undefined
  let existing: Existing | undefined
  try {
    const body: unknown = await response.json()
    if (typeof body === 'object' && body !== null) {
      if ('detail' in body && typeof body.detail === 'string') {
        message = body.detail
      }
      if ('code' in body && typeof body.code === 'string') {
        code = body.code
      }
      if ('existing' in body && typeof body.existing === 'object' && body.existing !== null) {
        existing = body.existing as Existing
      }
    }
  } catch {
    // 본문이 JSON이 아니면 기본 문구를 쓴다.
  }
  return new ApiError(response.status, message, code, existing)
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const method = options.method ?? 'GET'
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (STATE_CHANGING.has(method)) {
    headers['X-CSRF-Protection'] = '1'
  }
  let body: string | FormData | undefined
  if (options.body instanceof FormData) {
    // 파일 업로드: Content-Type(경계 포함)은 브라우저가 정한다.
    body = options.body
  } else if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(options.body)
  }

  const response = await fetch(buildUrl(path, options.query), {
    method,
    headers,
    body,
    credentials: 'same-origin',
    signal: options.signal,
  })

  if (!response.ok) {
    const error = await toApiError(response)
    const isAuthError = error.status === 401 || error.code === PASSWORD_CHANGE_REQUIRED
    if (isAuthError && options.notifyAuthError !== false) {
      authErrorListener?.(error)
    }
    throw error
  }
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

// 이미지 등 JSON이 아닌 응답(GET 전용). 화면은 object URL로 <img>에만 쓴다.
export async function apiFetchBlob(path: string): Promise<Blob> {
  const response = await fetch(buildUrl(path, undefined), { credentials: 'same-origin' })
  if (!response.ok) {
    const error = await toApiError(response)
    if (error.status === 401 || error.code === PASSWORD_CHANGE_REQUIRED) {
      authErrorListener?.(error)
    }
    throw error
  }
  return response.blob()
}

export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : '서버에 연결하지 못했습니다.'
}
