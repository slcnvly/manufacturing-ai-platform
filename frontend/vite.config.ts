import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig(({ command }) => {
  // 백엔드 주소는 브라우저 코드에 넣지 않고, 개발 서버 proxy 설정에서만 사용한다.
  // VITE_ 접두사를 붙이지 않으므로 브라우저 번들에 포함되지 않는다.
  const apiProxyTarget = process.env.API_PROXY_TARGET
  if (command === 'serve' && !apiProxyTarget) {
    throw new Error('API_PROXY_TARGET is required (e.g. http://backend:8000)')
  }

  return {
    plugins: [react()],
    // 같은 소스로 개발 서버를 둘 띄울 때(테스트 전용 스택) 미리 묶기 캐시가 겹치지 않게 따로 둘 수 있다.
    ...(process.env.VITE_CACHE_DIR ? { cacheDir: process.env.VITE_CACHE_DIR } : {}),
    server: {
      // 컨테이너 안에서는 0.0.0.0으로 수신해야 Docker 포트 포워딩이 접근할 수 있다.
      host: '0.0.0.0',
      port: 5173,
      strictPort: true,
      // 파일 변경 감지가 안 되는 환경용. USE_POLLING=true일 때만 켠다(기본값 꺼짐).
      watch: { usePolling: process.env.USE_POLLING === 'true' },
      proxy: apiProxyTarget
        ? {
            // /api/health → (접두사 제거) → 백엔드의 /health
            '/api': {
              target: apiProxyTarget,
              changeOrigin: true,
              rewrite: (path) => path.replace(/^\/api/, ''),
            },
          }
        : undefined,
    },
  }
})
