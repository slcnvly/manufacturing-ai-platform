// 저장하지 않은 값이 있으면 나가기 전에 묻는다 (PRC-01, QTE-03).
// - 화면 안의 이동과 브라우저의 뒤로 가기: 이 앱의 확인 창이 뜬다.
// - 새로 고침과 탭 닫기: 브라우저의 확인 창이 뜬다(글은 브라우저가 정한다).
// 라우터는 막는 것을 하나만 받으므로 여기 한 곳에서 막고, 화면은 useLeaveGuard로 "저장 안 한 것이 있는가"만 알린다.
import { Button, Flex, Modal, Typography } from 'antd'
import { useEffect, useRef, type ReactNode } from 'react'
import { useBlocker } from 'react-router'

const checks = new Set<() => boolean>()
const unsaved = () => [...checks].some((check) => check())

export function useLeaveGuard(check: () => boolean): void {
  const latest = useRef(check)
  useEffect(() => {
    latest.current = check
  })
  useEffect(() => {
    const ask = () => latest.current()
    checks.add(ask)
    return () => {
      checks.delete(ask)
    }
  }, [])
}

// 저장하지 않고 나갈지 묻는 창. 화면 이동과 입력 창의 취소가 함께 쓴다. 큰 단추는 "계속 입력"이다
export function LeaveDialog({ open, onStay, onLeave }: { open: boolean; onStay: () => void; onLeave: () => void }) {
  return (
    <Modal open={open} centered width={480} title="저장하지 않은 값이 있습니다" footer={null} onCancel={onStay} zIndex={2000} destroyOnHidden>
      <Flex vertical gap={16}>
        <Typography.Text>지금 나가면 넣은 값이 사라집니다.</Typography.Text>
        <Flex gap={12} justify="end" wrap>
          <Button size="large" onClick={onLeave}>
            저장하지 않고 나가기
          </Button>
          <Button size="large" type="primary" onClick={onStay}>
            계속 입력
          </Button>
        </Flex>
      </Flex>
    </Modal>
  )
}

export function LeaveGuard({ children }: { children: ReactNode }) {
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) => (currentLocation.pathname !== nextLocation.pathname || currentLocation.search !== nextLocation.search) && unsaved(),
  )
  useEffect(() => {
    const ask = (event: BeforeUnloadEvent) => {
      if (unsaved()) event.preventDefault()
    }
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [])
  return (
    <>
      {children}
      <LeaveDialog open={blocker.state === 'blocked'} onStay={() => blocker.reset?.()} onLeave={() => blocker.proceed?.()} />
    </>
  )
}
