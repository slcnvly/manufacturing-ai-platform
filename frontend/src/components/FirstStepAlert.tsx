// 이 일보다 먼저 끝내야 하는 일의 안내와 그 화면으로 가는 단추(QTE-02, QTE-03, PRC-01).
// 말과 주소는 서버가 준다(회사 견적 도구의 first_step). 막히는 단추를 누르기 전에 미리 알려 준다.
import { Alert, Button } from 'antd'
import { useNavigate } from 'react-router'

export interface FirstStep {
  message: string
  link: string
  action: string
}

export function FirstStepAlert({ step, canGo = true }: { step: FirstStep; canGo?: boolean }) {
  const navigate = useNavigate()
  return (
    <Alert
      type="warning"
      showIcon
      data-testid="first-step"
      title={step.message}
      action={
        canGo ? (
          <Button size="small" type="primary" onClick={() => void navigate(step.link)}>
            {step.action}
          </Button>
        ) : undefined
      }
    />
  )
}
