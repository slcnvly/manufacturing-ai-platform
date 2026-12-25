# 이 브랜치의 회사: 원터치 (`onetouch`)

CLAUDE.md(공통 규칙)에 더해 이 브랜치에서 따르는 규칙이다. 이 파일은 `onetouch` 브랜치에만 있다(main에는 없다).
2026-12-10에 CLAUDE.md에서 이 회사에 해당하는 줄을 옮겨 왔다(날짜와 승인 근거 포함).

## 문서와 기록
- 요구사항: docs/onetouch/requirements.md. 결정 기록: docs/onetouch/decisions-for-pm.md.
- 이 브랜치의 문서·화면·코드에 다른 회사의 이름을 쓰지 않는다(CI의 브랜치 범위 검사가 본다).
- 두 회사를 함께 다루는 내부 문서(결정 기록 모음, Agent 설계, 브랜치 나누기)는 main의 docs/ 바로 아래에만 있다. 이 브랜치에는 없다.
- 데이터 요청 문서(템플릿과 가상 샘플만)는 저장소에 커밋한다: docs/onetouch/data-requests/. 실제 값은 넣지 않는다.

## 실데이터 처리
- 원터치 실데이터는 저장소 밖 `~/onetouch-data/`에 보관한다. 저장소에 복사하거나 커밋하지 않는다.
- PM 승인(2026-11-10, 사용자 전달)으로 Claude Code가 그 파일을 열람·분석하는 것과 OpenAI API로 보내는 것을 허용한다(Claude Code가 읽는 것도 외부 AI 서비스 전송에 해당한다). OpenAI 외의 외부 서비스로 보내려면 먼저 묻는다.
  - Autodesk로 실제 도면을 보내는 것은 아직 허락되지 않았다. 사용자가 "PM 확인됨"이라고 하기 전에는 흉내 응답으로만 시험한다(사용자 지시 2026-12-25).
- 실제 자료가 도착하면 처리하기 전에 승인 범위와 민감정보(개인정보, 단가 등) 포함 여부를 다시 확인하고 기록한다. 범위가 불분명하면 열지 않고 사용자에게 묻는다.
  - 기록하는 곳: 이 브랜치의 docs/onetouch/decisions.md. (2026-12-10 이전 규칙은 "docs/decisions.md"였다. 그 문서는 두 회사를 함께 다뤄 main에만 남겼다.)
- 분석 결과로 바로 테이블을 바꾸지 않는다. 구조 분석·매핑 계획은 사용자가 요청할 때 별도 작업으로 한다.
- 승인 범위는 docs/onetouch/requirements.md 확인 필요 목록에 기록한다. (이전 규칙은 "docs/agent-design.md에도"였다. 그 문서는 main에만 있다. Agent에 보내는 범위가 바뀌면 main의 그 문서도 고친다.)
- 2026-11-21 이전의 데이터 출처 등급 이름 `onetouch`는 이 회사의 실데이터를 뜻했다(지금은 `real`).

## 실행과 배포
- 개발 환경: `scripts/dev.sh up onetouch synthetic`(실제 자료는 `real`, 켜기 전에 백업). 환경 값은 deploy/onetouch/.
- 브라우저 자동 테스트 묶음: frontend/e2e/companies/onetouch/. 결과는 `~/e2e-results/onetouch/`.
- 배포는 이 브랜치에서 한다. 서버는 아직 만들지 않는다(PM 답을 기다리는 중, 사용자 지시 2026-12-10).
