"""요청 템플릿(data_requests)의 이 회사 예시값. 모두 가상이다(실제 설비·도면의 값이 아니다).

이름은 템플릿 정의(data_requests/specs.py)의 "{ex:이름}" 자리표와 같다.
설비 코드·이름과 검사 종류는 회사 프로필(profile.py)의 값과 같게 둔다 [가정].
"""

EXAMPLES: dict[str, str] = {
    "equipment_code": "CUTTER-01",
    "equipment_name": "절단기",
    "inspection_types": "입고검사 / 비전 검사 / 중량 검사",
    "work_standard_title": "용접 작업 표준",
    "drawing_items": "재질, 길이, 폭, 높이, 두께, 수량, 홀 수량",
    "drawing_item": "부재 길이",
    "drawing_count_item": "홀 수량",
    "inspection_item": "부재 두께",
}
