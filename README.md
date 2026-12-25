# 제조업체 내부 업무 시스템

"브라우저 → Vite 개발 서버 → FastAPI → PostgreSQL(pgvector)" 구성입니다.
현재 구현: 로그인·세션, 역할별 권한, 사용자 관리(ADM-01), 감사 로그(ADM-02), 45개 메뉴 골격(나머지 43개는 "준비 중").
요구사항은 회사별 문서 `docs/<회사>/requirements.md`를 기준으로 합니다.

## 브랜치

| 브랜치 | 들어 있는 것 | 여기서 하는 일 |
|---|---|---|
| `main` | 공통 코드만(회사 폴더 없음) + 테스트 전용 회사 | 공통 기능 개발, 백엔드 테스트·린트 |
| 회사 브랜치(회사 코드와 같은 이름) | main + 그 회사 전용 파일 | 그 회사 화면 확인, 브라우저 자동 테스트, 배포 |

- 회사를 켜는 명령(`scripts/dev.sh up`, `e2e`, 배포용 이미지)은 **회사 브랜치에서** 씁니다. main에는 켤 회사가 없습니다. 아래 예시의 `<회사>`는 지금 브랜치의 회사 코드(`deploy/` 아래 폴더 이름)입니다.
- 공통 변경: main에서 딴 작업 브랜치 → main으로 가는 PR. 그 뒤 회사 브랜치마다 내려보냅니다: 회사 브랜치에서 딴 작업 브랜치에서 `scripts/sync_from_main.sh` → 그 회사 브랜치로 가는 PR.
- 회사 전용 변경: 그 회사 브랜치에서 딴 작업 브랜치 → 그 회사 브랜치로 가는 PR.
- 회사 브랜치에 다른 회사의 폴더·이름이 들어오거나 main에 회사 것이 들어오면 CI(`scripts/check_branch_scope.py`)가 실패합니다.
- 브랜치를 바꾼 뒤에는 `scripts/dev.sh up <회사> synthetic`으로 다시 켭니다(컨테이너는 저장소 폴더를 그대로 읽습니다).

## 처음 켤 때

환경은 **회사 × 데이터 종류**이고 환경마다 DB와 계정이 따로입니다. 켜기·전환·확인은 아래 세 명령만 씁니다.

```bash
scripts/dev.sh up <회사> synthetic        # 켜기·전환(회사: deploy/ 아래 폴더 이름, 종류: synthetic / real)
scripts/dev.sh status                     # 지금 떠 있는 환경과 .env가 가리키는 환경
scripts/dev.sh backup <회사> real         # 실제 환경을 켜기 전에: 그 DB만 켜서 pg_dump 백업(~/backups/<회사>/)
scripts/dev.sh e2e                        # 브라우저 자동 테스트(테스트 전용 스택). 결과표·캡처: ~/e2e-results/<회사>/<날짜>/<실행 번호>/index.html
scripts/dev.sh quote-flow                 # 가상 도면 → 견적서 → 수주 → 제작 건 → 출하가 이어진 건 6건 만들기(가상 환경만, 있으면 건너뜀)
scripts/dev.sh agent-eval list            # Agent 평가 문항·정답·판정 기준 보기(모델 호출 없음). run --real … 은 OpenAI 비용이 든다
scripts/dev.sh estimate-history           # 확정한 가상 견적 몇 건 만들기(견적 작성 화면의 추천값용. 가상 환경만, 가상 도면 흐름 뒤에, 있으면 건너뜀)
docker compose exec backend python -m simulator.qte_ml train   # 견적 ML분석 모델 학습(가상 환경만, quote-flow 뒤에. 시스템 규칙 원가 계산으로 만든 가상 견적 이력. 모델 파일은 커밋하지 않는다)
docker compose exec backend python -m simulator.rag_docs seed  # 가상 문서 9개를 Agent 문서로 넣고 색인(가상 환경만, OpenAI 임베딩 호출 약 0.0001 USD)
scripts/dev.sh doc-eval list              # 문서 검색 평가 문항·정답·판정 기준 보기(모델 호출 없음). run --real … 은 OpenAI 비용이 든다
docker compose exec backend python -m simulator.cad write --out .synthetic/cad   # 가상 도면 파일(DXF 2개, PDF 2개) 만들기
docker compose exec backend python -m simulator.request_table --out .synthetic/request   # 가상 자료 요청 표(보낸 것·채운 것) — 데이터통합관리 > 자료 요청 표 가져오기에 올려 본다
# 도면 Vision(그림으로 바꿔 모델이 읽기)은 기본으로 꺼져 있다. 켜려면 .env에 CAD_VISION_ENABLED=true (.env.example 참고)
scripts/dev.sh admin admin 관리자          # 지금 떠 있는 환경에 관리자 만들기(비밀번호는 10자 이상, 두 번 입력)
```

- **질문이 나오는 명령은 한 줄씩 입력합니다.** `up <회사> real`(백업 확인 `yes`), `admin`(비밀번호 두 번), `e2e-readonly`(실제 환경에서 아이디·비밀번호),
  `reset-synthetic`(확인 `yes`)은 답을 기다립니다. 여러 줄을 한꺼번에 붙여 넣으면 다음 줄이 그 답으로 들어가 "중단했습니다"로 끝나고,
  뒤의 명령은 서버가 꺼진 상태에서 실행됩니다. 앞 명령이 끝난 것을 보고 다음 줄을 넣습니다.
- 화면: http://127.0.0.1:5173 — 로그인 화면에 회사와 데이터 종류가 크게 보입니다. 계정은 환경마다 따로라서,
  다른 환경에서 만든 계정으로는 "아이디 또는 비밀번호가 올바르지 않습니다"가 나옵니다. 그 환경에 `admin` 명령으로 새로 만듭니다.
- **`docker compose up -d`를 그냥 치지 마세요.** Compose는 `COMPANY`·`DB_VOLUME` 같은 값을 "명령을 친 터미널의
  환경변수 → `.env`" 순서로 읽습니다. 다른 터미널에서 다른 환경으로 켜 둔 컨테이너가 있으면 `.env`의 환경으로
  바뀐 것으로 보고 db와 backend를 다시 만듭니다(다른 DB 볼륨이 붙어 "DB가 새로 생긴 것"처럼 보입니다. 원래 볼륨의
  데이터는 그대로 있습니다). `scripts/dev.sh up`은 항상 `deploy/<회사>/<종류>.env`를 읽고 켭니다.
- 잘못된 환경으로 켜면(설정한 회사·종류와 DB 표식이 다르면) backend가 migration을 하지 않고 종료합니다.
  `docker ps`에서 backend가 보이지 않고, `docker compose logs --tail 20 backend`에 아래 문구가 나옵니다.

  | 문구 | 뜻 |
  |---|---|
  | `오류: 이 DB는 설정된 회사(COMPANY)의 DB가 아닙니다. COMPANY와 DB 볼륨(DB_VOLUME)을 확인해 주세요.` | 다른 회사의 DB 볼륨이 붙었다 |
  | `DB 표식 불일치로 기동 중단(migration 하지 않음)` | 위 검사에서 멈췄다(DB는 바뀌지 않았다) |
  | `migration 실패로 기동 중단` | DB 구조 변경이 실패했다 |

  이때는 `scripts/dev.sh up <회사> <종류>`로 다시 켭니다.
- 실제 데이터 환경(`real`)은 켤 때 migration이 자동 적용되므로 먼저 백업합니다(아래 "데이터 환경 전환").
- 설비 수집(가상 PLC)까지 켜려면: `scripts/dev.sh iot up`(설비 구성이 있는 회사에서)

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
| http://127.0.0.1:5173 | 화면(로그인 화면이 보이면 성공). 첫 관리자는 아래 절차로 만든다 |
| http://127.0.0.1:5173/api/health | Vite proxy를 거친 health |
| http://127.0.0.1:8000/health | FastAPI 직접 호출 |
| http://127.0.0.1:8000/docs | API 문서. `API_DOCS_ENABLED=true`일 때만 열린다(로컬 개발 전용) |

처음 실행할 때 frontend는 `npm ci`를 먼저 하므로 화면이 뜰 때까지 수십 초 걸릴 수 있습니다.

> 화면은 `127.0.0.1:5173` 또는 `localhost:5173`으로 여세요. 상태를 바꾸는 요청은 `Origin`이
> `ALLOWED_ORIGINS`에 있어야 하므로, 다른 주소(예: 다른 포트)로 열면 저장·로그인이 403으로 거부됩니다.

## 첫 관리자 만들기

기본 계정이나 기본 비밀번호는 없습니다. 서비스가 떠 있는 상태에서 CLI로 만듭니다.
비밀번호는 화면에 표시되지 않는 대화형 입력으로 두 번 받습니다(명령행 인자로 넘기지 않습니다).

```bash
docker compose exec backend python -m app.cli create-admin --login-id admin --display-name 관리자
# 새 비밀번호: (10자 이상 128자 이하, 조합 규칙 없음. 긴 문장형을 권장)
# 새 비밀번호 확인:
```

남에게 넘겨줄 관리자 계정은 `--must-change-password`를 붙여 만듭니다. 그 계정은 첫 로그인에서 비밀번호를 바꿔야 다른 화면을 쓸 수 있습니다.

- 아이디는 영문 소문자·숫자·`.`·`_`·`-`, 3~64자입니다(대문자로 입력해도 소문자로 저장·비교).
- 관리자가 화면에서 만든 사용자는 첫 로그인 때 비밀번호를 바꿔야 합니다.
- **비상 복구**(관리자가 비밀번호를 잊은 경우):
  `docker compose exec backend python -m app.cli reset-password --login-id admin`
  해당 사용자의 기존 로그인은 모두 종료됩니다.
- **계정 비활성화**(임시 계정 정리 등): `docker compose exec backend python -m app.cli deactivate-user --login-id <아이디>`
- **로그인 잠금 해제**(틀린 비밀번호가 쌓여 잠긴 계정): 사용자 관리 화면의 "잠금 해제" 버튼. 관리자 본인이 잠겼으면
  `docker compose exec backend python -m app.cli unlock-user --login-id <아이디>`. 비밀번호와 세션은 그대로이고 감사 로그에 남습니다.
  기존 로그인이 모두 종료됩니다. 마지막 관리자도 비활성화할 수 있으므로(화면에서는 막힘) 필요하면 `create-admin`으로 다시 만듭니다.
- CLI 작업도 감사 로그(로그 관리 화면)에 `CLI 관리자 생성`, `CLI 비밀번호 재설정`, `CLI 계정 비활성화`로 남습니다.

## 인증·권한 요약

- 로그인하면 HttpOnly 세션 쿠키가 발급됩니다. 유휴 만료(`SESSION_IDLE_TIMEOUT_MINUTES`)와
  절대 만료(`SESSION_ABSOLUTE_TIMEOUT_HOURS`, 활동해도 연장되지 않음)가 있습니다.
- 역할: admin, estimator(영업·견적), production(생산·품질), logistics(입고·출하), viewer.
  권한표는 `backend/app/permissions.py` 한 파일에 있습니다(실제 조직 확인 전 임시값).
- 메뉴 숨김은 편의 기능이며 권한 검사는 백엔드가 합니다.
- 화면 왼쪽 위에는 회사 로고·이름이 표시됩니다. 데이터 종류(`DATA_KIND`)는 가상 환경에서는 화면에 표시하지 않습니다(2026-12-23 PM 결정, 내부 표식만 유지). 실제 환경에서는 위쪽에 "실제 데이터 환경" 띠가 나옵니다.
- 메뉴 정의는 `frontend/src/features.json` 한 파일입니다. `docs/<회사>/requirements.md` 기능 표와
  ID·상위 메뉴·기능명이 다르면 CI의 동기화 검사가 실패합니다.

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
- 예전에 만든 `.env`에는 나중에 추가된 값(`COMPANY`, `DATA_KIND`, `DB_VOLUME`, `ALLOWED_ORIGINS`, `SESSION_*`, `API_DOCS_ENABLED`)이 없어서
  `... is required` 오류가 납니다. `.env.example`의 해당 줄을 `.env`에 추가하세요.
- `SESSION_COOKIE_SECURE`(코드 기본값 true)와 `API_DOCS_ENABLED`(코드 기본값 false)는 `.env.example`에서만
  로컬 http 개발용으로 각각 false/true입니다. 다른 환경에서는 그대로 복사하지 마세요.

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

## V0.5 수주 흐름 synthetic(가상) 데이터로 확인하기 (MST-03, HUB-01, HUB-02)

```bash
# 가상 품목 5건·거래처 3건을 개발 DB에 등록(DATA_KIND=synthetic에서만, 이미 있으면 건너뜀)
docker compose exec backend python -m simulator.orders seed-master
# 정상·오류 사례 엑셀 16개를 backend/.synthetic/orders/ 에 생성(커밋하지 않음, 고정 시드)
docker compose exec backend python -m simulator.orders write-files --out .synthetic/orders
```

개발 DB에 이미 확정한 수주와 수주번호가 겹치면 `--key-prefix DEMO1-`처럼 접두어를 바꿔 생성하세요.
V0.5 회의 시연 순서는 main의 `docs/demo/v05-demo-script.md`에 있습니다(내부 문서라 회사 브랜치에는 없습니다).
파일 목록과 기대 결과는 `backend/simulator/orders.py`의 `cases()`에 있습니다. 데이터 규칙은
회사 문서의 `docs/<회사>/data-requirements/sales-orders.md`(이 문서가 있는 회사 브랜치)를 보세요.

## 데이터 환경 전환과 기초데이터 양식 업로드 (KD-1, HUB-01)

데이터 환경은 **회사 × 데이터 종류**입니다. 환경마다 DB(볼륨)가 따로 있고, 한 DB에는 한 회사의 한 종류 데이터만 있습니다.

| 환경 | 환경 파일 | `COMPANY` / `DATA_KIND` | DB 이름 / 볼륨 |
|---|---|---|---|
| 가상(`.env.example` 기본) | `deploy/<회사>/synthetic.env` | <회사> / synthetic | 그 파일의 `POSTGRES_DB` / `DB_VOLUME` |
| 실제 | `deploy/<회사>/real.env` | <회사> / real | 그 파일의 `POSTGRES_DB` / `DB_VOLUME` |

환경 파일은 회사 브랜치에만 있습니다. DB 볼륨은 이 컴퓨터에 회사 × 종류마다 따로 남아 있고, 브랜치를 바꿔도 지워지지 않습니다.

DB에는 표식(회사, 종류)이 한 행 있습니다. backend는 기동할 때 이 순서로 확인합니다.

1. **사전 검사**(`python -m app.cli check-data-environment --before-migration`): 설정(`COMPANY`, `DATA_KIND`)과 표식이 다르면
   **migration도 하지 않고** 기동을 거부합니다(`DB 표식 불일치로 기동 중단(migration 하지 않음)`).
2. `alembic upgrade head`
3. 표식 확인(없으면 생성). 회사 표식이 비어 있는 이전 가상 DB는 `python -m app.cli claim-company`를 한 번 실행해야 기동됩니다.

**전환은 `.env`를 고치지 않고 같은 터미널의 환경변수로 합니다**(다른 터미널에서 compose를 실행하면 `.env`의 기본 환경으로 바뀝니다).

```bash
# 예: 실제 데이터 환경으로 전환
set -a; . deploy/<회사>/real.env; set +a
docker compose --profile cad stop backend cad-worker
docker compose up -d --force-recreate db
# 실제 데이터 DB는 backend를 띄우기 전에 백업한다(backend는 기동할 때 migration을 적용한다)
mkdir -p ~/backups/<회사> && chmod 700 ~/backups ~/backups/<회사>
f=~/backups/<회사>/${POSTGRES_DB}_$(date +%Y%m%d_%H%M%S).dump
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' > "$f" && chmod 600 "$f"
docker compose exec -T db pg_restore -l < "$f" | grep -c "TABLE DATA"   # 0보다 크면 백업 정상
docker compose --profile cad up -d --force-recreate backend cad-worker
docker compose logs backend --since 2m | grep "DB 표식"                  # "DB 표식 확인: <회사> / real"

# 기본 환경(.env)으로 돌아가기
unset COMPANY DATA_KIND DB_VOLUME POSTGRES_DB
docker compose --profile cad up -d --force-recreate db backend cad-worker

# 새 DB에는 사용자가 없으므로 처음 한 번 관리자를 만든다
docker compose exec backend python -m app.cli create-admin --login-id <아이디> --display-name <이름>
```

- **실제 데이터 DB(`DATA_KIND=real`)에 migration을 적용하기 전에는 반드시 `pg_dump` 백업을 먼저 만든다**(저장소 밖 `~/backups/<회사>/`, 날짜·시각 붙은 파일). 백업 파일은 커밋하지 않는다. 복원(`pg_restore --clean`)은 기존 데이터를 덮어쓰므로 사용자 확인 후에만 한다.
- `docker compose down -v`는 쓰지 않습니다(모든 환경의 볼륨이 지워집니다). 한 회사의 자료를 폐기할 때는 그 회사 볼륨만 지웁니다.
- 2026-11-21 이전 구조의 볼륨 `pgdata`(→ `pgdata_ot_synthetic`로 복원), `pgdata_reference`(→ `pgdata_kd_real`로 복원)는 보관 중입니다. 정리는 확인 뒤에만 합니다.
- 화면 상단에는 회사 이름(회사 프로필 `backend/app/companies/<회사>/profile.py`)과 데이터 종류가 항상 표시됩니다.
- 화면: 데이터허브관리 → 데이터통합관리 → "기초데이터 양식 업로드" 탭. 시트별 오류·경고를 보고 시트를 골라 확정합니다.
  오류 행 제외 확정은 실제 데이터(real) 환경에서만 됩니다.
- 원본 양식 파일은 저장하지 않습니다(SHA-256만). 담당자 연락처·이메일, 02 사용자 시트는 읽지 않습니다.
- 공정: 회사 프로필에 표준 공정이 있으면 양식의 공정코드는 대응표(프로필 기본값 + `COMPANY_PROCESS_MAP`)를 거쳐 원가에 쓰입니다.
  대응이 없는 공정은 0원으로 계산하지 않고 "빠진 입력값"으로 표시됩니다.

## CAD 도면 처리 (QTE-01, QTE-02)

도면 변환·추출은 별도 컨테이너 `cad-worker`(compose profile `cad`)가 합니다. 기본 `docker compose up`에는 포함되지 않습니다.

> **새로 clone한 PC에서는 T1 spike 이미지를 먼저 빌드해야 합니다(LibreDWG 소스 빌드, 약 28분).**
> `cad-worker` 이미지는 이 이미지에서 빌드된 LibreDWG(`/opt/libredwg`)를 복사합니다.
> 메모리 4~5GB 노트북에서는 빌드 중 WSL이 끊길 수 있으니 다른 컨테이너를 내리고 빌드하세요.
>
> ```bash
> docker build -t cad-spike:t1 --build-arg HOST_UID=$(id -u) --build-arg HOST_GID=$(id -g) spikes/cad
> ```

```bash
docker compose --profile cad up -d --build cad-worker   # 이미지가 있으면 1분 이내
docker compose logs -f cad-worker                       # "cad worker started"
```

- 화면: 수주견적AI관리 → CAD도면분석(업로드·상태) → 객체 인식 결과 관리(미리보기·Feature 검토·수정·확정).
- 받는 파일: `.dwg`/`.dxf`, 20MB 이하, 매직 바이트 확인. 원본은 DB에 저장하고, 변환한 DXF는 저장하지 않습니다.
- 큰 도면을 받는 회사는 회사 프로필(`cad_limits`)에 파일 크기·변환 시간·추출 시간·추출 메모리의 기본값을 따로 둔다.
  아래 변수로 값을 주면 그 값이 이긴다. 그런 회사는 `deploy/<회사>/…env`에서 `CAD_WORKER_MEM_LIMIT`도 올려 둔다.
- 처리 상한(`.env`로 바꿀 수 있음, 기본값 [가정]):

| 변수 | 기본값 | 뜻 |
|---|---|---|
| `CAD_WORKER_MEM_LIMIT` | 2g | cad-worker 컨테이너 전체 메모리 |
| `CAD_EXTRACT_MAX_MEMORY_MB` | 1536 | 추출 자식 프로세스 주소 공간 상한(가상 메모리 기준, numpy 때문에 384 이상 필요) |
| `CAD_CONVERT_MAX_MEMORY_MB` | 1024 | dwg2dxf 자식 프로세스 주소 공간 상한 |

- 시연용 가상 도면: `docker compose exec backend python -m simulator.cad write --out .synthetic/cad`
  (`backend/.synthetic/cad/`에 생김, synthetic 환경에서만 업로드).
- CI에는 dwg2dxf가 없습니다. 자동 테스트는 ezdxf로 만든 가상 DXF와 가짜 변환기 스크립트로 하고, 실제 DWG 변환은 로컬에서만 확인합니다.

## 설비 데이터 수집 (KD-IOT-01, DSH-03, PRC-02)

가상 설비(OPC-UA) → 수집기 → MQTT 브로커 → 수집 서비스 → DB 경로는 compose profile `iot`입니다. 기본 `docker compose up`에는 포함되지 않습니다. 설계와 확인 결과는 설비 구성이 있는 회사의 문서 `docs/<회사>/iot-design.md`에 있습니다.

```bash
set -a; . deploy/<회사>/synthetic.env; set +a
docker compose --profile iot up -d          # plc-sim, edge-collector, mqtt, iot-ingest (+ iot-init 한 번)
docker compose --profile iot ps
docker compose --profile iot stop plc-sim edge-collector mqtt iot-ingest   # 멈추기(볼륨은 남는다)
```

- 화면: `AI 대시보드 > 설비상태 모니터링`, `공정관리 > 공정 데이터 모니터링`. 가상 설비의 값이지만 화면에는 따로 표시하지 않습니다(2026-12-23 PM 결정).
- 브로커 계정·비밀번호·주제 권한은 `iot-init`이 회사 × 데이터 종류별 볼륨에 자동으로 만듭니다. `.env`에 넣을 것이 없습니다.
- 가상 PLC는 가상 데이터 환경(`DATA_KIND=synthetic`)에서만 뜹니다. 실제 데이터 환경에서는 종료합니다.
- 장애 확인: `docker compose stop mqtt` 후 잠시 뒤 `docker compose --profile iot start mqtt` → 멈춘 동안의 값이 순서대로 들어옵니다(수집 서비스 `iot-ingest`도 같음).
- 메모리: 네 컨테이너 합계 약 260 MB(측정값은 설계 문서 5절).
- 이 브랜치부터 DB에 테이블 2개가 추가됩니다(migration 0012). **실제 데이터 환경을 띄우기 전에 `pg_dump` 백업을 먼저 만드세요**(위 "데이터 환경 전환").

## 데이터 요청 템플릿 만들기

```bash
# CAD 도면 목록·수주·BOM·견적서·공정과 역공학 요청 템플릿 17개(모두 22개)를 backend/.data-requests/ 에 생성(커밋하지 않음)
docker compose exec backend python -m data_requests.templates --out .data-requests
```

요청 문서와 연결 키, 미확보 데이터 목록은 `docs/<회사>/data-requests/README.md`(요청 문서를 저장소에 두는 회사 브랜치)를 보세요.

## 테스트, 린트, 타입 검사

`docker compose up`으로 서비스가 떠 있는 상태에서 실행합니다.

```bash
# 백엔드 (테스트는 db-test 컨테이너의 app_test DB만 사용)
docker compose exec backend ruff check .
docker compose exec backend ruff format --check .
docker compose exec backend mypy app tests alembic simulator data_requests
docker compose exec backend pytest

# 프런트엔드
docker compose exec frontend npm run lint        # oxlint
docker compose exec frontend npm run typecheck   # tsc --noEmit
docker compose exec frontend npm run build

# 브랜치 범위·요구사항 동기화·회사 고유의 말 검사 (표준 라이브러리만 사용, 저장소를 읽기 전용으로 연결)
docker run --rm --user "$(id -u):$(id -g)" -e PYTHONDONTWRITEBYTECODE=1 \
  -v "$PWD":/repo:ro -w /repo python:3.12-slim \
  sh -c 'python -m unittest discover -s scripts -p "test_*.py" && python scripts/check_branch_scope.py \
    && python scripts/check_features_sync.py && python scripts/check_company_words.py'

# 문서-정의 일치 검사: docs/<회사>/data-requests/ 필드 표가 backend/data_requests/specs.py 생성 결과와 같은지
# (요청 문서 폴더가 있는 회사 브랜치에서)
docker compose run --rm --no-deps -v "$PWD/docs:/docs:ro" backend \
  python -m data_requests.check_docs --docs /docs/<회사>/data-requests
# specs.py를 바꾼 뒤 문서 표를 다시 생성할 때(:ro 없이 연결)
docker compose run --rm --no-deps -v "$PWD/docs:/docs" backend \
  python -m data_requests.check_docs --docs /docs/<회사>/data-requests --write
```

main(회사 없음)에서는 backend 서비스가 뜨지 않으므로 테스트 DB만 켜고 한 번씩 실행합니다.

```bash
docker compose up -d --wait db-test
docker compose run --rm --no-deps backend sh -c \
  'ruff check . && ruff format --check . && mypy app tests alembic simulator data_requests && pytest -q'
docker compose run --rm --no-deps frontend sh -c 'npm run lint && npm run typecheck && npm run build'
```

테스트 안전장치: `TEST_DATABASE_URL`이 비어 있거나, DB 이름이 `_test`로 끝나지 않거나, `DATABASE_URL`과 같은 DB(호스트·포트·DB 이름)를 가리키면 pytest는 DB에 접속하기 전에 중단합니다.

## 브라우저 자동 테스트 (Playwright)

```bash
scripts/dev.sh e2e                 # 전체(약 3~10분). 테스트 전용 스택에서 돈다(개발용 DB는 건드리지 않는다)
scripts/dev.sh e2e -g "출하관리"    # 이름에 그 글자가 든 화면만
```

- 묶음은 회사 폴더(`frontend/e2e/companies/<회사>/`)에 있고 회사 브랜치에서만 돈다. 그 회사의 화면 확인 순서와 기존 화면을 브라우저로 그대로 따라 한다. 화면마다 콘솔 오류와 실패한 API 요청이 있으면 실패로 센다(일부러 낸 거부 응답은 제외).
- 결과표와 캡처는 저장소 밖 `~/e2e-results/<회사>/<날짜>/<실행 번호>/`에 생긴다(`index.html`, `NN.png`). 회사마다 폴더가 따로다(2026-11-28 이전 결과는 `~/kd-e2e/`에 남아 있다).
- **테스트 전용 스택**(compose profile `e2e`: `db-e2e` + `backend-e2e` + `frontend-e2e`)을 실행할 때마다 새로 띄운다. DB(`app_<회사>_e2e`)는 메모리에만 있어 매번 비어 있고, 생성기(수주~클레임 80건, 도면·견적 흐름 6건, 품목·거래처)로 새로 채운다. 끝나면 스택을 내린다. 개발용 가상 DB에는 테스트 자료가 들어가지 않는다. Agent 평가(`scripts/dev.sh agent-eval`)도 같은 스택에서 돈다.
- 회사는 지금 떠 있는 개발 환경의 회사를 따른다(가상 환경이어야 한다). 실패 원인을 볼 때는 `KEEP_TEST_STACK=1 scripts/dev.sh e2e …`로 스택을 남겨 둔다.
- 테스트 계정 5개(`e2e_admin`, `e2e_est`, `e2e_prod`, `e2e_logi`, `e2e_view`)는 테스트용 DB에 CLI(`ensure-test-user`)로 만든다. 비밀번호는 실행마다 무작위로 만들어 환경변수로만 넘긴다(파일·로그에 남기지 않는다).
- 시연 전에 자료를 그날 날짜 기준으로 다시 넣을 때: `scripts/demo_reset.sh <회사>`(개발 컴퓨터와 시연 서버에서 같다). 회사 이름을 한 번 더 입력받고, `~/backups/<회사>/`에 백업한 뒤 업무 자료를 비우고 다시 채운다. 로그인 계정·감사 기록·기준정보·설비 자료는 그대로 두고, 실제 자료 환경에서는 거부한다. 도중에 실패하면 그 백업으로 되돌린다.
- 개발용 가상 DB를 처음 상태로 되돌릴 때: `scripts/dev.sh reset-synthetic <회사>`(백업 → 새로 만들기 → 생성기로 채우기. 사용자 계정도 사라지므로 끝난 뒤 `scripts/dev.sh admin`으로 관리자를 만든다).
- Playwright 버전은 `frontend/package.json`의 `@playwright/test`와 `docker-compose.yml`의 `e2e` 이미지 태그가 같아야 한다(지금 1.65.1). 이미지는 약 3.7GB다.
- CI에는 아직 넣지 않았다.
- **읽기 전용 화면 점검**: `scripts/dev.sh e2e-readonly`는 지금 떠 있는 환경(가상·실제 모두)에서 45개 화면을 열어만 본다. 자료를 만들지 않고, 조회가 아닌 요청은 브라우저에서 막는다(보내려 하면 실패). 가상 환경에서는 테스트 관리자 계정을 잠깐 켜고, 실제 환경에서는 테스트 계정을 만들지 않고 본인 계정의 아이디·비밀번호를 물어본다.

## 배포 준비 (로컬에서 확인하는 것까지)

배포는 회사 브랜치에서 한다. 서버에 올리는 순서·비용·받을 것·점검 목록은 그 회사의 배포 문서(`docs/<회사>/deploy-aws.md`, 있는 회사만)에 있다.

```bash
scripts/build_prod_images.sh <회사> <이미지 접두어>   # 배포용 이미지 3개(api, worker, frontend)를 만들고 검사한다
scripts/dev.sh e2e-prod                          # 배포용 이미지로 전체를 띄워 브라우저 자동 테스트(HTTPS, 운영 설정 그대로)
scripts/dev.sh restore-check                     # 백업·복원 연습: 가상 DB를 백업해 새 DB로 복원하고 행 수를 견준다
scripts/dev.sh deliverables                      # 산출물 초안(요구사항 추적표·기능대비표·테스트 결과서) 다시 만들기
```

- 배포용 이미지에는 그 회사의 폴더만 들어간다. `scripts/check_prod_image.sh`가 이미지의 모든 층에서 다른 회사 폴더·이름, 테스트, 개발 도구가 없는지 본다.
- 배포 구성(`docker-compose.prod.yml`)은 기동할 때 운영 설정을 검사한다(`APP_ENV=production`): HTTPS 전용 쿠키, https 허용 출처, API 문서 꺼짐, 앞단 프록시 수. 하나라도 어기면 뜨지 않는다.
- 로그인 시도 제한: 15분 안에 계정별 5회, 접속 주소별 20회 실패하면 잠근다(설정값 `LOGIN_*`). 잠긴 동안에도 응답은 틀렸을 때와 같다.
- 배포 값 파일(`deploy/<회사>/prod.env`)과 인증서는 커밋하지 않는다(예시: `deploy/<회사>/prod.env.example`).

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
- 의존성 추가 전에는 허용 목록(main의 `docs/tasks/01-walking-skeleton.md`)을 확인하세요.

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
