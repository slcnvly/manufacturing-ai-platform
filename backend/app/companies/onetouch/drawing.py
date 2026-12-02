"""도면 정의(이 회사 전용): 현장 도면에서 부재 줄을 뽑는다.

이 회사의 도면은 현장 단위의 구조물 도면이고, 견적에 쓰는 값은 부재의 규격·길이·수량이다.
도면 한 장에서 값 한 벌(항목)을 읽지 않는다 → 읽는 항목(features)이 없다.
부재 줄 규칙은 member_rules.py에 있고, 추출 프로그램은 drawing_rules.py를 거쳐 부른다.
(2026-12-02 이전에는 가상 제품도에서 항목 10개를 읽는 정의가 있었다. 실제 자료와 맞지 않아 지웠다.)
"""

from app.cad_features import DrawingSpec

DRAWING = DrawingSpec(rules_module="app.companies.onetouch.drawing_rules")
