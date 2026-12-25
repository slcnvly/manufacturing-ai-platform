# 이 브랜치의 회사: 경동글로벌텍 (`kyungdong`)

CLAUDE.md(공통 규칙)에 더해 이 브랜치에서 따르는 규칙이다. 이 파일은 `kyungdong` 브랜치에만 있다(main에는 없다).
2026-12-10에 CLAUDE.md에서 이 회사에 해당하는 줄을 옮겨 왔다(내용은 그대로, 날짜와 승인 근거 포함).

## 문서와 기록
- 요구사항: docs/kyungdong/requirements.md. 결정 기록: docs/kyungdong/decisions-for-pm.md.
- 데이터가 먼저 온 회사다. 이 회사를 먼저 완성한다(PM 미팅 결과, 사용자 전달 2026-11-21).
- 이 브랜치의 문서·화면·코드에 다른 회사의 이름을 쓰지 않는다(CI의 브랜치 범위 검사가 본다).
- 두 회사를 함께 다루는 내부 문서(결정 기록 모음, Agent 설계, 브랜치 나누기)는 main의 docs/ 바로 아래에만 있다. 이 브랜치에는 없다.

## 실제 자료
- 경동글로벌텍 자료(`~/reference-data/kyungdong/`, `~/reference-data/cad-sample-01/`)는 Claude Code 열람·분석과 OpenAI API 전송을 허용한다(PM 승인 2026-11-11). OpenAI 외의 외부 서비스로 보내려면 먼저 묻는다.
  - Autodesk로 실제 도면을 보내는 것은 2026-12-25 PM 확인(사용자 전달). 도면 인식 비교에만 쓰고, 파일 이름은 보내지 않는다(docs/kyungdong/decisions-for-pm.md "Autodesk 비교").
- 기초데이터 양식의 **구조**(시트 이름, 헤더, 필수 표시, 코드목록 선택지), 사업계획서의 쪽 번호·요약(docs/kyungdong/), docs/kyungdong-baseline.md는 커밋할 수 있다. 데이터 행, 설계안(하늘색) 행, 이 회사 고유 메모·수치, 도면 파일·파일명, 계획서 원문을 길게 옮긴 것은 커밋하지 않는다(사용자 승인 2026-11-11, 2026-11-21).
- 현업에게 보내는 데이터 요청 문서는 실제 데이터가 들어가므로 저장소 밖 `~/kd-requests/`에 두고 커밋하지 않는다.
- 2026-11-21 이전의 데이터 출처 등급 이름 `reference`는 이 회사의 실제 데이터를 뜻했다(지금은 `real`).

## 실행과 배포
- 개발 환경: `scripts/dev.sh up kyungdong synthetic`(실제 자료는 `real`, 켜기 전에 백업). 환경 값은 deploy/kyungdong/.
- 브라우저 자동 테스트 묶음: frontend/e2e/companies/kyungdong/. 결과는 `~/e2e-results/kyungdong/`.
- 배포는 이 브랜치에서 한다. 순서는 docs/kyungdong/deploy-aws.md.
