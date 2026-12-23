"""이미 들어 있는 생성기 자료의 옛 이름 → 새 이름 (ADM-04, 2026-12-23 PM 결정).

공통 도구(simulator.relabel)가 이 짝을 읽어 DB의 글자를 고친다. 여기에는 "낱말만 지워서는" 새 이름이
되지 않는 것만 적는다(접두어만 뺀 이름은 공통 도구가 낱말을 지워 맞춘다).
"""

from simulator.onetouch import site_cad
from simulator.onetouch.site_flow import LARGE_SITE_NAME, SITE_NAME, UNIT_ITEM

PHRASES: tuple[tuple[str, str], ...] = (
    # 현장 이름
    ("가상 현장 A동", SITE_NAME),
    ("가상 대형 현장", LARGE_SITE_NAME),
    # 도면·단가표 파일 이름과 도면 머리글
    ("가상현장_부재표.dxf", site_cad.TABLE_FILE_NAME),
    ("가상현장_단품도.dxf", site_cad.PIECE_FILE_NAME),
    ("가상_단가표.xlsx", site_cad.RATE_FILE_NAME),
    ("가상 현장 도면 (synthetic) - 실제 도면 아님", site_cad.TABLE_TITLE),
    # 규격·품목(접두어 "가상-"을 뗀다)
    ("가상-C-", "C-"),
    ("가상-SQ-", "SQ-"),
    ("가상볼트", UNIT_ITEM[0]),
    ("가상 볼트 세트", UNIT_ITEM[1]),
)

# 도면 원본 파일 안의 글자: 파일 이름별로 먼저 쓰는 짝. 부재표와 단품도는 옛 머리글이 같았지만
# 생성기가 지금 넣는 머리글은 서로 다르다(단품도만 여기 적고, 부재표는 위 PHRASES의 짝을 쓴다).
_OLD_TITLE = "가상 현장 도면 (synthetic) - 실제 도면 아님"
DRAWING_PHRASES: dict[str, tuple[tuple[str, str], ...]] = {
    site_cad.PIECE_FILE_NAME: ((_OLD_TITLE, site_cad.PIECE_TITLE),),
}
