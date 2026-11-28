"""가상 표준 BOM 산식 채우기: 지금 회사의 생성기(simulator/<회사>/qte.py)로 넘긴다.

실행: python -m simulator.qte seed-formulas
"""

import sys

from simulator.company_modules import run

if __name__ == "__main__":
    sys.exit(run("qte"))
