# 작업 T2: V1 기반 구성 — 인증·권한·감사 로그·45개 메뉴 골격

## 목표
이후 모든 업무 모듈이 올라갈 공통 기반을 만든다.
관련 요구사항: ADM-01(사용자 관리), ADM-02(로그 관리) 실구현, 나머지 43개 기능은 메뉴와 "준비 중" 화면만.
업무 테이블(품목, LOT, 재고 등)은 이번 작업에서 만들지 않는다.

## 브랜치
feat/t2-foundation (main에서 분기)

## 유지
Walking Skeleton의 구조, 테스트 DB 안전장치, CI, 검사 도구, UID 처리, CLAUDE.md 규칙은 그대로 유지한다.

## 1. DB 이미지
- db, db-test, CI의 PostgreSQL을 pgvector/pgvector:pg16으로 바꾼다(같은 PostgreSQL 16이라 기존 pgdata 볼륨을 그대로 쓴다).
- migration으로 CREATE EXTENSION IF NOT EXISTS vector 를 실행한다.
- 기존 "테이블이 alembic_version뿐" 테스트는 "이번 작업에서 정의한 테이블 목록과 정확히 일치" 테스트로 바꾼다.
- 기존 개발 DB가 pgdata를 유지한 채 정상 기동하는지 확인한다(down -v 금지).

## 2. 인증 (세션 쿠키 방식)
- 허용 의존성 추가: pwdlib[argon2] (비밀번호 해싱). 그 외는 먼저 묻는다.
- users: id, login_id(고유), display_name, password_hash, role, is_active, created_at, updated_at, created_by, updated_by
- sessions: id, 토큰의 SHA-256 해시(원문 토큰은 저장하지 않음), user_id, created_at, expires_at, last_seen_at, revoked_at
- 쿠키: HttpOnly, SameSite=Lax, Path=/, Secure는 설정값(개발 http에서는 false). 유휴 만료와 절대 만료 시간은 설정값.
- API: POST /auth/login, POST /auth/logout, GET /auth/me
- 로그인 실패 메시지는 아이디 존재 여부를 드러내지 않는 하나의 문구로 통일한다.
- CSRF 방어: 상태를 바꾸는 요청(POST/PUT/PATCH/DELETE)은 사용자 정의 헤더 X-CSRF-Protection: 1 이 없으면 거부한다. CORS는 열지 않는다.
- 첫 관리자 생성: CLI 명령(python -m app.cli create-admin)으로 만들고 비밀번호는 대화형 입력으로 받는다.
  기본 비밀번호나 코드에 하드코딩된 계정을 만들지 않는다. README에 절차를 적는다.
- 비밀번호, 토큰, password_hash는 로그·응답·감사 로그 어디에도 남기지 않는다.

## 3. 역할과 권한
- 역할: admin, estimator(영업·견적), production(생산·품질), logistics(입고·출하), viewer
  (원터치 실제 조직 확인 전 임시 역할. 권한표는 한 파일에 모아 나중에 쉽게 바꿀 수 있게 한다)
- 상위 메뉴 10개 × 역할별 읽기/쓰기 권한표를 한 모듈에 정의한다.
- 권한 검사는 백엔드에서 한다. 프런트의 메뉴 숨김은 편의 기능일 뿐이다.

## 4. 감사 로그 (ADM-02)
- audit_logs: occurred_at, actor_user_id(없을 수 있음), action, target_type, target_id, before(JSONB), after(JSONB), client_ip, request_id
- 기록 대상: 로그인 성공·실패, 로그아웃, 사용자 생성·수정·비활성화, 권한 변경
- 추가 전용(append-only): 수정·삭제 API를 만들지 않는다. before/after에서 민감 필드는 제외한다.
- 업무 변경을 같은 transaction 안에서 기록하는 공통 함수를 만들어, 이후 모듈이 재사용하게 한다.
- API: GET /admin/audit-logs (기간·사용자·action 필터, 페이지네이션, admin만)

## 5. 사용자 관리 (ADM-01)
- API: GET/POST/PATCH /admin/users (admin만). 삭제 대신 비활성화. 자기 자신의 비활성화·권한 강등은 거부.

## 6. 데이터 환경 표시
- 설정값 DATA_ENVIRONMENT (현재 synthetic). /auth/me 응답에 포함하고, 화면 상단에 "가상 데이터 환경" 표시를 항상 보여준다.

## 7. 프런트엔드
- 허용 의존성 추가: react-router, antd, @ant-design/icons, @tanstack/react-query. 그 외는 먼저 묻는다.
- antd 한국어 locale 적용.
- 로그인 화면, 로그아웃, 로그인하지 않으면 로그인 화면으로 이동, 401 응답 시 로그인 화면으로 이동.
- 레이아웃: 좌측 10개 상위 메뉴와 45개 하위 메뉴. 역할에 따라 권한 없는 메뉴는 숨긴다.
- 메뉴 정의는 frontend/src/features.json 한 파일(ID, 상위 메뉴, 기능명, V1 수준, 경로)을 기준으로 한다.
- 사용자 관리·로그 관리 화면은 실제 동작. 나머지 43개는 기능명, 요구사항 ID, V1 수준, "준비 중"을 보여주는 공통 화면.
- 모든 상태 변경 요청에 X-CSRF-Protection 헤더를 붙이는 공통 fetch 함수를 만든다.

## 8. 요구사항 동기화 검사
- scripts/check_features_sync.py: docs/onetouch/requirements.md 표의 기능 ID 45개와 frontend/src/features.json의 ID가 정확히 일치하는지 검사한다.
- CI에 이 검사 단계를 추가한다.

## 9. 테스트 (실제 PostgreSQL)
- 로그인 성공, 잘못된 비밀번호, 존재하지 않는 아이디(두 실패의 응답이 동일한지), 비활성 사용자 로그인 거부
- 세션 만료·로그아웃 후 토큰 재사용 거부, DB에 토큰 원문이 저장되지 않음
- CSRF 헤더 없는 POST 거부
- 역할별 권한: viewer가 /admin/users 접근 시 403 (부정 테스트)
- 감사 로그: 사용자 생성 시 기록됨, before/after에 password_hash 없음, 로그인 실패 기록에 입력 비밀번호 없음
- 자기 자신 비활성화 거부
- vector 확장 존재, 테이블 목록 일치
- caplog로 비밀번호·토큰이 로그에 없음을 검증

## 10. 노트북 메모리 제약
- 개발 노트북 RAM이 작다(WSL 약 5GB). 오래 걸리거나 무거운 명령은 백그라운드로 실행하고 로그로 진행 상황을 확인한다.

## 진행 방식
1. 계획(파일 목록, 테이블 정의, API 목록, 추가 패키지 버전)을 먼저 보여주고 확인을 받는다.
2. 구현 후 기존 검증(health, DB 중지·복구, 깨끗한 clone 재현)과 위 테스트, CI 동기화 검사를 실행한다.
3. 브라우저에서 확인할 항목(로그인, 메뉴 45개, 역할별 메뉴 차이, 사용자 생성 후 로그 관리에 기록)을 목록으로 정리해 준다.
4. 보고는 [실행해 확인함] / [실행하지 못함] / [GitHub Actions 미검증] 구분. 커밋 후 push 허락을 요청한다.
