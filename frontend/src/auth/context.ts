import { createContext, useContext } from 'react'
import type { Me } from '../api/types'

export interface AuthState {
  me: Me | null
  setMe: (me: Me | null) => void
  refresh: () => Promise<void>
  logout: () => Promise<void>
}

export const AuthContext = createContext<AuthState | null>(null)

export function useAuth(): AuthState {
  const value = useContext(AuthContext)
  if (value === null) {
    throw new Error('useAuth must be used inside AuthProvider')
  }
  return value
}

// 로그인된 화면(RequireAuth 아래)에서만 쓴다.
export function useMe(): Me {
  const { me } = useAuth()
  if (me === null) {
    throw new Error('useMe must be used inside RequireAuth')
  }
  return me
}
