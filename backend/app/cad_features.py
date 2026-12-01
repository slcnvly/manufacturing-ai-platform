"""도면 항목(Feature) 정의의 틀 (QTE-01 추출, QTE-02 검토·수정, QTE-04 BOM·QTE-03 견적 입력).

어떤 항목을 읽는지는 회사마다 다르다. 항목 목록·표 라벨·읽는 규칙·Vision 지시문은 회사 프로필의
도면 정의(DrawingSpec)에서만 온다(app/companies/<회사>/). 이 파일에는 틀과 읽는 함수만 있다.
회사 프로필에 도면 정의가 없으면 읽는 항목이 없다(다른 회사의 항목을 대신 쓰지 않는다).

추출 방식(docs/decisions.md QTE 설계):
- 결정적: DXF 구조에서 그대로 읽는다(블록 속성값, 치수 측정값).
- 규칙: 도면 텍스트에서 패턴을 찾는다. 근거와 신뢰도를 함께 남긴다.
- 사람: 검토 화면에서 확정·수정한다(모델 코드, 주요 치수 확정 등).

엔진이 이름으로 아는 항목은 셋뿐이다: drawing_no(도면번호), model_code(모델 코드, 표준 BOM을 찾는
열쇠), material(주 재질, 자재 단가와 원가 예측의 범주 입력). 나머지는 회사 정의가 정한다.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

FeatureKind = Literal["number", "text", "yn"]

DRAWING_NO = "drawing_no"
MODEL_CODE = "model_code"
MATERIAL = "material"


@dataclass(frozen=True)
class FeatureDef:
    name: str
    label: str
    kind: FeatureKind
    unit: str | None = None
    # BOM 생성(QTE-04) 전에 확정해야 하는 Feature
    required_for_bom: bool = False


@dataclass(frozen=True)
class DrawingSpec:
    """한 회사의 도면 정의.

    - features: 읽는 항목(순서가 화면과 원가 예측 모델의 열 순서다).
    - kinds / kind_features: 도면 종류(Vision이 고른다)와 종류별로 읽는 항목의 기본값
      (설정 CAD_DRAWING_KIND_FEATURES로 덮어쓴다).
    - table_labels: 표제란·표의 라벨 사전 기본값(설정 CAD_TABLE_LABELS로 덮어쓴다).
      "_"로 시작하는 이름은 값이 아닌 머리글이다.
    - rules_module: 글자 규칙이 있는 모듈 이름. 추출 자식 프로세스가 이 모듈만 불러 쓴다.
      rule_features(texts, dims) → {항목: 결과}, table_value(feature, text, unit) → (글자, 숫자).
    - vision_instructions / vision_fields: Vision 지시문과 "응답 필드 이름 → 항목 이름".
      vision_fields에 있는 항목만 Vision이 읽는다.
    - always_low_confidence: Vision 값이 있어도 신뢰도를 "낮음"으로 두는 항목.
    - litre_features: Vision이 단위와 함께 읽는 용량 항목(리터로 바꿔 견준다).
    - steel_grade_features: 강종 표기 차이(STS = SUS)를 같은 값으로 보는 항목.
    - formula_variables: 항목 이름 → BOM 산식의 변수 이름.
    """

    features: tuple[FeatureDef, ...] = ()
    kinds: Mapping[str, str] = field(default_factory=dict)
    kind_features: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    table_labels: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    rules_module: str = ""
    vision_instructions: str = ""
    vision_fields: Mapping[str, str] = field(default_factory=dict)
    always_low_confidence: frozenset[str] = frozenset()
    litre_features: frozenset[str] = frozenset()
    steel_grade_features: frozenset[str] = frozenset()
    formula_variables: Mapping[str, str] = field(default_factory=dict)
    # 제품 크기로 보는 산식 변수(표준 공수의 크기 구간을 고른다). 비면 크기 구간을 쓰지 않는다.
    size_variable: str = ""

    @property
    def by_name(self) -> dict[str, FeatureDef]:
        return {f.name: f for f in self.features}

    @property
    def vision_features(self) -> tuple[str, ...]:
        """Vision이 읽는 항목(나머지 항목은 규칙 값만 있다)."""
        return tuple(self.vision_fields.values())

    def default_table_labels(self) -> dict[str, list[str]]:
        return {k: list(v) for k, v in self.table_labels.items()}

    def default_kind_features(self) -> dict[str, list[str]]:
        return {k: list(v) for k, v in self.kind_features.items()}


# 도면 정의가 없는 회사: 읽는 항목이 없다.
NO_DRAWING_SPEC = DrawingSpec()
