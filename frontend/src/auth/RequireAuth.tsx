import { Navigate, Outlet, useLocation } from 'react-router'
import { useAuth } from './context'

export const CHANGE_PASSWORD_PATH = '/change-password'

// 로그인하지 않았으면 로그인 화면으로, 비밀번호 변경이 필요하면 변경 화면으로 보낸다.
// 화면 이동은 편의 기능이며 실제 검사는 백엔드가 한다.
export function RequireAuth() {
  const { me } = useAuth()
  const location = useLocation()

  if (me === null) {
    return <Navigate to="/login" replace state={{ from: location.pathname }} />
  }
  if (me.must_change_password && location.pathname !== CHANGE_PASSWORD_PATH) {
    return <Navigate to={CHANGE_PASSWORD_PATH} replace />
  }
  return <Outlet />
}
