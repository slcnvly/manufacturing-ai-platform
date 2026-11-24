"""도면 Feature 정의 (QTE-01 추출, QTE-02 검토·수정, QTE-04 BOM·QTE-03 견적 입력).

추출 방식(docs/decisions.md QTE 설계):
- 결정적: DXF 구조에서 그대로 읽는다(블록 속성값, 치수 측정값).
- 규칙: 도면 텍스트에서 패턴을 찾는다(Φ·T·SUS·L·kg/cm² 등). 근거와 신뢰도를 함께 남긴다.
- 사람: 검토 화면에서 확정·수정한다(모델 코드, 주요 치수 확정 등).
"""

from dataclasses import dataclass
from typing import Literal

FeatureKind = Literal["number", "text", "yn"]


@dataclass(frozen=True)
class FeatureDef:
    name: str
    label: str
    kind: FeatureKind
    unit: str | None = None
    # BOM 생성(QTE-04) 전에 확정해야 하는 Feature
    required_for_bom: bool = False


FEATURES: tuple[FeatureDef, ...] = (
    FeatureDef("drawing_no", "도면번호", "text"),
    FeatureDef("model_code", "모델 코드", "text", required_for_bom=True),
    FeatureDef("material", "주 재질", "text", required_for_bom=True),
    FeatureDef("shell_inner_diameter_mm", "동체 내경 D", "number", "mm", required_for_bom=True),
    FeatureDef("shell_height_mm", "동체 높이 H", "number", "mm", required_for_bom=True),
    FeatureDef("shell_thickness_mm", "동체 두께 t", "number", "mm", required_for_bom=True),
    FeatureDef("capacity_l", "용량", "number", "L"),
    FeatureDef("design_pressure", "설계 압력", "text"),
    FeatureDef("nozzle_count", "노즐 수", "number", "EA"),
    FeatureDef("has_jacket", "자켓 유무", "yn"),
    FeatureDef("has_agitator", "교반기 유무", "yn"),
)
FEATURE_BY_NAME = {f.name: f for f in FEATURES}

# 도면 종류(Vision이 고른다)와 종류별로 읽는 항목의 기본값 [가정: 현업 확인 전, 설정으로 덮어쓴다].
# 제작도만 치수·용량·압력을 읽는다. 부품도는 도면번호·재질·두께,
# 배치도·평면도와 명판·기타는 도면번호만.
DRAWING_KINDS: dict[str, str] = {
    "fabrication": "제작도",
    "part": "부품도",
    "layout": "배치도·평면도",
    "nameplate_other": "명판·기타",
}
DEFAULT_KIND_FEATURES: dict[str, tuple[str, ...]] = {
    "fabrication": tuple(f.name for f in FEATURES),
    "part": ("drawing_no", "model_code", "material", "shell_thickness_mm"),
    "layout": ("drawing_no", "model_code"),
    "nameplate_other": ("drawing_no", "model_code"),
}
# Vision이 읽는 항목(나머지 항목은 규칙 값만 있다)
VISION_FEATURES: tuple[str, ...] = (
    "drawing_no",
    "material",
    "shell_inner_diameter_mm",
    "shell_height_mm",
    "shell_thickness_mm",
    "capacity_l",
)
# Vision 값이 있어도 신뢰도를 "낮음"으로 두는 항목(실측에서 방법끼리 거의 맞지 않았다)
ALWAYS_LOW_CONFIDENCE: frozenset[str] = frozenset({"shell_height_mm"})
