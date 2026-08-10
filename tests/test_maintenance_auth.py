from app.maintenance_auth import verify_maintenance_credential
from app.config import settings

def test_maintenance_rejects_missing_and_malformed_credentials():
    assert not verify_maintenance_credential(None,None)
    assert not verify_maintenance_credential("Bearer not-a-jwt",None)

def test_optional_maintenance_token_uses_constant_time_fallback():
    old=settings.maintenance_token
    object.__setattr__(settings,"maintenance_token","fallback-test-token")
    try:
        assert verify_maintenance_credential(None,"fallback-test-token")
        assert not verify_maintenance_credential(None,"wrong")
    finally:object.__setattr__(settings,"maintenance_token",old)
