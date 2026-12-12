from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from app.core.database import get_db
from app.core.security import decode_access_token
from app.models.user import User, UserRole

bearer_scheme = HTTPBearer()


# A DATA_ANALYST account is read-only everywhere: it may call GET / HEAD / OPTIONS, and only these two
# POSTs (change own password, ask the AI assistant a question). Every other write is refused here, so a new
# endpoint that forgets a role list is still safe for this account.
READ_ONLY_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
READ_ONLY_CLOSED_PREFIXES = ("/api/v1/users", "/api/v1/roles", "/api/v1/superadmin", "/api/v1/superadmin-wo")
READ_ONLY_ALLOWED_WRITES = {("POST", "/api/v1/auth/change-password"), ("POST", "/api/v1/ai/query")}


def is_read_only_account(user: User) -> bool:
    """Data analyst with no other role: view everything, change nothing."""
    primary = getattr(user.role, "value", user.role)
    secondary = getattr(user, "secondary_role", None)
    secondary = getattr(secondary, "value", secondary)
    return str(primary).lower() == "data_analyst" and (not secondary or str(secondary).lower() == "data_analyst")


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    token = credentials.credentials
    payload = decode_access_token(token)
    if payload is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    user = db.query(User).filter(User.email == payload.get("sub")).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found or inactive")
    if (request.method.upper() not in READ_ONLY_SAFE_METHODS and is_read_only_account(user)
            and (request.method.upper(), request.url.path.rstrip("/")) not in READ_ONLY_ALLOWED_WRITES):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="This is a view-only (Data Analyst) account: it can look at every module but cannot create, change or move anything.")
    return user


def require_roles(*roles: UserRole):
    allowed_values = {r.value if hasattr(r, "value") else str(r).lower() for r in roles}
    def wrapper(request: Request, user: User = Depends(get_current_user)) -> User:
        # A view-only Data Analyst may READ endpoints that are limited to other roles (writes were already refused
        # in get_current_user). User management and the super-admin tools stay closed to this account.
        if (is_read_only_account(user) and request.method.upper() in READ_ONLY_SAFE_METHODS
                and not request.url.path.startswith(READ_ONLY_CLOSED_PREFIXES)):
            return user
        if hasattr(user, "has_any_role"):
            if not user.has_any_role(*roles):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
            return user
        user_val = (user.role.value if hasattr(user.role, "value") else str(user.role)).lower()
        if user.role not in roles and user_val not in allowed_values:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
        return user
    return wrapper


def require_super_admin(user: User = Depends(get_current_user)) -> User:
    """Super admin only: an ADMIN account that an operator flagged is_super_admin in the database.
    CEO and plain admins do NOT pass: this is deliberately narrower than require_roles(ADMIN)."""
    admin_role = UserRole.ADMIN in (user.role, getattr(user, "secondary_role", None))   # exact: CEO inheritance does not count
    if not getattr(user, "is_super_admin", False) or not admin_role:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Super admin access required")
    return user
