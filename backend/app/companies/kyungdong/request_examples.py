"""요청 템플릿(data_requests)의 이 회사 예시값. 모두 가상이다(실제 설비·도면의 값이 아니다).

이름은 템플릿 정의(data_requests/specs.py)의 "{ex:이름}" 자리표와 같다.
"""

EXAMPLES: dict[str, str] = {
    "equipment_code": "LASER-01",
    "equipment_name": "레이저 커팅기 1호",
    "inspection_types": "입고검사 / 수압 시험 / 출하검사",
    "work_standard_title": "동체 용접 작업 표준",
    "drawing_items": "재질, 내경, 높이, 두께, 용량, 설계 압력, 노즐 수, 홀 수량",
    "drawing_item": "동체 내경",
    "drawing_count_item": "노즐 수",
    "inspection_item": "동체 두께",
}
