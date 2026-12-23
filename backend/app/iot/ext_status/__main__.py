"""실행: python -m app.iot.ext_status (바깥 상태 서버 수집기, REQ-IOT)."""

from app.iot.ext_status.collector import main

if __name__ == "__main__":
    raise SystemExit(main())
