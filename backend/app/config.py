"""애플리케이션 설정. 모든 값은 환경변수에서 읽는다."""

from decimal import Decimal
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.company import load_profile

# 데이터 종류(CLAUDE.md "데이터 출처"): 가상 / 실제. 회사는 COMPANY가 따로 정한다.
DataKind = Literal["synthetic", "real"]


class Settings(BaseSettings):
    # .env 파일은 읽지 않는다. 값은 docker-compose.yml의 environment: 로만 전달된다.
    model_config = SettingsConfigDict(extra="ignore")

    # SecretStr: print/repr/로그에 비밀번호가 포함된 URL이 그대로 나오지 않게 한다.
    database_url: SecretStr

    # 이 실행 환경의 회사. 기본값 없음: 없으면 기동하지 않는다(두 회사 분리, decisions.md).
    # DB의 회사 표식과 다르면 기동을 거부한다(app/data_environment.py).
    company: str = Field(min_length=2, max_length=16)
    # 데이터 종류(가상 / 실제). 회사 × 종류마다 DB가 따로다. 기본값 없음(잘못된 표시 방지).
    data_kind: DataKind
    # 양식 공정코드 → 회사 표준 공정 대응표 덮어쓰기(JSON 객체, 값 null = 대응 없음).
    # 비어 있으면 회사 프로필 기본값만 쓴다.
    company_process_map: str = Field(default="", max_length=4000)

    # 상태 변경 요청의 Origin 헤더가 있으면 이 목록과 정확히 일치해야 한다(쉼표 구분).
    # 기본값 없음: 배포 환경마다 반드시 명시한다.
    allowed_origins: str

    # 세션 쿠키 Secure 속성. 기본값 true(HTTPS 전용). 로컬 http 개발에서만 false로 둔다.
    session_cookie_secure: bool = True
    # 유휴 만료(마지막 활동 이후)와 절대 만료(로그인 시점 이후, 연장하지 않음)
    session_idle_timeout_minutes: int = Field(default=30, gt=0)
    session_absolute_timeout_hours: int = Field(default=12, gt=0)

    # 비밀번호 길이 정책. NFKC 정규화 후 길이로 센다.
    # 최소 10자(사용자 결정 2026-11-25).
    # 그전에는 NIST SP 800-63B-4의 단일 인증 요소 기준인 15자였다.
    # 화면의 안내(frontend/src/pages/passwordRules.ts의 PASSWORD_MIN)도 같은 값으로 맞춘다.
    password_min_length: int = Field(default=10, gt=0)
    password_max_length: int = Field(default=128, gt=0)

    # /docs, /redoc, /openapi.json 공개 여부. 기본값 false. 로컬 개발에서만 true로 둔다.
    api_docs_enabled: bool = False

    # ---- 로그인 시도 제한(ADM-01). 값은 [가정]: 15분 안에 계정별 5회, 접속 주소별 20회
    # 실패하면 잠근다. 잠긴 동안에는 맞는 비밀번호도 받지 않고, 응답은 틀렸을 때와 같다.
    login_max_failures_per_account: int = Field(default=5, gt=0)
    # 접속 주소 기준은 계정 기준보다 느슨하게 둔다(사무실이 주소 하나를 함께 쓰는 경우) [가정]
    login_max_failures_per_address: int = Field(default=20, gt=0)
    login_lock_minutes: int = Field(default=15, gt=0)
    # 앞단 프록시(웹 서버, 로드 밸런서)의 수. 0이면 X-Forwarded-For를 전혀 보지 않고 직접 붙은
    # 주소를 쓴다. n이면 X-Forwarded-For의 뒤에서 n번째 값(= 우리 프록시가 붙인 값)만 믿는다.
    # 클라이언트가 직접 써 보낸 앞쪽 값은 믿지 않는다.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)
    # 배포 환경 표시. production이면 기동할 때 운영 설정을 검사해 안전하지 않으면 뜨지 않는다
    # (app/production_check.py).
    app_env: Literal["development", "production"] = "development"
    # 주기 실행(app/scheduler.py): 알림 점검, 문서 색인 대기 처리. 배포 환경에서만 켠다.
    scheduler_enabled: bool = False
    scheduler_interval_seconds: int = Field(default=300, ge=10)

    # 수주 엑셀 업로드 상한(HUB-01). 기본값은 V0.5 승인값(docs/decisions.md).
    order_upload_max_file_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    # 압축 해제 총량과 파일(zip 항목)별 압축 비율 상한(zip bomb 방지)
    order_upload_max_uncompressed_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    order_upload_max_compression_ratio: int = Field(default=100, gt=0)
    # 헤더를 뺀 데이터 행 수 상한(완전히 빈 행은 세지 않는다)
    order_upload_max_rows: int = Field(default=20_000, gt=0)

    # ---- CAD 도면 분석(QTE-01, QTE-02). 기본값은 승인값(파일 20MB) 외에는 [가정].
    cad_upload_max_file_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    # SVG 미리보기 상한(바이트). 넘으면 "미리보기 없음"
    cad_preview_max_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    # 엔터티가 이보다 많은 도면은 SVG를 그리지 않는다 [가정]
    # (실측: 큰 도면은 그리기가 추출 시간 상한 120초를 넘김)
    cad_preview_max_entities: int = Field(default=50_000, gt=0)
    # LibreDWG dwg2dxf 실행 파일(cad-worker 이미지에만 있다). subprocess로만 호출한다.
    # 표 형식 표제란 라벨 사전(Feature 이름 → 라벨 표기 목록, JSON). "_"로 시작하는 이름은 값이 아닌
    # 머리글. 비워 두면 회사 도면 정의의 기본값(app.company.drawing_table_labels) [가정]
    cad_table_labels: dict[str, list[str]] | None = None
    cad_dwg2dxf_path: str = "dwg2dxf"
    cad_convert_timeout_seconds: int = Field(default=60, gt=0)
    # 자식 프로세스 주소 공간 상한(MB, RLIMIT_AS). 넘으면 메모리 부족 실패로 기록한다.
    cad_convert_max_memory_mb: int = Field(default=1024, gt=0)
    cad_extract_timeout_seconds: int = Field(default=120, gt=0)
    cad_extract_max_memory_mb: int = Field(default=1536, gt=0)
    cad_worker_poll_seconds: float = Field(default=2.0, gt=0)
    # 실행 중 작업의 heartbeat가 이보다 오래되면 멈춘 것으로 보고 다시 대기(시도 상한 안) 또는 실패
    cad_job_stale_seconds: int = Field(default=600, gt=0)
    cad_job_max_attempts: int = Field(default=2, gt=0)

    # ---- BOM 생성·규칙 원가(QTE-04, QTE-03). 업무 규칙 값은 모두 [가정](docs/decisions.md QTE-2).
    # 시스템용 산식 길이 상한(문자)
    qte_formula_max_length: int = Field(default=200, gt=0)
    # 산식에서 쓰는 상수(쉼표 구분 이름=값, mm). 예: 판재 폭·길이
    qte_formula_constants: str = "plate_width=1219,plate_length=2438"
    # 재질별 밀도(g/cm³, 쉼표 구분 재질=값). 재질 이름은 공백·하이픈을 빼고 대문자로 비교,
    # STS는 SUS와 같게 본다. 목록에 없는 재질은 "밀도 없음"(빠진 입력값)
    qte_material_densities: str = "SUS304=7.93,SUS304L=7.93,SUS316=7.98,SUS316L=7.98,SS400=7.85"
    # 규칙 원가의 구조. 빈 값이면 회사 프로필의 값을 쓴다(app.company.cost_structure)
    qte_cost_structure: Literal["", "process_hours", "quote_structure"] = ""
    # 견적 구조에서 구매품으로 세는 자재: 자재 형태(양식 05)가 이 말로 시작하는 품목
    qte_purchase_form_prefix: str = "구매품"
    # 17 단가 유형 코드값(양식 코드목록 "단가 유형")
    qte_rate_type_material: str = "자재(재질·두께)"
    qte_rate_type_labor: str = "임률(공정)"
    qte_rate_type_indirect: str = "간접비율"
    qte_rate_type_outsource: str = "외주 가공"
    # 외주 공정 코드(쉼표 구분, 08 공정 코드). 양식에 외주 여부 열이 없어 설정으로 지정한다 [가정]
    qte_outsourced_process_codes: str = ""
    # 임률 단위가 원/md일 때 하루 공수(h)
    qte_labor_hours_per_day: Decimal = Field(default=Decimal("8"), gt=0)
    # 견적서(QTE-03): 견적번호 접두어(번호 = 접두어-YYYYMMDD-일련번호)와 유효 기간(일) [가정]
    qte_quote_no_prefix: str = Field(default="QT", min_length=1, max_length=10)
    qte_quote_valid_days: int = Field(default=30, gt=0)
    # 금액 반올림: 단위(1 = 원 단위)와 방식. 줄 금액마다 반올림하고 합계는 반올림한 줄 금액의 합
    qte_amount_quantum: Decimal = Field(default=Decimal("1"), gt=0)
    qte_amount_rounding: Literal["ROUND_HALF_UP", "ROUND_HALF_EVEN", "ROUND_DOWN", "ROUND_UP"] = (
        "ROUND_HALF_UP"
    )

    # 견적 작성(QTE-03, 값의 상태): 추천에 쓰는 지난 견적의 기간(일). 그보다 오래된 것은 보관만 한다
    estimate_history_days: int = Field(default=730, gt=0)
    # 추천 근거 건수가 이보다 적으면 화면에서 더 눈에 띄게 표시한다 [가정]
    estimate_min_basis_count: int = Field(default=3, gt=0)
    # 견적번호 접두어(번호 = 접두어-YYMMDD-순번) [가정]
    estimate_no_prefix: str = Field(default="ES", min_length=1, max_length=10)
    # 첫 화면의 "납기 임박": 납기가 오늘부터 이 일수 안인 건(지난 것도 넣는다) [가정]
    home_due_soon_days: int = Field(default=7, ge=0, le=365)

    # ---- AI Agent (AGT-01, AGT-05). 기본값은 게이트 1 승인값(docs/agent-design.md 8.6).
    # 기본값 false. 키·모델이 비어 있거나 데이터 환경이 허용 목록에 없어도 비활성(API 503).
    agent_enabled: bool = False
    # 키는 SecretStr로만 다룬다(repr·로그에 값이 나오지 않음). 응답·이력에 넣지 않는다.
    openai_api_key: SecretStr = SecretStr("")
    # 기본 모델은 게이트 3에서 결정한다. 비어 있으면 비활성.
    openai_model: str = ""
    # Agent가 켜지는 데이터 환경(쉼표 구분). 이번 평가·시연은 synthetic만.
    agent_allowed_data_environments: str = "synthetic"
    agent_reasoning_effort: Literal["none", "low", "medium", "high"] = "low"
    # 질문당 도구 실행 상한(모델이 요청한 도구 호출 수, 검증 실패 포함)
    agent_max_tool_calls: int = Field(default=5, gt=0)
    # 질문당 모델 요청 상한(재시도 포함)
    agent_max_model_requests: int = Field(default=6, gt=0)
    # 요청별 max_output_tokens(추론 토큰 포함, OpenAI 최솟값 16)
    agent_max_output_tokens: int = Field(default=2000, ge=16)
    # 질문 전체 시간 제한(초). 남은 시간이 없으면 후속 호출을 하지 않는다.
    agent_question_timeout_seconds: int = Field(default=60, gt=0)
    # 도구 결과 최대 크기. 단위는 문자(모델에 보내는 JSON 문자열의 len), 토큰이 아니다.
    agent_tool_result_max_chars: int = Field(default=12_000, gt=0)
    agent_question_max_chars: int = Field(default=1000, gt=0)
    agent_hourly_questions_per_user: int = Field(default=20, gt=0)
    # 전체 하루(Asia/Seoul 날짜) 입력+출력 토큰 합계 상한. 넘으면 그날은 질문을 받지 않는다.
    agent_daily_token_limit: int = Field(default=2_000_000, gt=0)
    # 질문 이력 보관 기간 [가정]. 자동 삭제는 V1(현재는 값만 둔다).
    agent_history_retention_days: int = Field(default=180, gt=0)
    # 서버 비용 계산용 단가(USD, 100만 토큰당). 하나라도 비어 있으면 비용을 계산하지 않는다(NULL).
    agent_price_input_per_mtok: Decimal | None = None
    agent_price_cached_input_per_mtok: Decimal | None = None
    agent_price_output_per_mtok: Decimal | None = None

    # ---- 도면 Vision (QTE-01, QTE-02). 도면을 그림으로 바꿔 모델이 도면 종류와 값을 읽는다.
    # 꺼져 있거나 키·모델이 없거나 한도를 넘으면 규칙 결과만으로 동작한다.
    cad_vision_enabled: bool = False
    cad_vision_model: str = ""
    # Vision을 부르는 데이터 환경(쉼표 구분). 실제 도면을 보내려면 real을 더한다(승인 범위 확인).
    cad_vision_allowed_data_environments: str = "synthetic"
    # 그림 수 = 전체 1 + 확대 1 + 조각(cols × rows). 기본 4×3 = 14장(실측 "안 B")
    cad_vision_tile_cols: int = Field(default=4, ge=1, le=6)
    cad_vision_tile_rows: int = Field(default=3, ge=1, le=6)
    # 하루(Asia/Seoul 날짜) 호출 상한. 넘으면 그날은 규칙 결과만 쓴다.
    cad_vision_daily_call_limit: int = Field(default=200, ge=0)
    cad_vision_timeout_seconds: int = Field(default=180, gt=0)
    cad_vision_max_output_tokens: int = Field(default=2000, ge=16)
    # 서버 비용 계산용 단가(USD, 100만 토큰당). 하나라도 비어 있으면 비용을 계산하지 않는다(NULL).
    cad_vision_price_input_per_mtok: Decimal | None = None
    cad_vision_price_cached_input_per_mtok: Decimal | None = None
    cad_vision_price_output_per_mtok: Decimal | None = None
    # ---- Autodesk 도면 읽기 비교 (QTE-01, QTE-02). app/cad_autodesk.py. 기본은 꺼짐.
    # 꺼져 있거나 키가 없으면 비교 화면이 보이지 않는다.
    aps_enabled: bool = False
    aps_client_id: str = ""
    aps_client_secret: SecretStr = SecretStr("")
    # 도면을 보내는 데이터 환경(쉼표 구분). 실제 도면을 보내려면 real을 더한다(승인 범위 확인).
    aps_allowed_data_environments: str = "synthetic"
    # 도면 하나의 처리 시간 상한(초). AutoCAD 엔진이 받는 최댓값은 3600
    aps_timeout_seconds: int = Field(default=300, gt=0, le=3600)
    # 월 무료 처리 시간(공식 요금표 2025-12 확인: AutoCAD 5시간)과 스스로 멈추는 비율(%)
    aps_free_hours_per_month: Decimal = Field(default=Decimal(5), gt=0)
    aps_stop_percent: int = Field(default=80, gt=0, le=100)
    aps_result_max_bytes: int = Field(default=400 * 1024 * 1024, gt=0)
    # 그림 그리기(자식 프로세스) 제한
    cad_render_timeout_seconds: int = Field(default=120, gt=0)
    cad_render_max_memory_mb: int = Field(default=1536, gt=0)
    # 도면 종류 → 그 종류에서 읽는 항목 [가정: 현업 확인 전]. 목록에 없는 항목은 "해당 없음"이 된다.
    # 종류 코드와 기본값은 회사 도면 정의에 있다(app.company.drawing_kind_features).
    # 비워 두면 그 값.
    cad_drawing_kind_features: dict[str, list[str]] | None = None
    # PDF 도면(QTE-01): 쪽 수 상한과 쪽을 그림으로 그릴 때의 해상도 배율(1 = 72dpi)
    cad_pdf_max_pages: int = Field(default=10, gt=0, le=100)
    cad_pdf_render_scale: float = Field(default=2.0, gt=0, le=6)

    # ---- 문서 검색 (INB-05, SHP-05). Agent가 켜져 있을 때만 동작한다(같은 키·같은 환경 조건).
    # 임베딩 모델. 비어 있으면 색인·검색을 하지 않는다. 벡터 차원(1536)은 DB 열에 고정돼 있다.
    rag_embedding_model: str = ""
    # 서버 비용 계산용 단가(USD, 100만 토큰당). 비어 있으면 비용을 계산하지 않는다(NULL).
    rag_price_embedding_per_mtok: Decimal | None = None
    # 문서 파일 크기 상한(바이트)과, 본문을 나누는 한 부분의 최대 길이(문자)
    rag_upload_max_bytes: int = Field(default=512_000, gt=0)
    rag_chunk_max_chars: int = Field(default=900, ge=200, le=4000)
    # 질문 한 번에 Agent에게 주는 부분 수와, 이보다 덜 비슷한 부분은 주지 않는 기준(코사인 유사도)
    rag_top_k: int = Field(default=4, gt=0, le=10)
    # 기준값 0.48 [가정]: 가상 문서 평가 문항으로 잰 분포(2026-11-23, text-embedding-3-small) —
    # 답이 있는 질문의 정답 부분은 0.505 이상, 답이 없는 질문의 가장 가까운 부분은 0.457 이하.
    # 그 사이 값이다. 문항 14개로 정한 값이고 사이가 좁으므로(0.048) 실제 문서가 오면 다시 잰다
    # (python -m simulator.agent_eval_docs similarity). 기준을 넘는 부분이 없으면 "문서에 없음".
    rag_min_similarity: Decimal = Field(default=Decimal("0.48"), ge=0, le=1)
    # 하루(Asia/Seoul 날짜) 임베딩 토큰 합계 상한. 넘으면 그날은 색인·검색을 하지 않는다.
    rag_daily_embedding_token_limit: int = Field(default=500_000, gt=0)

    # ---- 설비 수집 (KD-IOT-01, DSH-03, PRC-02)
    # 메시지 주제 접두어(회사별). 비어 있으면 COMPANY 값을 쓴다.
    iot_topic_prefix: str = Field(default="", max_length=64)
    # 마지막 수신 뒤 이 시간이 지나면 "수신 끊김" 경고 [가정: 수집 주기 2초의 15배]
    iot_stale_after_seconds: int = Field(default=30, gt=0)
    # 가동률 집계에서 표본 사이 간격이 이보다 길면 "수신 없음"으로 보고 분모에서 뺀다 [가정]
    iot_gap_seconds: int = Field(default=30, gt=0)
    # 받는 본문 크기 상한(바이트)과, 형식 오류 기록에 남기는 본문 길이 상한(문자)
    iot_payload_max_bytes: int = Field(default=4096, gt=0)
    iot_rejected_payload_max_chars: int = Field(default=2000, gt=0)

    # ---- 바깥 상태 서버에서 당겨 읽기 (REQ-IOT, DSH-03, PRC-02). app/iot/ext_status/
    # 회사 프로필에 상태 원본 모듈이 있는 회사만 쓴다. 기본은 꺼짐.
    ext_status_enabled: bool = False
    # 가상 데이터 환경에서 실제 설비 상태만 따로 담는 DB의 이름(같은 DB 서버, 소문자·숫자·밑줄).
    # 비어 있으면 나누지 않는다. 쓰는 조건과 만드는 법: app/iot/ext_status/store.py
    ext_status_db_name: str = Field(default="", pattern=r"^([a-z][a-z0-9_]{0,62})?$")
    ext_status_base_url: str = Field(default="", max_length=500)
    ext_status_login_id: str = Field(default="", max_length=200)
    # 비밀번호: 값(EXT_STATUS_PASSWORD) 또는 파일 경로(EXT_STATUS_PASSWORD_FILE) 가운데 하나만.
    # 둘 다 있으면 수집기가 뜨지 않는다. repr·로그·응답에 나오지 않게 SecretStr로만 다룬다.
    ext_status_password: SecretStr = SecretStr("")
    ext_status_password_file: str = Field(default="", max_length=500)
    ext_status_device_id: str = Field(default="", max_length=200)
    # 읽는 주기(초). 5 미만이면 수집기가 뜨지 않는다(app/iot/ext_status/collector.py)
    ext_status_poll_seconds: int = 5
    # 이력을 한 번에 받는 수의 상한
    ext_status_history_max: int = Field(default=5000, ge=1, le=5000)
    # 처음 켤 때(라인에 받은 것이 없을 때) 한 번만 이만큼 과거부터 받는다(분). 기본 1일
    ext_status_first_window_minutes: int = Field(default=1440, gt=0)
    # 연결 실패 뒤 다시 시도할 때까지 쉬는 시간(초)
    ext_status_retry_seconds: int = Field(default=30, gt=0)
    # 한 바퀴에서 이어 받는 횟수의 상한(받은 수가 상한과 같을 때 이어 받는다)
    ext_status_catchup_rounds: int = Field(default=20, gt=0)
    # 원본·측정값 보관 기간(일). 지난 것은 분 단위로 요약한 뒤 지운다(상태가 바뀐 줄은 남긴다)
    ext_status_retention_days: int = Field(default=14, gt=0)
    # 원본이 "수집지연"이라고 한 스냅샷을 수신 없음으로 볼지(true면 상태 행을 만들지 않는다)
    ext_status_stale_as_gap: bool = True
    # 이 실행 환경의 이름. 회사 프로필의 ext_status_collector_place와 같아야 수집기가 돈다
    ext_status_place: str = Field(default="", max_length=64)
    # 바깥 서버가 주는 시각의 시간대(시간대 없는 시각을 UTC로 바꿀 때 쓴다)
    ext_status_time_zone: str = Field(default="Asia/Seoul", max_length=64)

    # 입고관리(INB-01): 서버가 부여하는 원자재 LOT 번호의 접두어 [가정: 실제 번호 체계 확인 전]
    material_lot_prefix: str = Field(default="RM", pattern=r"^[A-Z0-9]{1,10}$")
    # 출하관리(SHP-01): 서버가 부여하는 출하번호·제품 LOT 번호의 접두어 [가정: 번호 체계 확인 전]
    shipment_prefix: str = Field(default="SH", pattern=r"^[A-Z0-9]{1,10}$")
    product_lot_prefix: str = Field(default="FG", pattern=r"^[A-Z0-9]{1,10}$")
    # 출하현황(DSH-04)·Agent 납기 위험: 납기까지 며칠 이내를 "가까운 납기"로 볼지 [가정: 7일]
    delivery_soon_days: int = Field(default=7, ge=0, le=365)
    # 납기를 지킨 비율과 납기 차이 분포를 보이는가. 비우면 회사 프로필(hide_real_delivery_rate)이
    # 정하고, 시스템 설정(ADM-04)에서 켜고 끌 수 있다
    delivery_rate_visible: bool | None = None
    # 공정실적관리(PRC-01): 서버가 부여하는 작업지시번호의 접두어 [가정: 번호 체계 확인 전]
    work_order_prefix: str = Field(default="WO", pattern=r"^[A-Z0-9]{1,10}$")
    # 클레임분석(SHP-04): 서버가 부여하는 클레임 번호의 접두어 [가정: 번호 체계 확인 전]
    claim_prefix: str = Field(default="CL", pattern=r"^[A-Z0-9]{1,10}$")
    # 작업조건관리(PRC-03): 실제 값이 표준에서 이 비율(%) 넘게 벗어나면 "차이 큼" [가정: 20%]
    # 화면(시스템 설정, ADM-04)에서 바꾸면 그 값이 먼저다.
    work_deviation_percent: Decimal = Field(default=Decimal("20"), gt=0, le=1000)
    # 견적 ML분석(QTE-05·06): 학습한 모델 파일을 두는 폴더. 그 아래 <회사>/<데이터 종류>/ 로 나뉜다.
    # 모델 파일은 커밋하지 않는다(학습 명령으로 다시 만든다).
    ml_model_dir: str = ".ml-models"

    @property
    def iot_prefix(self) -> str:
        return self.iot_topic_prefix or self.company

    @field_validator("company")
    @classmethod
    def _company_is_installed(cls, value: str) -> str:
        # 설치되지 않은 회사 코드면 여기서 실패한다(기동 불가). 프로필 내용은 검사만 하고 버린다.
        load_profile(value)
        return value

    @property
    def allowed_origin_set(self) -> frozenset[str]:
        return frozenset(o.strip() for o in self.allowed_origins.split(",") if o.strip())

    @property
    def cad_vision_allowed_environment_set(self) -> frozenset[str]:
        return frozenset(
            e.strip() for e in self.cad_vision_allowed_data_environments.split(",") if e.strip()
        )

    @property
    def aps_allowed_environment_set(self) -> frozenset[str]:
        return frozenset(
            e.strip() for e in self.aps_allowed_data_environments.split(",") if e.strip()
        )

    @property
    def agent_allowed_environment_set(self) -> frozenset[str]:
        return frozenset(
            e.strip() for e in self.agent_allowed_data_environments.split(",") if e.strip()
        )


@lru_cache
def get_settings() -> Settings:
    """설정 객체는 처음 호출될 때 한 번만 만든다(import 시점에는 만들지 않는다)."""
    return Settings()
