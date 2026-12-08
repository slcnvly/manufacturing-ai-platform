import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { App as AntApp, ConfigProvider } from 'antd'
import koKR from 'antd/locale/ko_KR'
import dayjs from 'dayjs'
import 'dayjs/locale/ko'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import App from './App.tsx'
import { AuthProvider } from './auth/AuthProvider'

dayjs.locale('ko')

const queryClient = new QueryClient({
  defaultOptions: {
    // 401·403은 다시 시도해도 결과가 같으므로 재시도하지 않는다.
    queries: { retry: false, refetchOnWindowFocus: false },
  },
})

const rootElement = document.getElementById('root')
if (!rootElement) {
  throw new Error('root element not found')
}

// 저장 알림은 오른쪽 아래에 띄운다(위쪽의 단추와 검색 칸, 화면 내용을 가리지 않게)
const TOAST_STYLE = `
.ant-message { top: auto !important; bottom: 24px; left: auto !important; right: 24px; transform: none !important; width: auto !important; }
.ant-message .ant-message-notice-wrapper { text-align: right; }`

createRoot(rootElement).render(
  <StrictMode>
    <style>{TOAST_STYLE}</style>
    <ConfigProvider locale={koKR}>
      <AntApp>
        <QueryClientProvider client={queryClient}>
          <BrowserRouter>
            <AuthProvider>
              <App />
            </AuthProvider>
          </BrowserRouter>
        </QueryClientProvider>
      </AntApp>
    </ConfigProvider>
  </StrictMode>,
)
