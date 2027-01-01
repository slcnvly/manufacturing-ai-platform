// 같은 것이 이미 있어서 서버가 만들지 않았을 때 묻는 창 (QTE-03, PRC-01).
// 큰 단추는 "이미 있는 것 열기"다. 새로 만들기는 사람이 골라야 한다.
import { Button, Flex, Modal, Typography } from 'antd'
import { ApiError } from '../api/client'

export function alreadyExists(error: unknown): ApiError | null {
  return error instanceof ApiError && error.existing !== undefined ? error : null
}

export function AlreadyExistsModal({ error, openLabel, makeLabel, making, onOpen, onMake, onClose }: {
  error: ApiError | null
  openLabel: string
  makeLabel: string
  making: boolean
  onOpen: (id: number) => void
  onMake: () => void
  onClose: () => void
}) {
  return (
    <Modal open={error !== null} title="이미 있습니다" footer={null} onCancel={onClose} zIndex={1500} destroyOnHidden>
      <Flex vertical gap={16}>
        <Typography.Text>{error?.message}</Typography.Text>
        <Flex gap={8} justify="end" wrap>
          <Button onClick={onClose}>취소</Button>
          <Button loading={making} onClick={onMake}>
            {makeLabel}
          </Button>
          <Button type="primary" disabled={making} onClick={() => error?.existing && onOpen(error.existing.id)}>
            {openLabel}
          </Button>
        </Flex>
      </Flex>
    </Modal>
  )
}
