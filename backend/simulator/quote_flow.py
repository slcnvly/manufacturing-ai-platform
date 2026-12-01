"""가상 도면 → 견적 → 수주 흐름: 지금 회사의 생성기(simulator/<회사>/quote_flow.py)로 넘긴다.

실행: python -m simulator.quote_flow [--count N]
"""

import sys

from simulator.company_modules import run

if __name__ == "__main__":
    sys.exit(run("quote_flow"))
