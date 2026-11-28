"""가상 도면 생성기: 지금 회사의 생성기(simulator/<회사>/cad.py)로 넘긴다.

실행: python -m simulator.cad write --out <폴더>
"""

import sys

from simulator.company_modules import run

if __name__ == "__main__":
    sys.exit(run("cad"))
