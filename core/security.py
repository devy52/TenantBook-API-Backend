import bcrypt
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional, Any, Dict, List
import httpx
from jose import jwt, JWTError

from core.config import settings

logger = logging.getLogger(__name__)

# ── JWKS Cache ────────────────────────────────────────────────────────────────
_jwks_cache: Dict[str, Any] = {"keys": [], "fetched_at": 0}
_JWKS_TTL_SECONDS = 600  # 10 minutes


# ── Password Hashing (Direct bcrypt — robust with Python 3.12/3.14) ────────────
def hash_password(password: str) -> str:
    """Hash a plaintext password with bcrypt."""
    pwd_bytes = password.encode("utf-8")[:72]
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(pwd_bytes, salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a bcrypt hash."""
    pwd_bytes = plain_password.encode("utf-8")[:72]
    hash_bytes = hashed_password.encode("utf-8")
    try:
        return bcrypt.checkpw(pwd_bytes, hash_bytes)
    except Exception:
        return False


# ── JWT Tokens ────────────────────────────────────────────────────────────────
def create_access_token(data: dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    """Generate a JWT access token with tenant_id, role, sub, and expiration."""
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode.update({"exp": expire, "iat": datetime.now(timezone.utc)})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    """Decode and validate a locally signed JWT access token."""
    return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])


def _fetch_supabase_jwks() -> List[Dict[str, Any]]:
    """Fetch and cache public JWKS from Supabase Auth endpoint."""
    current_time = time.time()
    if _jwks_cache["keys"] and (current_time - _jwks_cache["fetched_at"] < _JWKS_TTL_SECONDS):
        return _jwks_cache["keys"]

    if not settings.SUPABASE_URL or "your-project" in settings.SUPABASE_URL:
        return []

    jwks_url = f"{settings.SUPABASE_URL.rstrip('/')}/auth/v1/.well-known/jwks.json"
    try:
        with httpx.Client(timeout=5.0) as client:
            response = client.get(jwks_url)
            if response.status_code == 200:
                data = response.json()
                keys = data.get("keys", [])
                _jwks_cache["keys"] = keys
                _jwks_cache["fetched_at"] = current_time
                return keys
            else:
                logger.warning(f"Failed to fetch Supabase JWKS from {jwks_url}: HTTP {response.status_code}")
    except Exception as exc:
        logger.warning(f"Error fetching Supabase JWKS from {jwks_url}: {exc}")

    return _jwks_cache.get("keys", [])


def verify_supabase_jwt(token: str) -> dict[str, Any]:
    """
    Validate a JWT against Supabase JWKS (or fallback to local SECRET_KEY).
    Extracts sub, email, role, tenant_id, and other claims.
    """
    token_clean = token.strip()
    if token_clean.lower().startswith("bearer "):
        token_clean = token_clean[7:].strip()

    # 1. Attempt verification via Supabase JWKS if configured
    jwks = _fetch_supabase_jwks()
    if jwks:
        try:
            unverified_header = jwt.get_unverified_header(token_clean)
            kid = unverified_header.get("kid")
            alg = unverified_header.get("alg", "RS256")

            target_key = None
            for key in jwks:
                if key.get("kid") == kid:
                    target_key = key
                    break

            if target_key:
                payload = jwt.decode(
                    token_clean,
                    target_key,
                    algorithms=[alg, "RS256", "ES256", "HS256"],
                    options={"verify_aud": False},
                )
                return payload
        except JWTError as exc:
            logger.debug(f"JWKS verification failed: {exc}")
        except Exception as exc:
            logger.debug(f"Unexpected error during JWKS decode: {exc}")

    # 2. Fallback: Verify against local SECRET_KEY (used for local tokens / tests / local auth)
    try:
        payload = jwt.decode(
            token_clean,
            settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM, "HS256"],
            options={"verify_aud": False},
        )
        return payload
    except JWTError as exc:
        raise ValueError(f"Invalid JWT token: {exc}") from exc
