import { MutationCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App as AntApp, ConfigProvider } from 'antd'
import koKR from 'antd/locale/ko_KR'
import dayjs from 'dayjs'
import 'dayjs/locale/ko'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { createBrowserRouter, RouterProvider } from 'react-router'
import App from './App.tsx'
import { AuthProvider } from './auth/AuthProvider'
import { CASE_KEY } from './components/currentCase'
import { LeaveGuard } from './components/leaveGuard'
import { CompanyTitle } from './layout/CompanyBrand'

dayjs.locale('ko')

const queryClient: QueryClient = new QueryClient({
  // 무엇이든 저장하면 주문의 진행 띠(components/currentCase.ts)를 다시 읽는다
  mutationCache: new MutationCache({
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: CASE_KEY }),
  }),
  defaultOptions: {
    // 401·403은 다시 시도해도 결과가 같으므로 재시도하지 않는다.
    queries: { retry: false, refetchOnWindowFocus: false },
  },
})

const rootElement = document.getElementById('root')
if (!rootElement) {
  throw new Error('root element not found')
}

// 브라우저 기본 바깥 여백을 없앤다(머리띠와 바탕이 창 끝까지 닿게)
const PAGE_STYLE = 'body { margin: 0; }'

// 저장 알림은 오른쪽 아래에 띄운다(위쪽의 단추와 검색 칸, 화면 내용을 가리지 않게)
const TOAST_STYLE = `
.ant-message { top: auto !important; bottom: 24px; left: auto !important; right: 24px; transform: none !important; width: auto !important; }
.ant-message .ant-message-notice-wrapper { text-align: right; }`

// 손가락으로 누르는 기기(스마트패드)에서는 작은 단추를 키운다. 마우스를 쓰는 PC는 그대로다
const TOUCH_STYLE = `
@media (pointer: coarse) {
  .ant-btn:not(.ant-btn-icon-only) { min-height: 40px; }
  .ant-switch::before { content: ''; position: absolute; inset: -9px 0; }
}`

// 주소마다의 화면은 App이 정한다. 나가기 전에 묻기(뒤로 가기 포함)는 이 방식의 라우터에서만 된다
const router = createBrowserRouter([
  {
    path: '*',
    element: (
      <AuthProvider>
        <LeaveGuard>
          <App />
        </LeaveGuard>
      </AuthProvider>
    ),
  },
])

createRoot(rootElement).render(
  <StrictMode>
    <style>{PAGE_STYLE + TOAST_STYLE + TOUCH_STYLE}</style>
    <ConfigProvider locale={koKR}>
      <AntApp>
        <QueryClientProvider client={queryClient}>
          <CompanyTitle />
          <RouterProvider router={router} />
        </QueryClientProvider>
      </AntApp>
    </ConfigProvider>
  </StrictMode>,
)
