import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Result, Spin } from 'antd'
import { useCallback, useEffect, useMemo, type ReactNode } from 'react'
import { ApiError, apiFetch, setAuthErrorListener } from '../api/client'
import type { Me } from '../api/types'
import { setCompanyWords } from './companyWords'
import { AuthContext, type AuthState } from './context'

const ME_KEY = ['auth', 'me'] as const

async function fetchMe(): Promise<Me | null> {
  try {
    const me = await apiFetch<Me>('/auth/me', { notifyAuthError: false })
    setCompanyWords(me)
    return me
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) {
      return null
    }
    throw error
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const query = useQuery({ queryKey: ME_KEY, queryFn: fetchMe, staleTime: Infinity, retry: false })

  const setMe = useCallback(
    (me: Me | null) => {
      // 사용자가 바뀌면 이전 사용자의 화면 데이터를 남기지 않는다.
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== ME_KEY[0] })
      if (me !== null) setCompanyWords(me)
      queryClient.setQueryData(ME_KEY, me)
    },
    [queryClient],
  )

  const refresh = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ME_KEY })
  }, [queryClient])

  const logout = useCallback(async () => {
    try {
      await apiFetch<void>('/auth/logout', { method: 'POST', notifyAuthError: false })
    } finally {
      setMe(null)
    }
  }, [setMe])

  // 어떤 API든 401이면 로그인 화면으로(me=null → RequireAuth가 이동),
  // 비밀번호 변경 필요(403)이면 me를 다시 읽어 비밀번호 변경 화면으로 보낸다.
  useEffect(() => {
    setAuthErrorListener((error) => {
      if (error.status === 401) {
        setMe(null)
      } else {
        void refresh()
      }
    })
    return () => setAuthErrorListener(null)
  }, [setMe, refresh])

  const value = useMemo<AuthState>(
    () => ({ me: query.data ?? null, setMe, refresh, logout }),
    [query.data, setMe, refresh, logout],
  )

  if (query.isPending) {
    return <Spin fullscreen description="불러오는 중…" />
  }
  if (query.isError) {
    return (
      <Result
        status="error"
        title="서버에 연결하지 못했습니다."
        extra={<Button onClick={() => void query.refetch()}>다시 시도</Button>}
      />
    )
  }
  return <AuthContext value={value}>{children}</AuthContext>
}
