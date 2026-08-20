from typing import Optional, Union
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from core.security import verify_supabase_jwt
from models.user import User, UserRole

# Security scheme for Swagger UI & Authorization header parsing
security = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    FastAPI dependency: extracts Bearer JWT token from Authorization header,
    validates the token via Supabase JWKS (or local fallback),
    and resolves the active User and tenant_id from the database.
    """
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated: missing Bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    try:
        payload = verify_supabase_jwt(token)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired credentials: {exc}",
            headers={"WWW-Authenticate": "Bearer"},
        )

    email = payload.get("email")
    sub = payload.get("sub")

    if not email and not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials: token missing sub/email claim",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user: Optional[User] = None

    # 1. Lookup by email
    if email:
        stmt = select(User).where(User.email == email)
        result = await db.execute(stmt)
        user = result.scalar_one_or_none()

    # 2. Fallback: Lookup by ID if sub is numeric
    if not user and sub:
        try:
            user_id = int(sub)
            stmt = select(User).where(User.id == user_id)
            result = await db.execute(stmt)
            user = result.scalar_one_or_none()
        except (ValueError, TypeError):
            pass

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


def require_role(*allowed_roles: Union[str, UserRole]):
    """
    Dependency factory to enforce Role-Based Access Control (RBAC).
    
    Example:
        @router.delete("/services/{id}", dependencies=[Depends(require_role("owner"))])
        # or
        current_user: User = Depends(require_role("owner", "admin"))
    """
    role_strings = {
        r.value.lower() if isinstance(r, UserRole) else r.lower()
        for r in allowed_roles
    }

    async def role_checker(current_user: User = Depends(get_current_user)) -> User:
        user_role_str = (
            current_user.role.value.lower()
            if isinstance(current_user.role, UserRole)
            else current_user.role.lower()
        )
        if user_role_str not in role_strings:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Operation not permitted: insufficient privileges. Required roles: {list(role_strings)}",
            )
        return current_user

    return role_checker
