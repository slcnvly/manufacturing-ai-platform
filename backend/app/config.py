"""애플리케이션 설정. 모든 값은 환경변수에서 읽는다."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# 데이터 출처 등급(CLAUDE.md "데이터 출처")
DataEnvironment = Literal["synthetic", "reference", "onetouch"]


class Settings(BaseSettings):
    # .env 파일은 읽지 않는다. 값은 docker-compose.yml의 environment: 로만 전달된다.
    model_config = SettingsConfigDict(extra="ignore")

    # SecretStr: print/repr/로그에 비밀번호가 포함된 URL이 그대로 나오지 않게 한다.
    database_url: SecretStr

    # 현재 데이터 환경. 화면 상단 표시와 /auth/me 응답에 쓴다. 기본값 없음(잘못된 표시 방지).
    data_environment: DataEnvironment

    # 상태 변경 요청의 Origin 헤더가 있으면 이 목록과 정확히 일치해야 한다(쉼표 구분).
    # 기본값 없음: 배포 환경마다 반드시 명시한다.
    allowed_origins: str

    # 세션 쿠키 Secure 속성. 기본값 true(HTTPS 전용). 로컬 http 개발에서만 false로 둔다.
    session_cookie_secure: bool = True
    # 유휴 만료(마지막 활동 이후)와 절대 만료(로그인 시점 이후, 연장하지 않음)
    session_idle_timeout_minutes: int = Field(default=30, gt=0)
    session_absolute_timeout_hours: int = Field(default=12, gt=0)

    # 비밀번호 길이 정책(NIST SP 800-63B-4 단일 인증 요소 기준). NFKC 정규화 후 길이로 센다.
    password_min_length: int = Field(default=15, gt=0)
    password_max_length: int = Field(default=128, gt=0)

    # /docs, /redoc, /openapi.json 공개 여부. 기본값 false. 로컬 개발에서만 true로 둔다.
    api_docs_enabled: bool = False

    # 수주 엑셀 업로드 상한(HUB-01). 기본값은 V0.5 승인값(docs/decisions.md).
    order_upload_max_file_bytes: int = Field(default=10 * 1024 * 1024, gt=0)
    # 압축 해제 총량과 파일(zip 항목)별 압축 비율 상한(zip bomb 방지)
    order_upload_max_uncompressed_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    order_upload_max_compression_ratio: int = Field(default=100, gt=0)
    # 헤더를 뺀 데이터 행 수 상한(완전히 빈 행은 세지 않는다)
    order_upload_max_rows: int = Field(default=20_000, gt=0)

    @property
    def allowed_origin_set(self) -> frozenset[str]:
        return frozenset(o.strip() for o in self.allowed_origins.split(",") if o.strip())


@lru_cache
def get_settings() -> Settings:
    """설정 객체는 처음 호출될 때 한 번만 만든다(import 시점에는 만들지 않는다)."""
    return Settings()
