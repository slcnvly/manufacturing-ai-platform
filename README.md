# 제조업체 내부 업무 시스템 (Walking Skeleton)

"브라우저 → Vite 개발 서버 → FastAPI → PostgreSQL" 연결만 확인하는 최소 뼈대입니다. 업무 기능은 아직 없습니다.

## 필요한 도구

| 도구 | 버전 | 비고 |
|---|---|---|
| Docker (Docker Desktop + WSL2) | Docker 29 / Compose v2 이상 | 호스트에 필요한 것은 Docker와 git뿐 |
| Python | 3.12 (`backend/.python-version`) | 컨테이너 안에서 사용 |
| Node.js | 26 LTS (`frontend/.nvmrc`) | 컨테이너 안에서 사용 |
| uv | 0.13.7 | 컨테이너 안에서 사용 (`backend/Dockerfile.dev`) |

호스트에 Python, Node.js, uv를 설치하지 않아도 됩니다. 설치, 검사, 테스트는 모두 컨테이너 안에서 실행합니다.

> **저장소 위치:** Windows 경로(`/mnt/c/...`)가 아니라 WSL 리눅스 파일시스템(예: `~/projects/`) 안에 clone하세요.
> Windows 경로에 두면 느리고 파일 변경 감지가 안 될 수 있습니다.

## 실행 (10분 안에)

```bash
cp .env.example .env
id -u; id -g          # 결과가 1000이 아니면 .env의 HOST_UID / HOST_GID를 이 값으로 바꾸기
docker compose up --build
```

| 주소 | 내용 |
|---|---|
| http://127.0.0.1:5173 | 화면. "API / 데이터베이스: 정상"이 보이면 성공 |
| http://127.0.0.1:5173/api/health | Vite proxy를 거친 health |
| http://127.0.0.1:8000/health | FastAPI 직접 호출 |

처음 실행할 때 frontend는 `npm ci`를 먼저 하므로 화면이 뜰 때까지 수십 초 걸릴 수 있습니다.
화면은 페이지를 열 때 한 번 상태를 확인합니다. 상태가 바뀌면 새로고침하세요.

## 포트: 컨테이너 내부 수신 주소와 호스트 바인딩

- 컨테이너 안의 uvicorn과 Vite는 `0.0.0.0`에서 수신합니다. 같은 Docker 네트워크의 다른 컨테이너와 Docker 포트 포워딩이 접근하려면 필요합니다.
- 호스트 쪽 포트는 모두 `127.0.0.1`에만 공개합니다(예: `127.0.0.1:8000:8000`). 같은 네트워크의 다른 기기에서는 접근할 수 없습니다.

## 환경변수 주의사항

- Compose는 프로젝트 루트의 `.env`를 `${VAR}` 치환에 사용합니다. 컨테이너에는 `docker-compose.yml`의 `environment:`에 적힌 값만 전달됩니다.
- 필수 값이 비어 있으면 Compose가 `... is required` 오류를 내고 멈춥니다.
- **셸에 같은 이름의 환경변수가 있으면 `.env`보다 셸 값이 우선합니다.** (예: 셸에 `POSTGRES_PASSWORD`를 export해 두면 그 값이 쓰임)
- `.env` 값에 `$`가 있으면 Compose가 변수로 해석합니다. `$`를 쓰려면 `$$`로 쓰세요.
- 비밀번호는 DB 접속 URL 안에 들어갑니다. 특수문자(`@ : / % #` 등)가 있으면 퍼센트 인코딩이 필요합니다. `.env.example`의 개발용 더미 비밀번호는 영문과 숫자만 사용합니다.
- `.env`는 커밋하지 않습니다(`.gitignore`에 포함).

## 기동 실패와 실행 중 장애는 다르게 동작합니다

| 상황 | 동작 |
|---|---|
| **최초 기동** | db가 healthy가 된 뒤에만 backend가 시작합니다. `alembic upgrade head`가 실패하면 uvicorn을 실행하지 않고 backend 컨테이너가 종료 코드 1로 끝나며, 로그에 `migration 실패로 기동 중단`이 출력됩니다. migration이 적용되지 않은 API는 뜨지 않습니다. |
| **실행 중 DB 장애** | FastAPI 프로세스는 계속 실행됩니다. `/health`는 503 `{"status":"error","database":"unavailable"}`을 반환합니다. DB가 다시 살아나면 재시작 없이 200으로 돌아옵니다. |

직접 확인해 보기:
```bash
docker compose stop db     # 몇 초 안에 /api/health → 503, 화면 새로고침 시 "실패"
docker compose start db    # backend 재시작 없이 /api/health → 200
```

## 테스트, 린트, 타입 검사

`docker compose up`으로 서비스가 떠 있는 상태에서 실행합니다.

```bash
# 백엔드 (테스트는 db-test 컨테이너의 app_test DB만 사용)
docker compose exec backend ruff check .
docker compose exec backend ruff format --check .
docker compose exec backend mypy app tests alembic
docker compose exec backend pytest

# 프런트엔드
docker compose exec frontend npm run lint        # oxlint
docker compose exec frontend npm run typecheck   # tsc --noEmit
docker compose exec frontend npm run build
```

테스트 안전장치: `TEST_DATABASE_URL`이 비어 있거나, DB 이름이 `_test`로 끝나지 않거나, `DATABASE_URL`과 같은 DB(호스트·포트·DB 이름)를 가리키면 pytest는 DB에 접속하기 전에 중단합니다.

## 의존성 변경

- Python: `backend/pyproject.toml`을 고친 뒤 컨테이너 안에서 lock 갱신 → 이미지 재빌드
  ```bash
  docker compose run --rm --no-deps backend uv lock
  docker compose up --build
  ```
- 프런트엔드: `package-lock.json`이 바뀌면 frontend 재시작 시 `npm ci`가 자동으로 다시 설치합니다.
  ```bash
  docker compose run --rm --no-deps frontend npm install <패키지>   # 허용 목록 확인 후
  ```
- 의존성 추가 전에는 허용 목록(`docs/tasks/01-walking-skeleton.md`)을 확인하세요.

## 자주 겪는 문제

- **포트 충돌** (`port is already allocated`): `.env`의 `DB_HOST_PORT`, `DB_TEST_HOST_PORT`, `BACKEND_HOST_PORT`, `FRONTEND_HOST_PORT`를 비어 있는 포트로 바꾸세요.
- **파일을 고쳐도 반영이 안 됨**: `.env`에서 `USE_POLLING=true`로 바꾸고 `docker compose up -d`로 다시 시작하세요(Vite와 uvicorn 모두 polling 사용). 저장소가 `/mnt/c` 아래에 있지 않은지도 확인하세요.
- **root 소유 파일이 생기거나 권한 오류**: `.env`의 `HOST_UID`/`HOST_GID`가 `id -u`/`id -g`와 같은지 확인하고, 바꿨다면 `docker compose up --build`로 이미지를 다시 만드세요.
- **같은 저장소를 여러 폴더에서 띄울 때**: `docker-compose.yml`에 프로젝트 이름(`name: manufacturing-ai-platform`)이 고정되어 있습니다.
  다른 폴더에 clone해 `-p` 없이 띄우면 컨테이너와 개발 DB(`pgdata`)를 원래 것과 **공유**합니다.
  한 PC에서는 하나만 띄우고, 검증용으로 따로 띄울 때는 다른 프로젝트 이름을 주세요.
  (예: `docker compose -p skeleton-check up --build -d`. 이후 exec 등 모든 명령에도 같은 `-p`를 붙입니다.)
- **개발 DB를 초기 상태로 되돌리기**: 개발 DB 데이터는 named volume `pgdata`에 있습니다.
  > ⚠️ `docker compose down -v`는 개발 DB 데이터를 **모두 삭제**합니다. 평소에는 사용하지 마세요.
  > 정말 초기화가 필요할 때만, 데이터가 지워진다는 것을 이해한 뒤 사용하세요.
  테스트 DB(`db-test`)는 메모리(tmpfs)에 있어서 컨테이너를 멈추면 자동으로 비워집니다.
