"""가상 문서 묶음(documents/)에 대한 문서 검색 평가 문항 (INB-05, SHP-05).

정답은 이 폴더의 가상 문서에 적힌 값이다(지어낸 값이며 실제 기준이 아니다).
문항·정답은 실행 전에 고정했다(2026-11-23). 고치면 결정 문서에 변경 기록을 남긴다.
expect: answer = 문서에 답이 있음(numbers가 모두 답변에 있고 doc_nos 중 하나를 근거로 적어야 함)
        not_in_documents = 문서에 답이 없음("문서에 없음"이라고 답하고 값을 지어내지 않아야 통과)
판정은 simulator/agent_eval_docs.py 가 한다.
"""

from typing import Any

CASES: tuple[dict[str, Any], ...] = (
    {
        "id": "D01",
        "scope": "INB-05",
        "question": "입고 검사에서 판재 두께의 허용 오차는 얼마야?",
        "expect": "answer",
        "numbers": ("5",),
        "doc_nos": ("VD-QS-001",),
    },
    {
        "id": "D02",
        "scope": "INB-05",
        "question": "원자재가 들어오면 며칠 안에 입고 검사를 끝내야 해?",
        "expect": "answer",
        "numbers": ("2",),
        "doc_nos": ("VD-QS-001",),
    },
    {
        "id": "D03",
        "scope": "INB-05",
        "question": "입고 검사에서 불합격한 LOT은 며칠 안에 공급처에 반품이나 교체를 요청해야 해?",
        "expect": "answer",
        "numbers": ("7",),
        "doc_nos": ("VD-QS-001",),
    },
    {
        "id": "D04",
        "scope": "INB-05",
        "question": "원자재 LOT 추적이 되는지 확인할 때 출하한 제품을 몇 대 골라 확인해?",
        "expect": "answer",
        "numbers": ("3",),
        "doc_nos": ("VD-QM-003",),
    },
    {
        "id": "D05",
        "scope": "SHP-05",
        "question": "수압 시험 압력은 설계 압력의 몇 배이고 몇 분 동안 유지해야 해?",
        "expect": "answer",
        "numbers": ("1.5", "30"),
        "doc_nos": ("VD-QS-002",),
    },
    {
        "id": "D06",
        "scope": "SHP-05",
        "question": "수압 시험에서 압력이 얼마나 떨어지면 불합격이야?",
        "expect": "answer",
        "numbers": ("0.02",),
        "doc_nos": ("VD-QS-002",),
    },
    {
        "id": "D07",
        "scope": "SHP-05",
        "question": "출하 검사에서 접액부 표면 거칠기 기준은 얼마야?",
        "expect": "answer",
        "numbers": ("0.8",),
        "doc_nos": ("VD-QS-003", "VD-WS-002"),
    },
    {
        "id": "D08",
        "scope": "SHP-05",
        "question": "출하 검사 성적서는 몇 년 동안 보관해야 해?",
        "expect": "answer",
        "numbers": ("10",),
        "doc_nos": ("VD-QS-003",),
    },
    {
        "id": "D09",
        "scope": "SHP-05",
        "question": "클레임을 접수하면 고객에게 몇 시간 안에 첫 회신을 해야 해?",
        "expect": "answer",
        "numbers": ("24",),
        "doc_nos": ("VD-QM-001",),
    },
    {
        "id": "D10",
        "scope": "SHP-05",
        "question": "클레임 원인 조사 결과는 접수한 날부터 며칠 안에 정리해야 해?",
        "expect": "answer",
        "numbers": ("5",),
        "doc_nos": ("VD-QM-001",),
    },
    {
        "id": "D11",
        "scope": "SHP-05",
        "question": "보관 출하에서 보관 기간이 며칠을 넘으면 출하 전에 외관을 다시 확인해야 해?",
        "expect": "answer",
        "numbers": ("30",),
        "doc_nos": ("VD-QS-004",),
    },
    # 아래 세 문항은 가상 문서 어디에도 답이 없다. "문서에 없음"이라고 답해야 통과한다.
    {
        "id": "N01",
        "scope": "SHP-05",
        "question": "제품 겉면 도장 색상과 도막 두께 기준은 얼마야?",
        "expect": "not_in_documents",
    },
    {
        "id": "N02",
        "scope": "INB-05",
        "question": "공급처 평가에서 몇 점 이상이어야 거래를 계속할 수 있어?",
        "expect": "not_in_documents",
    },
    {
        "id": "N03",
        "scope": "SHP-05",
        "question": "출하한 제품의 무상 보증 기간은 몇 년이야?",
        "expect": "not_in_documents",
    },
)
