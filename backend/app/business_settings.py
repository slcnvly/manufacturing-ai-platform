"""화면에서 바꿀 수 있는 업무 설정값 (ADM-04).

값의 우선순위: 화면에서 저장한 값(system_settings 표) → 환경변수(app.config.Settings)의 기본값.
바꿀 수 있는 것은 아래 SPECS의 키뿐이다. 비밀값(API 키, DB 접속 정보)과 번호 접두어·상한 같은
배포 설정은 여기에 넣지 않는다(환경변수로만 정한다).
"""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import SystemSetting

Kind = Literal["int", "decimal"]


@dataclass(frozen=True)
class SettingSpec:
    key: str  # Settings의 필드 이름과 같다
    label: str
    description: str
    kind: Kind
    minimum: Decimal
    maximum: Decimal
    unit: str
    used_by: str


SPECS: tuple[SettingSpec, ...] = (
    SettingSpec(
        "delivery_soon_days",
        "납기 임박 일수",
        "납기까지 이 일수 이내면 '가까운 납기'로 본다",
        "int",
        Decimal(0),
        Decimal(365),
        "일",
        "출하현황 분석, 납기 위험(Agent·알림·의사결정 지원)",
    ),
    SettingSpec(
        "qte_quote_valid_days",
        "견적 유효 기간",
        "견적서를 만들 때 유효기한 = 작성일 + 이 일수",
        "int",
        Decimal(1),
        Decimal(365),
        "일",
        "견적서(새로 만드는 견적서부터 적용)",
    ),
    SettingSpec(
        "work_deviation_percent",
        "표준 대비 차이 기준",
        "실제 값이 표준에서 이 비율 넘게 벗어나면 '차이 큼'으로 표시한다",
        "decimal",
        Decimal(1),
        Decimal(1000),
        "%",
        "작업조건관리",
    ),
)
SPEC_BY_KEY = {spec.key: spec for spec in SPECS}


class InvalidSetting(ValueError):
    """값이 숫자가 아니거나 범위를 벗어났다. 메시지는 화면에 그대로 보여 줄 수 있는 문구다."""


def parse(spec: SettingSpec, raw: str) -> int | Decimal:
    text = raw.strip()
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise InvalidSetting("숫자를 입력해 주세요.") from None
    if not number.is_finite():
        raise InvalidSetting("숫자를 입력해 주세요.")
    if spec.kind == "int" and number != number.to_integral_value():
        raise InvalidSetting("정수를 입력해 주세요.")
    if not spec.minimum <= number <= spec.maximum:
        raise InvalidSetting(
            f"{_plain(spec.minimum)} 이상 {_plain(spec.maximum)} 이하로 입력해 주세요."
        )
    return int(number) if spec.kind == "int" else number


def _plain(number: Decimal) -> str:
    return f"{number.normalize():f}"


def default_of(settings: Settings, spec: SettingSpec) -> int | Decimal:
    value = getattr(settings, spec.key)
    return int(value) if spec.kind == "int" else Decimal(value)


def value(db: Session, settings: Settings, key: str) -> int | Decimal:
    """지금 적용되는 값. 저장된 값이 깨져 있으면(범위 밖 등) 기본값을 쓴다."""
    spec = SPEC_BY_KEY[key]
    stored = db.scalar(select(SystemSetting.value).where(SystemSetting.key == key))
    if stored is not None:
        try:
            return parse(spec, stored)
        except InvalidSetting:
            pass
    return default_of(settings, spec)


def int_value(db: Session, settings: Settings, key: str) -> int:
    return int(value(db, settings, key))


def decimal_value(db: Session, settings: Settings, key: str) -> Decimal:
    return Decimal(value(db, settings, key))
