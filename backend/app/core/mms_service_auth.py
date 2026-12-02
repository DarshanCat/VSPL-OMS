"""Service-to-service sign-in for MMS calling OMS (rejection GRN status).

MMS is a Google service account. It sends a Google-signed ID token (`Authorization: Bearer <token>`) whose audience is OMS.
Accepted only when the signature verifies, the audience matches MMS_INBOUND_AUDIENCE, it is not expired, the issuer is
Google, and the verified e-mail equals MMS_CALLER_EMAIL. No passwords or shared secrets. Not configured -> 503; a bad or
missing token -> 401.
"""
import logging
from typing import Any, Callable, Mapping, Optional

from fastapi import HTTPException, Request, status

from app.core.config import settings

logger = logging.getLogger("vspl.mms_link.auth")
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")

Verifier = Callable[[str, str], Mapping[str, Any]]   # (token, audience) -> claims; raises on any failure


def _google_verifier(token: str, audience: str) -> Mapping[str, Any]:
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token
    return id_token.verify_oauth2_token(token, google_requests.Request(), audience=audience)


_verifier: Verifier = _google_verifier


def set_verifier(fn: Optional[Verifier]) -> None:
    """Test / local-demo hook."""
    global _verifier
    _verifier = fn or _google_verifier


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def require_mms_service(request: Request) -> str:
    caller = (settings.MMS_CALLER_EMAIL or "").strip().lower()
    audience = (settings.MMS_INBOUND_AUDIENCE or "").strip()
    if not settings.MMS_INTEGRATION_ENABLED or not caller or not audience:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The MMS link is not configured.")
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer ") or not header[7:].strip():
        raise _unauthorized("Service token required.")
    try:
        claims = _verifier(header[7:].strip(), audience)
    except Exception:
        logger.warning("MMS service token rejected (signature, audience or expiry)")
        raise _unauthorized("Invalid service token.")
    if claims.get("iss") not in GOOGLE_ISSUERS or not claims.get("email_verified") \
            or str(claims.get("email", "")).strip().lower() != caller:
        logger.warning("MMS service token rejected (caller not allowed)")
        raise _unauthorized("Invalid service token.")
    return caller
