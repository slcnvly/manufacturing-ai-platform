"""견적 ML분석용 가상 학습: 지금 회사의 생성기(simulator/<회사>/qte_ml.py)로 넘긴다.

실행: python -m simulator.qte_ml train [--rows 600]
"""

import sys

from simulator.company_modules import run

if __name__ == "__main__":
    sys.exit(run("qte_ml"))
