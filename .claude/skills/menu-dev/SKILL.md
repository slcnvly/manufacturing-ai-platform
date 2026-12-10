---
name: menu-dev
description: 요구사항 ID 하나를 Backend → API 검증 → Frontend → synthetic QA → 데이터 요구 도출 → 데이터 요청 템플릿 갱신 → 완료 보고 순서로 개발하거나, 요구사항 변경 시 영향 분석·수정·회귀 테스트를 한다. 메뉴(기능) 개발이나 기존 메뉴 수정 요청에 사용.
argument-hint: <요구사항ID> [신규|변경 "변경 내용"]
arguments: [req_id, mode, change]
---

# 메뉴 개발 절차 (/menu-dev)

대상: **$req_id**, 모드: **$mode** (비어 있으면 신규), 변경 내용: $change

전체 인자: $ARGUMENTS

이 절차는 CLAUDE.md와 회사별 요구사항 문서(docs/<회사>/requirements.md)를 전제로 한다. 하위 Agent는 만들지 않는다.
`<회사>`는 지금 브랜치의 회사 코드다(`.env.example`의 `COMPANY`).
**각 단계의 통과 조건을 실제로 실행해 확인한 뒤에만 다음 단계로 간다.** 실패하면 그 단계에서 고치고,
고칠 수 없으면 멈추고 보고한다. 실행하지 않은 검사를 통과했다고 쓰지 않는다.

## 공통 명령 (컨테이너 안에서만 실행)

```
docker compose exec -T backend sh -c 'ruff check . && ruff format --check . && mypy app tests alembic simulator data_requests'
docker compose exec -T backend pytest -q                      # 전체 회귀
docker compose exec -T backend pytest -q tests/test_<대상>.py  # 대상만
docker compose exec -T frontend sh -c 'npm run lint && npm run typecheck && npm run build'
docker run --rm --user "$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD":/repo:ro -w /repo \
  python:3.12-slim sh -c 'python -m unittest discover -s scripts -p "test_*.py" && python scripts/check_branch_scope.py && python scripts/check_features_sync.py && python scripts/check_company_words.py'
```

호스트에서 python·uv·node로 검사를 실행하지 않는다(CLAUDE.md "작업 환경").

메모리가 작은 노트북(WSL 약 5GB)이므로 무거운 명령은 하나씩 실행한다.

## 0. 어느 브랜치에서 하나 (CLAUDE.md "브랜치")

먼저 바꿀 파일이 공통인지 회사 전용인지 가른다. 한 메뉴의 일이 둘로 갈리면 PR도 둘로 나눈다.

| 바꿀 것 | 작업 브랜치를 따는 곳 | PR이 가는 곳 |
|---|---|---|
| 공통 코드(모델·migration·공통 API·공통 화면·공통 테스트·`backend/data_requests/`) | main | main |
| 회사 전용(회사 프로필·회사 모듈·회사 화면·회사 가상 데이터·회사 테스트·회사 e2e·`docs/<회사>/`) | 그 회사 브랜치 | 그 회사 브랜치 |

- 공통 변경이 main에 들어간 뒤 회사 브랜치마다 내려보낸다: 회사 브랜치에서 딴 작업 브랜치에서 `scripts/sync_from_main.sh` → 검사 → 그 회사 브랜치로 가는 PR. 회사 전용 변경은 그 위에 얹는다.
- main에서는 화면을 띄울 회사가 없다. 공통 변경의 통과 조건은 main에서 백엔드 전체·프런트 검사(테스트 전용 회사)이고, 화면 확인과 브라우저 자동 테스트는 내려보낸 회사 브랜치에서 한다. 공통 화면을 바꿨으면 회사 브랜치 **모두**에서 e2e를 돌린다.
- 6·7·8단계의 회사 문서(`docs/<회사>/…`)는 회사 브랜치에서 고친다.

## 모드 판단

- `신규`(기본): 0단계로 브랜치를 정한 뒤 1~8단계를 순서대로.
- `변경`: 먼저 "변경 모드"를 수행한 뒤 영향을 받는 단계만 다시 거친다. 마지막에 전체 회귀 테스트는 생략하지 않는다.

## 1. 요구사항 확인

다음을 표로 정리해 사용자에게 보여준다. 모르는 값은 [가정] 또는 [확인 필요]로 표시하고, 업무 해석에 영향을 주면 멈추고 결정을 요청한다.

- ID, 상위 메뉴, 기능명, V1 수준(A/B/C), 현재 상태 — docs/<회사>/requirements.md
- 역할·권한 — backend/app/permissions.py의 PERMISSIONS(메뉴 코드 = ID 앞 3글자). 읽기/쓰기 역할 목록
- 입력·출력(API, 화면), 데이터 출처 등급(synthetic/real)
- 완료 조건(이번 작업에서 "V0.5 시연 가능" 또는 "V1 완료"로 표시할 수 있는 기준)
- 의존 메뉴·데이터(기준정보, 다른 기능의 테이블)
- 업무 규칙 값(단가, 비율, 판정 기준, 코드 체계)은 하드코딩하지 않고 설정 또는 기준정보 테이블에 둔다

통과 조건: 범위가 요구사항 ID 안에 있고, 새 메뉴·새 ID를 만들지 않으며, 미결정 업무 규칙이 [가정]으로 표시됨.

## 2. Backend

- 모델: backend/app/models.py. 금액·소수 수량은 `Numeric`/`Decimal`, `float` 금지. 시각은 DB `now()`.
- migration: backend/alembic/versions/에 새 번호. 파괴적 변경(컬럼 삭제·타입 축소)은 승인 전 금지.
  tests/test_migration.py의 EXPECTED_TABLES, tests/conftest.py의 TRUNCATE 목록을 함께 갱신.
- 업무 로직은 라우터와 분리한 모듈에 두어 단위 테스트가 가능하게 한다.
- 입력 검증: pydantic 모델, 문자열 앞뒤 공백·길이, 음수·경계.
- 권한: 모든 엔드포인트에 `Depends(require_permission("<메뉴>", "read"|"write"))`.
- 감사 로그: 상태 변경은 같은 transaction에서 `app.audit.record_audit()`. before/after는 명시적 필드 목록.
  키 이름에 password/token/secret/hash가 들어가면 자동 제거되므로 필요한 키는 다른 이름을 쓴다.
- 로그: 예외는 클래스 이름 + 고정 문구만.
- 단위 테스트: 정상 경로와 실패 경로를 함께. 테스트 이름이나 docstring에 요구사항 ID.

통과 조건: ruff·format·mypy 통과, 대상 테스트 통과, `test_models_match_migration` 통과.

## 3. API 검증

TestClient(실제 PostgreSQL 테스트 DB)로 다음을 모두 테스트한다.

- 성공 응답의 상태 코드와 본문
- 실패 응답: 400/404/409/413/422 등 업무상 거부, 오류 문구
- 입력 검증: 필수 누락, 형식 오류, 경계값
- 권한: 쓰기 권한 없는 역할(예: viewer)의 403, 로그인 안 함 401, CSRF 헤더 없음 403 — **부정 테스트 필수**
- 데이터 무결성: 거부된 요청 후 DB가 바뀌지 않음, 고유 제약, 동시성(필요한 경우)
- 저장·계산 결과: DB에서 다시 읽어 값 비교(Decimal 정확 일치)
- 감사 로그 기록 여부와 민감 값 부재

통과 조건: 대상 테스트 + `tests/test_route_guards.py`(권한 검사 강제 테스트) + 전체 pytest 통과.

## 4. Frontend

- frontend/src/features.json의 **기존 경로**에 화면을 연결한다(App.tsx의 IMPLEMENTED). 새 경로·메뉴를 만들지 않는다.
- API 호출은 `src/api/client.ts`의 `apiFetch`만 사용(CSRF 헤더 자동). 응답 타입은 `src/api/types.ts`.
- 로딩·빈 상태·오류 상태를 모두 표시한다. 권한 없는 동작 버튼은 숨기되 백엔드 검사에 의존한다.
- 입력 검증은 화면에서도 하되 최종 판단은 백엔드.
- synthetic 데이터는 "가상 데이터" 표시를 한다(행·화면 단위).

통과 조건: `npm run lint`, `npm run typecheck`, `npm run build` 통과. 브라우저 확인 항목 목록 작성.

## 5. Synthetic QA

- 생성기: backend/simulator/ 의 고정 시드 생성기. 생성 파일은 커밋하지 않는다(테스트에서 생성, 수동 확인용은 .gitignore 된 폴더).
- 사례: 정상, 필수 누락, 형식 오류, 중복, 권한 오류, 경계(상한 ±1).
- 브라우저 E2E 자동 테스트는 **승인된 경우에만**(V0.5: 보류, 사용자가 직접 확인).

통과 조건: 사례별 테스트 통과, 같은 시드로 같은 결과(결정성 테스트).

## 6. 데이터 요구 도출

이 메뉴가 쓰는 필드를 docs/<회사>/data-requirements/<데이터명>.md 에 추가·갱신한다(회사 브랜치에서). 필드마다:
이름, 유형, 필수 여부, 단위, 검증 규칙, 연결 키, 그리고 **[synthetic 가정]** 또는 **[회사 확인]** 표시.
회사에 확인할 질문을 함께 적는다.

통과 조건: 코드의 검증 규칙과 문서가 일치(필드 이름·필수 여부).

## 7. 데이터 요청 템플릿 갱신

역공학 설계(decisions.md 2026-11-21): 돌아가는 코드에서 회사에 요청할 데이터 템플릿을 뽑는다.
이 메뉴가 실제 데이터로 동작하려면 회사에서 받아야 하는 입력을 `backend/data_requests/specs.py`에 추가·갱신한다.

- 필드 이름·필수 여부·유형은 이 메뉴의 업로드·검증 코드 상수에서 가져온다(따로 적지 않는다).
- 예시 행은 synthetic 값만 쓴다. 실제 회사 값·파일명은 넣지 않는다.
- 필드 표가 있는 요청 문서(docs/<회사>/data-requests/, 이 폴더가 있는 회사 브랜치에서)를 생성 결과와 맞춘다.
  실제 데이터가 들어가는 요청 문서를 저장소 밖에 두는 회사는 `.claude/rules/company.md`의 위치를 따른다.
- 이 메뉴가 회사 데이터를 새로 요구하지 않으면 "요청 템플릿 변경 없음"과 이유를 완료 보고에 적는다.

통과 조건: 템플릿 생성 테스트 통과. 요청 문서 폴더가 있는 회사 브랜치에서는 `python -m data_requests.check_docs --docs ../docs/<회사>/data-requests`도 통과.

## 8. 완료 보고

다음을 보고하고 요구사항 문서(docs/<회사>/requirements.md, 회사 브랜치에서) 상태를 갱신한다(상태 값 정의를 따른다. 테스트로 입증되지 않으면 완료로 표시하지 않음).

- 요구사항 ID, 변경 파일
- 실제 동작 범위와 동작하지 않는 범위
- 실행한 명령과 결과(테스트 개수, 통과/실패)
- 남은 제한, 데이터 출처 등급, 재사용 가능한 부분
- 결정이 필요한 [가정] 목록, 브라우저 확인 항목

커밋 메시지에 요구사항 ID를 넣는다. push는 사용자 허락 후.

## 변경 모드

1. 영향 분석: `grep`으로 관련 모델·API·화면·테스트·다른 메뉴(같은 테이블을 쓰는 기능)를 찾아 목록으로 보고
2. 수정: 해당 단계(2~7) 규칙을 그대로 적용
3. 테스트 보강: 변경된 규칙의 정상·실패 경로 테스트 추가. 기존 테스트를 삭제하거나 약하게 바꾸지 않는다
   (요구사항이 바뀌어 기대값이 달라지는 경우만 수정하고, 보고에 명시)
4. 전체 회귀 테스트: 백엔드 전체 pytest + 프런트 검사 + 동기화 검사
5. 8단계 완료 보고에 "변경 전 → 변경 후"를 포함하고, 규칙 변경이면 그 회사의 결정 기록(docs/<회사>/decisions-for-pm.md)에 기록
