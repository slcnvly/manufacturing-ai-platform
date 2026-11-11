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
