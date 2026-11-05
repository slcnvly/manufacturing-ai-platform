"""애플리케이션 설정. 모든 값은 환경변수에서 읽는다."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # .env 파일은 읽지 않는다. 값은 docker-compose.yml의 environment: 로만 전달된다.
    model_config = SettingsConfigDict(extra="ignore")

    # SecretStr: print/repr/로그에 비밀번호가 포함된 URL이 그대로 나오지 않게 한다.
    database_url: SecretStr


@lru_cache
def get_settings() -> Settings:
    """설정 객체는 처음 호출될 때 한 번만 만든다(import 시점에는 만들지 않는다)."""
    return Settings()
