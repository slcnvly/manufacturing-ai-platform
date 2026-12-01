"""가상 자료 요청 표 파일: 지금 회사의 생성기(simulator/<회사>/request_table.py)로 넘긴다.

실행: python -m simulator.request_table --out <폴더>
"""

import sys

from simulator.company_modules import run

if __name__ == "__main__":
    sys.exit(run("request_table"))
