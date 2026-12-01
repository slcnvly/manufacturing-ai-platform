"""가상 기초데이터 양식 파일: 지금 회사의 생성기(simulator/<회사>/baseline.py)로 넘긴다.

실행: python -m simulator.baseline write --out <파일.xlsx>
"""

import sys

from simulator.company_modules import run

if __name__ == "__main__":
    sys.exit(run("baseline"))
