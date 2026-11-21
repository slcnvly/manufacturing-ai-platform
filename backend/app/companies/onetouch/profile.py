"""원터치 프로필.

표준 공정 목록은 실제 공정이 확인되기 전이라 비워 둔다(docs/onetouch/decisions-for-pm.md).
비어 있으면 공정 대응을 하지 않고 업로드한 공정코드를 그대로 쓴다.
"""

from app.company import CompanyProfile

PROFILE = CompanyProfile(code="onetouch", display_name="원터치", legacy_real_environment="onetouch")
