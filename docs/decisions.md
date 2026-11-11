# 기술 결정 기록

| 결정 | 이유 |
|---|---|
| Next.js 대신 React + Vite Single Page Application | 서버는 FastAPI 하나로 충분하고, 프런트엔드는 정적 SPA로 단순하게 유지한다. |
| 서버는 FastAPI 하나 | 서버가 하나면 배포·인증·로그 지점이 하나로 모여 초기 운영이 단순하다. |
| SQLAlchemy 2.x 동기 방식 + 동기 엔드포인트 | 비동기보다 코드가 단순하고 초급 개발자가 이해하기 쉽다. 현재 규모에서 성능 문제는 없다. |
| 테스트 전용 DB(`db-test`, 이름은 `_test`로 끝남, tmpfs) 분리 | 테스트가 개발 DB 데이터를 바꾸거나 지우지 않게 한다. |
| 테스트 DB 안전장치(`tests/safety.py`) | 빈 값, `_test`가 아닌 이름, DATABASE_URL과 같은 DB(호스트·포트·DB 이름 기준)면 접속 전에 실행을 거부한다. 통과 후 DATABASE_URL을 테스트 URL로 덮어써 어떤 경로로도 개발 DB를 건드리지 않게 한다. |
| 기동 시 fail fast, 실행 중 장애는 503 | migration이 적용되지 않은 API가 떠 있으면 안 되므로 기동 시 migration 실패는 즉시 종료한다. 정상 기동 후 DB가 잠깐 끊기는 것은 흔한 일이므로 프로세스는 유지하고 /health만 503을 반환하다가 자동 복구한다. |
| `pool_pre_ping=True`, 접속 timeout 3초 | DB 재시작 뒤 끊어진 풀 연결을 사용 전에 감지해 교체하고, DB가 응답하지 않을 때 요청이 오래 멈추지 않게 한다. |
| 호스트 포트는 127.0.0.1에만 바인딩 | 개발 DB와 API를 같은 네트워크의 다른 기기에 노출하지 않는다. 컨테이너 내부는 0.0.0.0으로 수신한다. |
| 개발 환경에서 Vite `/api` proxy 사용 | 브라우저 코드는 상대 경로만 사용해 백엔드 주소를 하드코딩하지 않는다. 운영 환경의 경로 구성은 추후 결정한다. |
| Node.js 26 LTS (`.nvmrc`=26, 이미지 `node:26-slim`) | 2026-10-28 Active LTS 진입, 지원 종료 2029-04-30 (nodejs.org Release schedule 확인). Node 24는 2026-10-20부터 Maintenance 단계라 새 프로젝트에는 26을 택했다. |
| uv 0.13.7 고정 | 작업 시작 시점(2026-11-05)의 최신 안정 버전. Dockerfile(`ghcr.io/astral-sh/uv:0.13.7`)과 GitHub Actions(`setup-uv` version)에 같은 버전을 쓴다. |
| 프런트엔드 린터는 Oxlint (create-vite 9.3.3 기본값) | create-vite에는 ESLint 옵션도 있지만(vitejs/vite PR #22638) 기본값은 Oxlint이며 ESLint 옵션은 향후 제거될 수 있다고 명시되어 있다. 템플릿 기본 TypeScript 7과의 조합 위험도 피하기 위해 템플릿 기본값을 그대로 따른다. |
| 템플릿은 공식 CLI `create-vite@9.3.3`으로 생성 | node:26 컨테이너에서 호스트 UID로 비대화형 실행. 이후 예시 화면·이미지·CSS를 제거하고 `strict: true`를 명시했다. |
| 컨테이너 사용자 UID/GID = 호스트 사용자 (`HOST_UID`/`HOST_GID` 빌드 인자) | bind mount에 생기는 파일(lock 파일, node_modules, 캐시)이 root 소유가 되지 않게 한다. |
| Python 가상환경은 이미지 안 `/opt/venv`에만 둔다 (volume 없음) | named volume을 쓰면 이미지 재빌드 후에도 예전 의존성이 남아 lock 파일과 실행 환경이 어긋난다. 의존성이 바뀌면 `docker compose up --build`. |
| node_modules는 bind mount 안에 두고 컨테이너 시작마다 `npm ci` | 항상 package-lock.json과 일치하게 한다. 시작 시간이 늘어나는 것은 감수한다. named volume은 개발 DB(`pgdata`) 하나뿐이다. |
| Compose는 `env_file` 대신 `environment:`에 `${VAR:?}`로 필요한 값만 전달 | .env가 없을 때도 `docker compose config` 검증이 가능하고, 서비스마다 받는 값이 명확하다. |
| Alembic 대상 URL은 `config.attributes`로 전달 (`set_main_option` 미사용) | ConfigParser가 `%`를 특수문자로 해석해 비밀번호에 따라 오류가 나는 것을 피한다. 실행 시 DB 이름만 로그에 남긴다. |
| (T1, QTE-01) DWG 변환은 LibreDWG `dwg2dxf`를 별도 프로세스로 실행하고, 변환 단계는 교체 가능하게 설계한다. 대안은 ODA File Converter(라이선스 확인 후) | T1 검증에서 고유 DWG 330개 중 327개(99.1%)가 변환·읽기에 성공했다. LibreDWG는 GPL이라 라이브러리로 링크하지 않는다. 변환기를 바꿔도 뒤 단계가 영향을 받지 않게 한다. (docs/spikes/cad-spike-01.md) |
| (T1, QTE-01) 도면 단위는 파일 값(`$INSUNITS`)을 신뢰하지 않고 업로드 시 사용자 확인(기본 mm). 치수 측정값 대비 표시값 비율로 보조 추정한다 | T1 자료의 83.5%가 단위 미설정(0 또는 없음)이었다. |
| (T1, QTE-01) 치수는 기하 측정값과 표시 텍스트를 모두 저장하고, 차이가 크면 "검토 필요"로 표시한다 | T1 자료의 치수 19.2%가 표시 텍스트를 덮어써 측정값과 다를 수 있다. |
| (T1, QTE-04) 부품표 재구성은 격자선 기반 방식으로 원터치 도면 확보 후 재검토한다 | 텍스트 좌표만으로 표를 재구성하는 실험은 0/3 실패였다. |
| (T1, QTE-01) CAD 처리 작업은 파일당 메모리 상한, 시간 제한, 실패 기록을 둔다 | T1에서 큰 도면 1개의 렌더링이 메모리 상한(2g)을 넘어 강제 종료됐다. 한 파일의 실패가 전체 처리를 멈추지 않게 한다. |
| (T2) DB 이미지 `pgvector/pgvector:0.8.7-pg16-trixie` (db, db-test, CI 동일) | `pg16` 태그는 Debian bookworm(glibc 2.36) 기반이라 기존 pgdata(postgres:16 trixie, glibc 2.41)와 collation 버전이 어긋난다. trixie 변형은 PostgreSQL 16.15, glibc 2.41로 기존과 같고 pgvector 버전도 고정된다. 전환 후 `datcollversion`과 `pg_database_collation_actual_version`이 모두 2.41로 일치함을 확인했다. |
| (T2, ADM-01) **세션 만료 판단의 기준 시각은 DB `now()` 하나로 통일** | 세션 생성 시각, `absolute_expires_at`(= 로그인 시점 `now()` + 절대 만료), 유휴 만료 비교(`last_seen_at >= now() - 유휴 시간`), 절대 만료 비교(`now() < absolute_expires_at`), `last_seen_at` 갱신, 감사 로그 `occurred_at`을 모두 SQL에서 `now()`로 처리한다. 앱 시계(`datetime.now()`)는 세션·감사 로그 판단에 쓰지 않는다. 앱 서버가 여러 대이거나 컨테이너 시계가 어긋나도 판단이 한 시계를 따르고, 테스트는 DB 값을 과거로 바꾸는 것만으로 만료를 재현할 수 있다. `now()`는 transaction 시작 시각이다. |
| (T2, ADM-01) 서버 세션 + HttpOnly 쿠키, DB에는 토큰 SHA-256만 저장 | 토큰은 `secrets.token_urlsafe(32)`. 로그아웃·비활성화·비밀번호 재설정 시 즉시 무효화하려면 서버 세션이 필요하다. 역할은 세션에 저장하지 않고 매 요청 users에서 읽어 권한 변경이 바로 반영된다. `last_seen_at`은 1분 이상 지났을 때만 갱신해 매 요청 UPDATE를 피한다. |
| (T2, ADM-01) CSRF: 사용자 정의 헤더 `X-CSRF-Protection: 1` + Origin 허용 목록, CSRF 토큰 방식은 쓰지 않음 | 교차 출처 요청은 CORS 사전 요청 없이 사용자 정의 헤더를 붙일 수 없고 CORS는 열지 않았다. Origin이 있으면 `ALLOWED_ORIGINS`와 정확히 일치해야 한다. SameSite=Lax 쿠키와 함께 이중 방어. |
| (T2, ADM-01) 비밀번호: pwdlib(argon2), NFKC 정규화 후 길이 검사·해싱, 15~128자, 조합 규칙·주기 변경 강제 없음 | NIST SP 800-63B-4 단일 인증 요소 기준. 정규화는 설정(생성·재설정·본인 변경·CLI)과 검증(로그인·현재 비밀번호 확인) 모두에서 같은 함수로 해 완성형/조합형 한글이 같은 비밀번호가 된다. 없는 아이디 로그인에도 더미 해시 검증을 해 응답 시간 차이를 줄인다. 유출 비밀번호 목록 대조는 미구현(확인 필요 목록). |
| (T2, ADM-01) 관리자 보호는 고정 번호 advisory lock(`pg_advisory_xact_lock`)으로 직렬화 | 두 관리자가 동시에 서로를 강등하는 경합을 행 잠금만으로는 막기 어렵다(서로 다른 행). lock을 잡은 뒤 요청자가 아직 활성 admin인지 다시 확인하므로 하나만 성공한다. |
| (T2, ADM-02) 감사 로그는 업무 변경과 같은 transaction에서 `record_audit()`로 기록, 스냅샷은 명시적 필드 목록 | 변경이 rollback되면 감사 로그도 함께 rollback된다. 민감 키 제거 함수는 보조 수단이다. 클라이언트가 보낸 `X-Request-ID`는 무시하고 서버가 생성한다. |
| (T2) API 문서(`/docs` 등)는 `API_DOCS_ENABLED`(코드 기본값 false)로만 공개 | 켜져 있을 때만 공개 허용 목록에 들어간다. 권한 검사 강제 테스트가 켜짐/꺼짐 두 경우를 모두 검사한다. |
| (T2) 권한 검사 강제 테스트는 `fastapi.routing.iter_route_contexts`로 경로를 나열 | FastAPI 0.162부터 `include_router`로 붙인 경로가 `app.routes`에 펼쳐지지 않는다(`_IncludedRouter`). 공개 함수로 prefix 포함 실제 경로를 얻고, 나열 결과가 비어서 통과하는 일이 없도록 별도 테스트로 확인한다. |

## 범위·방향 변경 기록

형식: 변경 전 → 변경 후 → 이유 → 출처

| 항목 | 변경 전 | 변경 후 | 이유 | 출처 |
|---|---|---|---|---|
| AI Agent 모델 | Claude API 또는 기타 LLM (저장소 문서에는 모델 결정이 기록되어 있지 않았음) | OpenAI API. 실제 API 호출은 별도 승인 전까지 하지 않는다 | PM 확정 지시 | PM 메일 2026-11-09 |
| ERP | V2 ERP 연계 (roadmap.md), INB-03 "ERP 동기화는 V1 CSV로 대체" | 자동 연계 없음. 데이터는 엑셀(.xlsx)로 받아 사용자가 업로드한다. 자동 연계는 PM 승인 전에는 개발 범위가 아니다 | 원터치에 ERP 자동 연계 수단이 없음 | PM 메일 2026-11-09 |
| MES | 보유 여부 확인 필요 | MES는 있으나 운영되지 않아 실제 설비·공정 데이터가 없다. 데이터 확보 방법은 PM 검토 중(requirements.md 확인 필요 목록) | PM 확인 | PM 메일 2026-11-09 |
| 일정 | V1 → V2 → V3 | V1 전에 V0.5 중간 점검을 추가한다. V0.5는 중간 점검용이며 V1의 45개 기능 범위를 줄이거나 바꾸지 않는다 | 이번 주 중간 점검 회의 | PM 메일 2026-11-09 |
| 작업 순서 | T2 다음 T3(기준정보·재고 원장·LOT) | V0.5 수직 흐름(MST-03 최소 + HUB-01 엑셀 수주 업로드 + HUB-02 수주 조회)을 먼저 하고, 재고 원장(INB-01 등)은 그다음 | 원터치에 요청하는 데이터(수주·BOM·견적서·CAD)와 바로 이어지고, 엑셀 업로드라는 실제 데이터 유입 경로를 먼저 검증할 수 있다 | PM 메일 2026-11-09 |
| 개발 방식 | 작업 문서별 개별 진행 | 메뉴 개발 Skill(`.claude/skills/menu-dev/`)로 Backend → API 검증 → Frontend → synthetic QA 순서를 고정하고, 요구사항 변경 시 같은 Skill로 수정·회귀 테스트한다. 복잡한 Agent 구조와 하위 Agent는 만들지 않는다 | 메뉴마다 같은 품질 기준과 절차를 반복 적용 | PM 메일 2026-11-09 |
| 원터치 실데이터 AI 처리 | PM·원터치 동의 확인 전에는 Claude Code가 열람하지 않고 OpenAI API로도 보내지 않음 | PM 승인으로 Claude Code 열람·분석과 OpenAI API 전송 허용. 원본은 계속 저장소 밖 `~/onetouch-data/`에 두고 커밋하지 않는다. 실제 자료 도착 시 승인 범위와 민감정보 포함 여부를 다시 확인한다 | 원터치 자료 구조 분석과 Agent 기능 개발에 필요 | PM, 2026-11-10 사용자 전달 |
| AI Agent | 설계만(실제 API 호출·Agent 코드 작성 안 함) | 구현 시작(AGT-01, AGT-05). 읽기 전용 도구만, 게이트 2는 가짜 모델로만 테스트하고 실제 모델 평가는 별도 승인 후 | V0.5 점검에서 Agent 동작 확인 | PM, 2026-11-10 사용자 전달 (docs/tasks/06-agent-v05.md) |
| Agent 평가·시연 데이터 | (해당 없음) | 이번 Agent 평가와 시연에는 synthetic 데이터만 사용한다. 결과는 "가상 데이터" 표시, 실제 업무 성능으로 주장하지 않는다 | 원터치 실데이터 미도착, 출처 등급 혼합 금지 | PM, 2026-11-10 사용자 전달 |
| 브라우저 E2E 자동 테스트 | Playwright(@playwright/test 1.64.1) 도입 권고 (게이트 1) | V0.5 보류. 브라우저 확인은 사용자가 직접 하고, 메뉴 개발 Skill의 E2E 단계는 "승인된 경우"로 유지. V0.5 이후 재검토 | 노트북 메모리(WSL 약 5GB)와 이번 주 일정 | 사용자 승인 2026-11-09 |

## V0.5 수주 수직 흐름 결정 (MST-03, HUB-01, HUB-02)

[가정] 표시는 원터치 실데이터 확인 전 임시 규칙이다. 근거와 원터치 질문은 [data-requirements/sales-orders.md](data-requirements/sales-orders.md).

| 결정 | 이유 |
|---|---|
| 추가 의존성: openpyxl 3.1.5, defusedxml 0.7.1, python-multipart 0.0.32, (dev) types-openpyxl 3.1.5.20261017 | 사용자 승인(2026-11-09). openpyxl은 defusedxml이 설치되어 있으면 XML 파싱에 자동 사용한다(`openpyxl.xml.DEFUSEDXML=True` 확인). python-multipart는 FastAPI 파일 업로드에 필요하다. types-openpyxl은 mypy strict를 완화하지 않고 openpyxl 타입 검사를 하기 위한 dev 전용 stub이다. 출시 2주 미만 버전(python-multipart 0.0.33, Playwright 1.65.0)은 피했다. |
| 업로드 상한(설정값): 파일 10 MB, 압축 해제 50 MB, zip 항목별 압축 비율 100배, 데이터 행 20,000행 | 사용자 승인. 고정 시드 20,000행 파일은 압축 비율 최대 14.3배·압축 해제 약 11 MB로 상한 안이다. openpyxl은 read_only, data_only로 연다. |
| 오류 행이 1건이라도 있으면 확정 불가 | 사용자 승인(결정 1). 부분 확정은 V1 이후. |
| V0.5 업로드·확정·취소는 HUB 쓰기 권한(admin만), 조회는 모든 역할 | 사용자 승인(결정 2). 권한표(permissions.py)는 바꾸지 않았다. |
| 같은 파일(SHA-256) 재업로드 거부, 취소된 배치는 재업로드 허용 | 사용자 승인(결정 4). 부분 고유 인덱스(status가 validating/preview/confirmed)로 동시 업로드도 DB에서 막는다. |
| synthetic 생성기는 `backend/simulator/` | 사용자 승인(결정 5). backend 컨테이너가 `./backend`만 마운트하므로 테스트가 바로 import할 수 있다. 생성 파일은 `backend/.synthetic/`(gitignore)에만 쓴다. |
| 업로드 원본은 DB `order_import_files`(bytea)에 저장, API로 내려주지 않음 | 사용자 승인. 배치와 같은 transaction, 같은 백업. 목록 조회가 원본을 읽지 않도록 테이블을 분리했다. |
| 출처 등급은 synthetic/onetouch 중 필수 선택, 현재 DATA_ENVIRONMENT와 같아야 함 [가정] | synthetic 환경에서 onetouch 업로드 거부(지시사항)를 일반화해 등급 혼합을 막는다. 기준정보도 같은 출처 등급만 참조한다. |
| [가정] 코드 열(수주번호, 거래처코드, 품목코드, 도면번호, 견적번호)은 텍스트 셀만, 숫자 셀이면 "텍스트 형식으로 저장해 주세요" 행 오류, 앞뒤 공백 제거 | 엑셀이 숫자 셀의 앞자리 0을 지우는 문제 방지(사용자 규칙 1). |
| [가정] items에 기본 단위. 수주 단위가 비면 품목 기본 단위, 다르면 행 오류 | 단위 환산 규칙 미정(사용자 규칙 2). |
| [가정] 날짜는 엑셀 날짜 셀과 YYYY-MM-DD 텍스트만, 시각이 포함된 값은 오류 | 사용자 규칙 3. |
| [가정] 헤더는 앞뒤 공백 제거·NFKC 정규화 후 비교. 필수 컬럼 없음·중복·알 수 없는 컬럼은 파일 전체 거부 | 사용자 규칙 4, "템플릿 헤더 고정". |
| [가정] "수주" 시트 우선, 없으면 첫 시트. 읽은 시트 이름을 미리보기에 표시 | 사용자 규칙 5. |
| [가정] 이미 확정된 (수주번호, 행번호)가 다른 배치로 들어오면 행 오류 | 사용자 규칙 6. 수정 수주 처리 방식은 확인 필요 목록. |
| 확정 시점 재검증: 하나의 transaction에서 키 중복과 품목·거래처 존재·사용 여부를 다시 검증. 오류면 저장하지 않고 오류를 행에 기록, 배치는 미리보기 상태 유지(이후 확정 불가, 취소 후 재업로드) | 사용자 규칙 8. 확정은 advisory lock(7_310_002)으로 직렬화하고, 참조 품목·거래처 행은 FOR SHARE로 잠가 확정 중 사용 중지를 막는다. |
| sales_orders (order_no, line_no) DB 고유 제약 | 사용자 규칙 9. 재검증·lock이 빠져도 중복 저장을 막는 마지막 방어선. |
| 품목·거래처에 사용 여부(is_active)와 변경 API(PATCH) 추가, 삭제 API 없음 | 규칙 8·10(미리보기 후 품목 비활성화)을 구현·테스트하려면 필요. 변경은 감사 로그에 남긴다. |
| 배치 상태 "검증 중(validating)"은 업로드 요청의 transaction 안에서만 존재 | 검증을 요청 안에서 동기로 끝내므로 commit된 상태는 미리보기부터다. 비동기 검증이 필요해지면 그때 실제 상태로 쓴다. |
| 수량·단가는 자릿수 제한 없는 NUMERIC/Decimal, 엑셀 float 값은 `Decimal(repr(x))`로 변환, API는 문자열로 응답 | CLAUDE.md(정밀도 미확정, float 금지). 0.1이 0.1000000000000000055…가 되지 않는다. 금액은 계산 규칙 미정으로 저장하지 않는다. |
| [가정] 확정된 배치는 취소 불가 | 확정 수주의 수정·삭제 규칙이 정해지지 않았다. |

## 원터치 데이터 요청 템플릿·AI Agent 설계 결정 (게이트 3)

| 결정 | 이유 |
|---|---|
| 템플릿 정의는 `backend/data_requests/specs.py` 한 곳, 수주 헤더·필수 여부·시트 이름은 `app.order_excel`(HUB-01) 상수에서 가져옴 | 템플릿과 업로드 기능이 어긋나지 않게 한다(사용자 지시). 채운 템플릿이 HUB-01 검증을 오류 없이 통과하는지 테스트한다. |
| 템플릿 파일은 생성물로 보고 커밋하지 않음(`backend/.data-requests/`, gitignore) | 예시 행이 synthetic이고 정의에서 언제든 다시 만들 수 있다. 생성 명령은 README에 둔다. |
| 템플릿 구성: 입력 시트(헤더만) + "작성예시"(synthetic, "예시" 표시) + "필드 설명" | 사용자 지시. 예시 행을 입력 시트에 두면 실제 데이터와 섞일 위험이 있다. |
| 코드 열 텍스트 서식은 열 서식과 입력 2~1001행 셀 서식을 함께 지정 | 열 서식만으로는 엑셀 버전·붙여넣기 방식에 따라 적용되지 않을 수 있다. 서식만 있는 빈 셀은 HUB-01에서 빈 행으로 건너뛴다(빈 템플릿 → "데이터 행이 없습니다." 테스트). |
| CAD·BOM·견적서 템플릿은 헤더 셀 자체에 "[가정]" 표시, 업로드 기능 개발 시 확정 | 사용자 지시. 원터치에 기존 양식이 있으면 기존 양식을 우선한다. |
| 요청 문서의 필드 표는 specs.py에서 생성하고, 표식(`fields:begin/end`) 사이가 생성 결과와 같은지 CI에서 검사(`python -m data_requests.check_docs`) | 문서와 템플릿 정의를 한 기준으로 맞춘다. CI backend 작업은 저장소 전체를 체크아웃하므로 `../docs`를 읽을 수 있다. 로컬은 docs를 읽기 전용으로 연결한 `docker compose run`으로 실행한다(README). 다르면 CI 실패. |
| AI Agent는 OpenAI Responses API + 함수 도구(strict 스키마), V1까지 읽기 전용 도구만, 쓰기는 "초안 → 사람 확인" | OpenAI 문서 "Responses is recommended for all new projects". 쓰기 자동화는 PM 승인 전 범위가 아니다. 상세는 [agent-design.md](agent-design.md). |
| [가정] OpenAI 호출 시 `store: false` 권고 | Responses는 기본 저장되고 최소 30일 보관된다(OpenAI your-data 문서). 대화 상태는 우리 DB(AGT-05)에 둔다. |

## AI Agent V0.5 결정 (AGT-01, AGT-05, 게이트 1 승인 2026-11-10)

상세 근거와 실측 결과는 [agent-design.md 8장](agent-design.md#8-v05-구현-설계-게이트-1-2026-11-10).

| 결정 | 이유 |
|---|---|
| 의존성 `openai==3.40.0`(2026-10-27), 간접 의존성은 `uv lock` 결과로 고정 | 출시 2주 이상 지난 최신 안정 버전. HTTP 계층이 httpx2다. |
| `store=false` 기본, `previous_response_id` 없이 이전 output 항목을 그대로 다시 보냄 | 응답이 OpenAI에 저장되지 않게 한다. 실측: 응답 `store: false`, 같은 id 조회 404, 2단계 도구 흐름 정상. |
| `parallel_tool_calls=false`(V0.5) | 한 요청에 도구 0~1개만 실행해 상한·로그·검증을 단순하게 한다. |
| 새 테이블 `agent_questions`, `agent_model_requests`, `agent_tool_calls` | 질문 이력(AGT-05)과 토큰·도구 사용 기록. 도구 결과 전체 행과 모델 입력 항목은 저장하지 않는다. |
| 이력 열람: 일반 사용자는 본인 것만, admin은 전체(타인 열람 시 감사 로그) | 사용자 승인. |
| viewer 질문 허용(AGT read), 도구는 질문한 사용자의 현재 권한으로 실행 | 질문은 업무 데이터를 바꾸지 않는다. 권한 없는 데이터는 도구가 "권한 없음"만 돌려준다. |
| 설정 기본값(agent-design 8.6), 추론 강도 low, 하루 토큰 상한 2,000,000, 도구 결과 상한 12,000**문자** | 사용자 승인. 기본 모델은 게이트 3에서 결정(그때까지 `OPENAI_MODEL` 비어 있으면 503). |
| Agent 실행 데이터 환경 `AGENT_ALLOWED_DATA_ENVIRONMENTS` 기본 synthetic | 이번 평가·시연은 synthetic만 쓴다. |
| 재시도: 500·502·503·네트워크 오류·429 rate limit만 1회. quota 소진 429는 재시도 없이 관리자 확인용 오류. SDK 자동 재시도 끔 | 공식 문서: 과금·한도 오류는 재시도해도 복구되지 않는다. 비용과 시간 상한을 앱이 통제한다. |
| 출력 상한 도달(incomplete)은 부분 답변을 쓰지 않고 중단 처리 | 실측: incomplete에도 잘린 텍스트가 온다. 문서상 상한은 추론 토큰을 포함한다. |
| 수주 도구 결과에서 비고(remarks) 제외(V0.5) | 사용자 승인. 자유 입력 텍스트를 모델에 보내지 않는다. |
| 답변 숫자 대조는 예외 없이 엄격, 필요한 계산(합계·건수·전월 대비 차이)은 도구가 결과에 포함 | 모델의 직접 계산을 근거 없는 숫자로 본다. |
| 숫자 대조 근거는 값 필드(건수·합계·수량·날짜)만, 식별자(ID·행 번호·배치 ID)와 코드 안의 숫자는 제외. 식별자는 답변에서 `#번호`로 언급 | 사용자 지시(게이트 2 검토). 틀린 숫자가 근거 ID와 같아 통과하던 문제를 막는다. |
| 평가 판정: "존재하지 않는 정보"는 도구 결과 0건 + "없다" 취지 + 근거 없는 숫자 없음, "잘못된 인자 유도"는 서버 검증 실패 기록 또는 올바른 인자 조회 + 근거 없는 숫자 없음 | 사용자 지시(게이트 2 검토). 기준은 agent_eval.py `JUDGE_CRITERIA`와 agent-design.md 8.13에 같이 둔다. |
| **기본 모델 gpt-6-luna** (`.env.example` OPENAI_MODEL, 코드 기본값은 빈 값 유지) | 게이트 3 synthetic 평가 1회(2026-11-10 02:43 KST): 필수 기준 PASS, 18/20 통과, 실제 근거 없는 숫자 0건으로 사용자 확정 채택 기준 충족. 20문항 서버 계산 비용 $0.0024. gpt-5.6-luna는 기준상 실행하지 않음. 실제 업무 성능 검증이 아니다(agent-design.md 8.14). |
| 평가 판정 수정: E17은 도구 결과 건수를 보지 않음, E20은 잘못된 날짜로 성공 실행 없음 + 오류 지적 또는 해석 날짜 명시. "근거 확인 필요"를 실제 근거 없는 숫자와 ID 표기 오탐으로 나눠 집계 | 사용자 지시(게이트 3 실행 전). 성공 기준(필수·채택)은 실행 전에 확정했다. |
| `summarize_sales_orders`에 `include_previous_month` 추가, 시스템 지시에 "이후·부터·이전·까지는 기준 날짜 포함" 명시 | 게이트 3 불통과 E08(직전 월이 조회 기간 밖), 조건 불일치 E05(10-20 이후를 10-21로 해석) 대응. 차이는 SQL(LAG)로 계산하고 직전 달은 달력 기준 한 달 전체. |
| 게이트 3 공식 결과 18/20은 사전 기준 그대로, 이후 기준 변경(E12 배치 목록 인정, E21·E22 추가)은 다음 실행부터 | 사후 기준 변경으로 공식 결과를 바꾸지 않는다. 채택 판정은 기존 20문항으로만 계산한다. 보완 후 22문항 × 3회: 65/66 통과, 실제 근거 없는 숫자·권한 위반·DB 변화 0, $0.0080(agent-design.md 8.15). |
| dev 의존성에 `httpx2==2.16.0` 명시 | 테스트가 `httpx2.Response`를 직접 import한다. openai 간접 의존성과 같은 버전으로 고정(lock 버전 변화 없음). |
| dev 의존성 `httpx` 제거 | Starlette TestClient가 httpx2를 쓰게 되어 경고(Issue #1)가 사라졌고 다른 사용처가 없다. httpx2는 openai 간접 의존성으로만 존재. |
| 테스트 네트워크 차단은 소켓 수준 + 가짜 모델 주입, 테스트는 실제 키를 읽지 않음 | httpx2에는 httpx용 mocking이 적용되지 않을 수 있다. DB는 libpq(C)라 소켓 차단의 영향을 받지 않는다. |
