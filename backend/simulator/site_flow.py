"""가상 현장 → 현장 도면 → 부재 목록 초안 흐름.

지금 회사의 생성기(simulator/<회사>/site_flow.py)로 넘긴다.

실행: python -m simulator.site_flow
현장 단위 견적 구조를 쓰지 않는 회사에는 이 생성기가 없다(종료 코드 3, 아무것도 만들지 않는다).
"""

import sys

from simulator.company_modules import run

if __name__ == "__main__":
    sys.exit(run("site_flow"))
