// 현장 화면의 서버 호출. 마지막으로 응답을 받은 시각을 기억해 위쪽의 "연결됨 시:분"에 쓴다.
// 일정 간격으로 계속 부르지 않는다: 부르면 자동 로그아웃(입력 없이 30분)이 되지 않는다.
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { ApiError, apiFetch, errorMessage, type RequestOptions } from '../api/client'
import type { FieldSetup, JobDetail } from './types'

interface Link {
  ok: boolean
  at: Date | null
}

let link: Link = { ok: true, at: null }
const listeners = new Set<() => void>()

function setLink(next: Link) {
  link = next
  listeners.forEach((listener) => listener())
}

export function useLink(): Link {
  return useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => link,
  )
}

export async function fieldFetch<T>(path: string, options?: RequestOptions): Promise<T> {
  try {
    const result = await apiFetch<T>(path, options)
    setLink({ ok: true, at: new Date() })
    return result
  } catch (error) {
    // 서버가 답을 했으면(권한·입력 오류) 연결은 살아 있다
    setLink(error instanceof ApiError ? { ok: true, at: new Date() } : { ok: false, at: link.at })
    throw error
  }
}

export function useSetup() {
  return useQuery({ queryKey: ['field', 'setup'], queryFn: () => fieldFetch<FieldSetup>('/field/setup') })
}

const jobKey = (id: number) => ['field', 'job', id]

export function useJob(id: number) {
  return useQuery({ queryKey: jobKey(id), queryFn: () => fieldFetch<JobDetail>(`/field/jobs/${id}`) })
}

export interface Saver {
  saving: boolean
  // 마지막 저장이 실패한 이유(서버의 문구). 다시 누르면 지워진다
  failed: string | null
  // 저장이 되면 참. 저장 중에 또 부르면 아무것도 하지 않는다(두 번 누름 막기)
  run: (action: () => Promise<unknown>) => Promise<boolean>
  clear: () => void
}

export function useSaver(): Saver {
  const busy = useRef(false)
  const [saving, setSaving] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)
  const run = useCallback(async (action: () => Promise<unknown>) => {
    if (busy.current) return false
    busy.current = true
    setSaving(true)
    setFailed(null)
    try {
      await action()
      return true
    } catch (error) {
      setFailed(errorMessage(error))
      return false
    } finally {
      busy.current = false
      setSaving(false)
    }
  }, [])
  const clear = useCallback(() => setFailed(null), [])
  return { saving, failed, run, clear }
}

// 작업 한 건을 바꾸는 요청. 응답이 곧 새 내용이라 다시 읽지 않는다. 오늘 작업 목록은 다시 읽게 한다.
export function useJobRequest(jobId: number) {
  const client = useQueryClient()
  return useCallback(
    async (method: 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) => {
      const detail = await fieldFetch<JobDetail>(`/field/jobs/${jobId}${path}`, { method, body })
      client.setQueryData(jobKey(jobId), detail)
      void client.invalidateQueries({ queryKey: ['field', 'today'] })
      return detail
    },
    [client, jobId],
  )
}

// 응답을 받은 뒤 지난 시간(초). 일하는 중인 사람의 시간을 화면에서만 흐르게 한다(서버를 부르지 않는다).
export function useTicking(serverTime: string): number {
  const [tick, setTick] = useState({ of: serverTime, seconds: 0 })
  useEffect(() => {
    const begun = Date.now()
    const timer = setInterval(() => setTick({ of: serverTime, seconds: Math.floor((Date.now() - begun) / 1000) }), 10_000)
    return () => clearInterval(timer)
  }, [serverTime])
  return tick.of === serverTime ? tick.seconds : 0
}

export function useStoreJob() {
  const client = useQueryClient()
  return useCallback(
    (detail: JobDetail) => {
      client.setQueryData(jobKey(detail.id), detail)
      void client.invalidateQueries({ queryKey: ['field', 'today'] })
    },
    [client],
  )
}
