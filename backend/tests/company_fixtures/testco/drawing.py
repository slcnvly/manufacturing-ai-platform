"""자동 테스트 전용 회사의 도면 정의(실제 회사 항목이 아니다).

공통 엔진이 "회사 도면 정의대로" 움직이는지 보려는 것이다: 항목 이름·라벨·규칙·Vision 필드가
실제 회사 어느 것과도 다르다.
"""

from app.cad_features import DrawingSpec, FeatureDef

FEATURES = (
    FeatureDef("drawing_no", "도면번호", "text"),
    FeatureDef("model_code", "모델 코드", "text", required_for_bom=True),
    FeatureDef("material", "판 재질", "text", required_for_bom=True),
    FeatureDef("panel_width_mm", "판 너비 W", "number", "mm", required_for_bom=True),
    FeatureDef("panel_length_mm", "판 길이 L", "number", "mm"),
    FeatureDef("has_cover", "덮개 유무", "yn"),
)

DRAWING = DrawingSpec(
    features=FEATURES,
    kinds={"sheet": "판 도면", "other": "기타"},
    kind_features={
        "sheet": tuple(f.name for f in FEATURES),
        "other": ("drawing_no", "model_code"),
    },
    table_labels={
        "drawing_no": ("DWG NO", "도면번호"),
        "panel_width_mm": ("WIDTH", "너비"),
        "_header": ("QTY", "REMARK"),
    },
    rules_module="tests.company_fixtures.testco.drawing_rules",
    vision_instructions="시험용 지시문: 도면번호와 판 너비를 읽어라.",
    vision_fields={"drawing_no": "drawing_no", "width": "panel_width_mm"},
    always_low_confidence=frozenset({"panel_width_mm"}),
    formula_variables={"panel_width_mm": "W", "panel_length_mm": "L"},
    size_variable="W",
)
