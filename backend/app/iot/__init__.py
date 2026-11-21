"""설비 데이터 수집(KD-IOT-01): PLC(OPC-UA) → Edge Collector → MQTT → 수집 서비스 → DB.

설계: docs/kyungdong/iot-design.md. 공통 코드이며 회사 이름·회사별 값은 넣지 않는다
(메시지 주제 접두어와 인증 정보는 설정으로 받는다).

- contract.py       메시지 형식·주제 규칙(표준 라이브러리만. 현장 수집기와 서버가 함께 쓴다)
- edge_collector.py 현장 수집기: OPC-UA 읽기 → 로컬 SQLite 보관 → MQTT 순서대로 전송
- ingest.py         수집 서비스: MQTT 구독 → DB 저장(중복 제거, 형식 오류는 따로 기록)
- broker_config.py  브로커(mosquitto) 설정·계정·주제 권한 파일 생성
- monitoring.py     설비 상태·가동률·작업 집계(읽기 전용)
"""
