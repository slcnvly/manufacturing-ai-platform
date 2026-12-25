"""바깥 상태 서버에서 설비 상태를 당겨 읽는 수집 틀(REQ-IOT, DSH-03, PRC-02).

지금 있는 수집 길(PLC → MQTT → app/iot/ingest.py)은 그대로 두고 길을 하나 더 둔다.
공통 코드에는 틀만 있다. 바깥 서버의 주소·응답 모양·필드 이름은 회사 폴더의 상태 원본 모듈이
맡는다(회사 프로필의 ext_status_module). 그 모듈이 없는 회사에는 이 기능이 없다.

- source.py     회사 모듈이 따를 약속(정규화된 스냅샷, 오류 네 가지)과 모듈 로더
- collector.py  수집기: 한 바퀴(run_once), 기동 조건 검사
- retention.py  보관 기간 정리: 분 단위로 요약한 뒤 원본을 지운다(주기 실행이 하루에 한 번)
- __main__.py   실행: python -m app.iot.ext_status
"""
