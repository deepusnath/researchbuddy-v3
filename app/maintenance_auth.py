from __future__ import annotations
import hmac
import jwt
from jwt import PyJWKClient
from .config import settings

ISSUER="https://token.actions.githubusercontent.com"
AUDIENCE="researchbuddy-maintenance"
JWKS_URL=f"{ISSUER}/.well-known/jwks"
_jwks_client=PyJWKClient(JWKS_URL,cache_keys=True,lifespan=3600)

def verify_maintenance_credential(authorization:str|None,x_maintenance_token:str|None)->bool:
    if settings.maintenance_token and x_maintenance_token and hmac.compare_digest(x_maintenance_token,settings.maintenance_token):
        return True
    if not authorization or not authorization.startswith("Bearer "):return False
    token=authorization[7:].strip()
    try:
        signing_key=_jwks_client.get_signing_key_from_jwt(token)
        claims=jwt.decode(token,signing_key.key,algorithms=["RS256"],audience=AUDIENCE,issuer=ISSUER,options={"require":["exp","iat","repository","ref","event_name"]})
    except Exception:return False
    return (
        claims.get("repository")=="deepusnath/researchbuddy-v3"
        and claims.get("ref")=="refs/heads/main"
        and claims.get("event_name") in {"schedule","workflow_dispatch"}
        and str(claims.get("job_workflow_ref","")).startswith("deepusnath/researchbuddy-v3/.github/workflows/maintenance.yml@")
    )
