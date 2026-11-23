# 작업: 프로젝트 뼈대(Walking Skeleton) 구성

## 목표
제조업체용 내부 업무 시스템의 최소 뼈대를 만든다.
"브라우저 → Vite 개발 서버 → FastAPI → PostgreSQL"이 연결되는 것만 확인하며,
업무 기능은 일절 만들지 않는다.
설계의 정교함보다 "정확한 동작"과 "누가 실행해도 같은 결과(재현성)"를 우선한다.
결과물은 초급 개발자가 읽고 이해할 수 있어야 한다.

## 개발 환경 전제
- 개발자는 Windows + WSL(Ubuntu) + Docker를 사용한다.
- 저장소는 WSL 리눅스 파일시스템(예: ~/projects/...)에 둔다고 가정한다.

## 확정된 기술 결정
- Python 3.12, FastAPI, SQLAlchemy 2.x(동기 방식), psycopg 3, Alembic, pydantic-settings
- 패키지 관리: 백엔드 uv, 프런트엔드 npm
- PostgreSQL 16 (Docker 이미지 태그 postgres:16)
- React + Vite + TypeScript(strict), Single Page Application. Next.js 사용 금지.
- Node.js 24 LTS. 작업 시작 시 이 버전의 지원 기간을 확인하고, 문제가 있으면 진행 전에 보고할 것.
- 서버는 FastAPI 하나뿐이다.

## 허용 의존성 (이 외의 패키지는 추가 전에 반드시 나에게 묻는다)
- 백엔드 런타임: fastapi, uvicorn[standard], sqlalchemy, psycopg[binary], alembic, pydantic-settings
- 백엔드 개발용: pytest, httpx, ruff, mypy
- (이후 승인받아 추가한 것은 backend/pyproject.toml의 주석과 결정 문서에 적는다. 예: lightgbm 4.7.0 — 사용자 승인 2026-11-23, docs/kyungdong/decisions-for-pm.md 50번)
- 프런트엔드: react, react-dom, vite, @vitejs/plugin-react, typescript,
  eslint 및 Vite 공식 React TypeScript 템플릿에 포함된 eslint 플러그인

## 디렉터리 구조 (목표)
/
├─ backend/
│  ├─ app/ (main.py, config.py, db.py, health.py 등 최소 구성)
│  ├─ alembic/ , alembic.ini
│  ├─ tests/
│  ├─ pyproject.toml , uv.lock , .python-version
│  └─ Dockerfile.dev
├─ frontend/
│  ├─ src/ , vite.config.ts , package.json , package-lock.json , .nvmrc
│  └─ Dockerfile.dev
├─ docs/decisions.md
├─ .github/workflows/ci.yml
├─ docker-compose.yml
├─ .env.example , .gitignore , .gitattributes
├─ CLAUDE.md
└─ README.md

## 1. Docker 개발 환경
- `docker compose up --build` 한 번으로 db, db-test, backend, frontend가 모두 실행되어야 한다.

### 1-1. 포트: 컨테이너 내부 수신 주소와 호스트 바인딩을 구분한다
- 컨테이너 내부 프로세스(uvicorn, Vite)는 0.0.0.0에서 수신한다.
  이는 같은 Docker 네트워크의 다른 컨테이너와 Docker 포트 포워딩이 접근하기 위해 필요하다.
- 호스트(내 컴퓨터) 쪽 포트 공개는 모든 서비스에서 127.0.0.1에만 바인딩한다.
  예: "127.0.0.1:8000:8000", "127.0.0.1:5173:5173", "127.0.0.1:5432:5432"
  이렇게 하면 같은 네트워크의 다른 기기에서는 접근할 수 없다.
- 이 구분을 docker-compose.yml 주석과 README에 짧게 설명한다.

### 1-2. 환경변수 전달
- Compose의 변수 치환(${VAR})과 컨테이너 환경변수 전달을 구분해서 구성한다.
  - `env_file: .env`는 사용하지 않는다(파일이 없는 환경에서 Compose 검증이 실패하므로).
  - 각 서비스에 필요한 값만 `environment:`에 `${VAR}` 치환으로 명시적으로 전달한다.
  - 필수 값은 `${VAR:?설명 메시지}` 형식으로 지정해, 값이 없으면 Compose가 명확한 오류를 내게 한다.
- Compose는 기본적으로 프로젝트 루트의 .env를 치환에 사용한다. README에 다음을 설명한다:
  - `cp .env.example .env` 후 실행
  - 셸에 같은 이름의 환경변수가 있으면 .env보다 우선한다
  - .env 값에 `$`가 있으면 Compose가 변수로 해석하므로 `$$`로 써야 한다
  - DB 접속 URL에 들어가는 비밀번호에 특수문자가 있으면 퍼센트 인코딩이 필요하다.
    .env.example의 개발용 더미 비밀번호는 영문과 숫자만 사용한다.
- .env.example에는 실제 비밀값 없이 개발용 더미 값만 넣는다.

### 1-3. 서비스 구성
- db
  - postgres:16, 데이터는 이름 있는 volume에 저장
  - healthcheck: `pg_isready -h 127.0.0.1 -U <사용자> -d <DB이름>` 형식으로 TCP 연결을 검사한다.
    (-h 없이 쓰면 최초 초기화 중 unix socket으로만 뜨는 임시 서버를 "준비 완료"로 오인할 수 있음)
- db-test
  - 테스트 전용 별도 PostgreSQL 컨테이너, 데이터베이스 이름은 반드시 `_test`로 끝남 (예: app_test)
  - 데이터는 tmpfs(메모리)에 저장해 컨테이너 종료 시 사라지게 함
  - db와 다른 호스트 포트를 127.0.0.1에만 바인딩
  - db와 같은 방식의 healthcheck 포함
- backend
  - depends_on: db의 condition: service_healthy
  - 시작 명령은 Compose에 직접 작성: `alembic upgrade head` 성공 후 uvicorn --reload --host 0.0.0.0 실행
    (별도 .sh 시작 스크립트를 만들지 말 것 — Windows 줄바꿈 문제 방지)
  - 소스는 bind mount로 연결하되, Python 가상환경은 /app 밖(예: /opt/venv, UV_PROJECT_ENVIRONMENT 사용)에 두어
    bind mount에 가려지지 않게 할 것
  - uv는 공식 이미지에서 특정 버전을 복사해 사용하고, `uv sync --locked`로 설치
- frontend
  - Vite 개발 서버를 0.0.0.0:5173으로 실행 (strictPort)
  - 소스는 bind mount, node_modules는 별도 volume으로 분리해 bind mount에 가려지지 않게 할 것
  - 의존성 설치는 `npm ci`
  - 파일 변경 감지가 안 되는 환경을 위해, 환경변수로 켤 수 있는 polling 옵션을 둔다(기본값은 꺼짐)
- AWS 및 배포 관련 설정은 만들지 않는다.

## 2. 기동 단계와 실행 중 장애를 구분한다
두 상황은 의도적으로 다르게 동작해야 한다.

- 최초 기동 (fail fast)
  - DB가 healthy가 된 뒤에만 backend가 시작한다.
  - `alembic upgrade head`가 실패하면 uvicorn을 실행하지 않고 backend 컨테이너가 0이 아닌 종료 코드로 끝나야 한다.
  - 이때 로그에서 "migration 실패로 기동 중단"임을 알 수 있어야 한다.
  - 마이그레이션이 적용되지 않은 상태로 API가 떠 있는 상황을 만들지 않는다.
- 실행 중 장애 (계속 동작)
  - 정상 기동한 이후 DB가 중단되어도 FastAPI 프로세스는 종료되지 않는다.
  - 이때 /health는 503을 반환한다.
  - DB가 다시 살아나면 별도 재시작 없이 /health가 다시 200을 반환해야 한다.
  - 이를 위해 애플리케이션 import 및 시작 시점에 DB 연결을 강제하지 않는다.
- 이 구분을 README와 docs/decisions.md에 기록한다.

## 3. DB 연결 설정 (app/db.py)
- SQLAlchemy 엔진에 `pool_pre_ping=True`를 적용한다.
  (연결 풀에서 꺼낸 연결이 DB 재시작으로 끊어져 있으면 사용 전에 감지하고 새 연결로 교체하기 위함)
- psycopg 연결 timeout을 짧게(약 3초) 설정해, DB가 응답하지 않을 때 요청이 오래 멈추지 않게 한다.
- DB 엔진은 FastAPI dependency로 주입하여 테스트에서 교체할 수 있게 한다.

## 4. Health 엔드포인트 (FastAPI: GET /health)
- 데이터베이스에 `SELECT 1`을 실행한다.
- 성공: HTTP 200, 본문 {"status": "ok", "database": "ok"}
- 실패: HTTP 503, 본문 {"status": "error", "database": "unavailable"}
- 응답에 접속 주소, 사용자명, 비밀번호, 예외 메시지, 스택 트레이스를 절대 포함하지 않는다.
- 엔드포인트는 동기 함수로 작성한다(async 사용하지 않음).

## 5. 오류 로깅의 민감 정보 처리
- DB 드라이버의 예외 메시지에는 호스트, 포트, 사용자명, 경우에 따라 접속 문자열 일부가 포함될 수 있다고 가정한다.
- 기본 로그 레벨(INFO/WARNING/ERROR)에서는 다음만 기록한다:
  예외 클래스 이름 + 고정된 안내 문구 (예: "database health check failed: OperationalError")
- `str(exception)`, 예외 원문, 스택 트레이스(logger.exception), 접속 URL, 설정 객체 전체를 기본 로그에 출력하지 않는다.
- 설정 값을 출력하거나 repr할 때 비밀번호가 노출되지 않도록 비밀번호 필드는 pydantic의 SecretStr 등으로 보호한다.
- SQLAlchemy echo(SQL 로그)는 끈다.

## 6. 프런트엔드 API 연동
- 브라우저 코드는 상대 경로 `/api/health`만 호출한다. 백엔드 주소를 프런트 코드에 하드코딩하지 않는다.
- Vite dev server proxy로 `/api` 요청을 백엔드로 전달하고, `/api` 접두사를 제거해 FastAPI의 `/health`로 보낸다.
- proxy 대상 주소는 환경변수로 받는다. Docker 안에서는 서비스 이름 `http://backend:8000`을 사용한다.
  (Docker 안에서 localhost는 Vite 컨테이너 자신을 뜻하므로 사용 금지)
  이 환경변수에는 VITE_ 접두사를 붙이지 않는다(브라우저 번들에 노출되지 않도록).
- 화면은 세 가지 상태를 구분해 표시한다: 로딩 중 / 정상 / 실패(네트워크 오류와 503 모두 실패로 처리)
- 화면 꾸미기는 최소한으로 한다.

## 7. 설정과 Alembic
- 모든 설정은 환경변수에서 읽는다 (pydantic-settings).
- .env는 .gitignore에 포함한다.
- alembic.ini에 접속 정보를 쓰지 않는다.
- alembic/env.py의 대상 DB 결정 규칙:
  1) 호출하는 쪽이 `config.attributes`로 DB URL을 넘겨주면 그것을 사용한다
  2) 없으면 애플리케이션 설정의 DATABASE_URL을 사용한다 (개발 환경 기동용)
  - URL을 `config.set_main_option`으로 넣지 않는다
    (ConfigParser가 `%`를 특수문자로 해석해 비밀번호에 따라 오류가 나므로)

## 8. 테스트
### 8-1. 테스트 DB 안전장치 (모든 테스트와 테스트용 migration에 공통 적용)
- 테스트는 TEST_DATABASE_URL만 사용한다.
  - 값이 없으면 명확한 오류 메시지와 함께 즉시 실패한다. DATABASE_URL로 대체(fallback)하지 않는다.
  - URL을 파싱한 데이터베이스 이름이 `_test`로 끝나지 않으면 실행을 거부한다.
  - TEST_DATABASE_URL과 DATABASE_URL이 같은 DB를 가리키면 실행을 거부한다.
- 이 검사는 하나의 함수로 만들고, DB에 접속하거나 migration을 실행하기 전에 반드시 먼저 호출한다.

### 8-2. 테스트용 migration
- 테스트 세션 시작 시 pytest fixture가 Alembic의 Python API(command.upgrade)로 `head`까지 migration을 실행한다.
- 대상 URL은 8-1 검사를 통과한 TEST_DATABASE_URL이며, `config.attributes`로 env.py에 전달한다.
- CI에서도 별도 alembic CLI 단계를 두지 않고, 이 fixture 경로 하나로만 테스트 DB migration을 수행한다.

### 8-3. 필수 테스트 (실제 PostgreSQL 사용)
1) /health 정상: 테스트 DB 연결 시 200과 정상 본문
2) /health 실패: 접속 불가능한 주소(예: 127.0.0.1의 사용하지 않는 포트, 짧은 timeout)로 만든 실제 엔진을
   dependency override로 주입했을 때 503과 실패 본문
   (예외를 억지로 발생시키는 mock이 아니라 실제 연결 실패를 사용할 것)
3) 실패 응답 본문에 비밀번호, 호스트명, 포트, 사용자명, "Traceback"이 포함되지 않음
4) 실패 시 로그 안전성: pytest caplog로 로그를 수집해, 테스트에 사용한 비밀번호 문자열과 접속 URL이 로그에 없음을 검증
5) 마이그레이션: upgrade head 후 테스트 DB public 스키마의 테이블이 정확히 alembic_version 하나뿐임
6) 안전장치: 이름이 `_test`로 끝나지 않는 URL, 비어 있는 URL, DATABASE_URL과 같은 URL에 대해 8-1 검사 함수가 실행을 거부함
- 로컬 테스트 실행 방법(backend 컨테이너 안에서 db-test 대상으로 실행)을 README에 명시한다.

## 9. 마이그레이션
- Alembic을 초기화하고 내용이 비어 있는 초기 migration 하나만 만든다.
- 업무 테이블은 생성하지 않는다. alembic_version 외의 테이블이 생기면 안 된다.

## 10. 의존성 재현성
- uv.lock과 package-lock.json을 생성하고 커밋 대상에 포함한다.
- CI와 Docker는 잠금 파일을 그대로 따른다: `uv sync --locked`, `npm ci`
- Python 버전은 backend/.python-version, Node.js 버전은 frontend/.nvmrc에 기록하고 README에도 명시한다.

## 11. 품질 검사
- 백엔드: ruff check, ruff format --check, mypy(strict), pytest
- 프런트엔드: eslint, tsc --noEmit, npm run build
- 검사를 통과시키려고 규칙을 끄거나, 설정을 완화하거나, `# type: ignore` / `any` / eslint-disable을 추가하지 않는다.
  불가피하다고 판단되면 그대로 두고 이유와 함께 보고한다.

## 12. GitHub Actions (.github/workflows/ci.yml)
- 모든 push와 pull request에서 실행
- backend job
  - services에 postgres:16 (DB 이름은 `_test`로 끝남, health 옵션 포함)
  - .python-version 기준 Python 설정, uv 설치, `uv sync --locked`
  - ruff check, ruff format --check, mypy, pytest
  - TEST_DATABASE_URL은 이 services DB를 가리키도록 workflow에 지정 (CI 전용 더미 값, 실제 비밀값 아님)
- frontend job
  - .nvmrc 기준 Node.js 설정, `npm ci`
  - eslint, tsc --noEmit, npm run build
- compose 검증 job
  - `docker compose --env-file .env.example config -q`
  - 실제 .env나 GitHub Secrets 없이 통과해야 한다.

## 13. 저장소 설정 파일
- .gitattributes: 텍스트 파일 줄바꿈을 LF로 고정
- .gitignore: .env, 가상환경, node_modules, 빌드 결과물, 캐시 폴더

## 14. CLAUDE.md (아래 규칙을 기록)
- 금액과 소수점이 필요한 정확한 수량은 Python Decimal과 DB NUMERIC을 사용한다.
- 정수로만 표현되는 개수와 식별자에는 적절한 정수 타입을 사용할 수 있다.
- 금융·원가 계산에 부동소수점 오차를 일으킬 수 있는 float 사용을 피한다.
- 실제 정밀도(자릿수)와 반올림 규칙은 업무 요구사항이 확정된 뒤 결정한다. 임의로 정하지 않는다.
- 비밀값(키, 비밀번호, 접속 문자열)은 코드, 커밋, 로그, API 응답에 포함하지 않는다.
  예외 원문은 민감 정보를 포함할 수 있으므로 기본 로그에 그대로 출력하지 않는다.
- DB 스키마 변경은 반드시 Alembic migration으로만 한다.
- 새 기능에는 정상 경로 테스트와 실패 경로 테스트를 함께 작성한다.
- 테스트와 테스트용 migration은 TEST_DATABASE_URL만 사용하며, 이름이 `_test`로 끝나는 전용 DB에서만 실행한다.
- 요청받지 않은 기능, 라이브러리, 테이블, 추상화 계층을 추가하지 않는다.
- 검사 규칙을 완화해서 통과시키지 않는다.
- 실제로 실행해서 확인하지 않은 것을 통과했다고 보고하지 않는다.

## 15. docs/decisions.md
위 기술 결정과 이유를 한 줄씩 기록한다. 최소한 다음을 포함한다:
Next.js 대신 Vite Single Page Application, 단일 FastAPI 서버, 동기 SQLAlchemy,
테스트 전용 DB 분리와 안전장치, 기동 시 fail fast와 실행 중 503 구분, pool_pre_ping 사용,
호스트 포트 127.0.0.1 바인딩, 개발 환경에서 /api proxy 사용(운영 환경 경로 구성은 추후 결정).

## 16. README.md
- 필요한 도구와 버전(Docker, Python, Node.js, uv)
- 저장소는 WSL 리눅스 파일시스템 안에 clone할 것 (Windows 경로 /mnt/c 아래에 두면 느리고 파일 변경 감지가 안 될 수 있음)
- 실행: `cp .env.example .env` → `docker compose up --build` → 접속 주소
- 환경변수 주의사항(1-2절 내용)
- 기동 실패와 실행 중 장애의 차이(2절 내용)
- 테스트, 린트, 타입 검사 실행 방법
- 자주 겪는 문제: 포트 충돌, 파일 변경 감지 안 됨(polling 옵션), DB volume 초기화 방법
- 처음 보는 사람이 10분 안에 실행할 수 있어야 한다.

## 하지 말 것
- 인증, 업무 테이블, AI, 음성, CAD 관련 코드
- AWS 리소스, 배포 스크립트, 운영용 Dockerfile
- 허용 목록 밖의 라이브러리, 불필요한 추상화 계층, 범위 밖 리팩터링

## 진행 방식
1. 시작 전에 생성할 파일 목록, 각 파일의 역할, 변경 범위를 먼저 보여주고 내 확인을 받은 뒤 진행한다.
2. 구현 후 다음을 실제로 실행해 확인한다:
   a) `cp .env.example .env` 후 `docker compose up --build` → 브라우저 화면에서 정상 상태 확인
   b) `docker compose stop db` → 몇 초 안에 /api/health가 503, 화면은 실패 상태, backend 프로세스는 계속 실행 중
   c) `docker compose start db` → backend 재시작 없이 /api/health가 다시 200
   d) 의도적으로 잘못된 DB 비밀번호로 backend를 기동했을 때 migration 단계에서 컨테이너가 종료되고 로그에 비밀번호가 나오지 않음
   e) ruff, mypy, pytest, eslint, tsc, npm run build
   f) `docker compose --env-file .env.example config -q`
   g) 테스트 실행 전후로 개발용 DB의 테이블 목록이 변하지 않음
3. 완료 보고는 다음 세 구분을 반드시 지킨다:
   - [로컬에서 실행해 확인함]: 실행한 명령과 실제 결과
   - [실행하지 못함 / 검증하지 못함]: 항목과 이유
   - [GitHub Actions]: 실제 GitHub에서 workflow가 실행된 결과를 확인하지 않았다면 "미검증"으로 표시한다.
     로컬에서 같은 명령이 통과한 것은 CI 통과로 간주하지 않는다.
   그 밖에: 내가 직접 확인해야 할 부분, 남은 문제, 다음 작업 전에 결정해야 할 사항

## 완료 기준
- `cp .env.example .env` 후 `docker compose up --build`만으로 브라우저에서 "정상" 상태가 표시된다.
- 실행 중 DB를 중지하면 몇 초 안에 503과 "실패" 표시, DB 재시작 후 backend 재시작 없이 "정상"으로 복구된다.
- 최초 기동 시 migration이 실패하면 backend는 API를 띄우지 않고 종료한다.
- 로컬에서 모든 검사와 테스트가 통과한다. GitHub Actions 통과 여부는 실제 실행 결과로만 판단한다.
- 테스트 실행 후 개발용 DB의 데이터와 테이블이 변하지 않는다.
- 테스트 DB의 public 스키마에는 alembic_version 테이블만 존재한다.
- 응답과 기본 로그 어디에도 비밀번호와 접속 URL이 나타나지 않는다.