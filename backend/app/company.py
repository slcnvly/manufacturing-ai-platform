"""회사 프로필 로더(두 트랙 분리, decisions.md 2026-11-21).

- 공통 코드는 회사 이름·회사별 값을 직접 갖지 않고 `profile_for(settings)`만 읽는다.
- 설정된 회사(COMPANY)의 프로필 모듈 하나만 import한다. 다른 회사 모듈은 읽지 않는다.
- 공정: 회사 표준 공정 목록과 "양식 공정코드 → 표준 공정" 대응표를 둔다.
  대응표는 프로필 기본값에 설정값(COMPANY_PROCESS_MAP, JSON)을 덮어쓴다.
"""

import importlib
import json
import pkgutil
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

import app.companies

if TYPE_CHECKING:
    from app.config import Settings

# 회사 코드 형식. 공통 코드에는 회사 코드 목록을 적지 않는다(설치된 회사 폴더로 판단).
COMPANY_CODE_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,15}$")


def installed_companies() -> tuple[str, ...]:
    """이 실행 환경에 들어 있는 회사 폴더(app/companies/<회사>) 목록."""
    return tuple(sorted(m.name for m in pkgutil.iter_modules(app.companies.__path__) if m.ispkg))


class CompanyConfigError(ValueError):
    """회사 설정값 형식 오류(고정 문구만 담는다)."""


@dataclass(frozen=True)
class StandardProcess:
    code: str
    name: str
    # 외주 공정이면 임률 대신 외주 가공 단가로 계산한다.
    outsourced: bool = False


@dataclass(frozen=True)
class CompanyProfile:
    code: str
    # 화면 상단·요청 템플릿 파일 이름에 쓰는 회사 표시 이름
    display_name: str
    # 회사 표준 공정. 비어 있으면 공정 대응을 하지 않는다(양식 공정코드를 그대로 쓴다).
    standard_processes: tuple[StandardProcess, ...] = ()
    # 양식 공정코드 → 표준 공정 코드. None = "대응 없음"(현업 확인 항목)
    form_process_map: Mapping[str, str | None] = field(default_factory=dict)
    # 대응표 기본값 가운데 현업 확인 전에 임시로 이어 둔 양식 공정코드 [가정].
    # 이 연결로 계산한 원가 줄에는 "확인 필요" 메모가 붙는다. 설정값으로 덮어쓰면 확정으로 본다.
    assumed_process_codes: frozenset[str] = frozenset()
    # 회사 열이 생기기 전(migration 0011 이전) DB 표식에서 이 회사의 실제 데이터를 뜻하던 값.
    # migration 전 사전 검사(app/data_environment.precheck)가 쓴다.
    legacy_real_environment: str = ""


@dataclass(frozen=True)
class ProcessResolution:
    """양식 공정코드 하나를 표준 공정에 대응시킨 결과.

    status:
      - "passthrough": 회사에 표준 공정 목록이 없다 → 양식 공정코드를 그대로 쓴다.
      - "mapped": 표준 공정에 대응된다(standard에 값). assumed면 임시 연결 [가정].
      - "unmapped": 대응표에 없거나 "대응 없음"으로 적혀 있다 → 계산에서 빼지 말고 빠진 입력값.
    """

    status: Literal["passthrough", "mapped", "unmapped"]
    standard: StandardProcess | None = None
    assumed: bool = False


def load_profile(code: str) -> CompanyProfile:
    if not COMPANY_CODE_PATTERN.fullmatch(code) or code not in installed_companies():
        raise CompanyConfigError("COMPANY 값이 이 실행 환경에 설치된 회사가 아닙니다.")
    module = importlib.import_module(f"app.companies.{code}.profile")
    profile = module.PROFILE
    assert isinstance(profile, CompanyProfile) and profile.code == code
    return profile


def profile_for(settings: "Settings") -> CompanyProfile:
    return load_profile(settings.company)


def _process_map_override(settings: "Settings") -> dict[str, str | None]:
    """설정값(COMPANY_PROCESS_MAP)으로 덮어쓴 대응."""
    raw = settings.company_process_map.strip()
    if not raw:
        return {}
    try:
        override = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CompanyConfigError("COMPANY_PROCESS_MAP은 JSON 객체여야 합니다.") from exc
    if not isinstance(override, dict) or not all(
        isinstance(k, str) and (v is None or isinstance(v, str)) for k, v in override.items()
    ):
        raise CompanyConfigError(
            "COMPANY_PROCESS_MAP은 {양식 공정코드: 표준 공정 코드 또는 null} 형식이어야 합니다."
        )
    return override


def process_map(settings: "Settings") -> dict[str, str | None]:
    """프로필 기본 대응표 + 설정값(COMPANY_PROCESS_MAP) 덮어쓰기."""
    merged: dict[str, str | None] = dict(profile_for(settings).form_process_map)
    merged.update(_process_map_override(settings))
    return merged


def resolve_process(settings: "Settings", form_code: str) -> ProcessResolution:
    profile = profile_for(settings)
    if not profile.standard_processes:
        return ProcessResolution("passthrough")
    target = process_map(settings).get(form_code)
    if target is None:
        return ProcessResolution("unmapped")
    assumed = (
        form_code in profile.assumed_process_codes
        and profile.form_process_map.get(form_code) == target
        and form_code not in _process_map_override(settings)
    )
    for process in profile.standard_processes:
        if process.code == target:
            return ProcessResolution("mapped", process, assumed)
    # 대응표가 표준 공정 목록에 없는 코드를 가리킨다 → 대응 없음으로 본다.
    return ProcessResolution("unmapped")
