import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import HTTPException, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database import AsyncSessionLocal
from app.models import User

ALGORITHM = "HS256"

# Older versions stored this literal (hashed) as the password of Google-only
# accounts, which let anyone sign in to them with it.
LEGACY_GOOGLE_PASSWORD = "google-oauth"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(plain: str, hashed: str | None) -> bool:
    if not hashed:
        return False
    try:
        return bcrypt.checkpw(plain.encode()[:72], hashed.encode())
    except ValueError:
        return False


def create_token(user_id: str, email: str, purpose: str = "session", expires: timedelta | None = None) -> str:
    expire = datetime.now(timezone.utc) + (expires or timedelta(days=settings.TOKEN_EXPIRE_DAYS))
    return jwt.encode(
        {"sub": user_id, "email": email, "purpose": purpose, "exp": expire},
        settings.jwt_secret,
        algorithm=ALGORITHM,
    )


def decode_token(token: str, purpose: str = "session") -> dict:
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return {}
    # Tokens issued before `purpose` existed are session tokens.
    if claims.get("purpose", "session") != purpose:
        return {}
    return claims


def _bearer_token(request: Request) -> str:
    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


async def get_current_user(request: Request) -> dict:
    """FastAPI dependency: returns the JWT claims or raises 401."""
    token = _bearer_token(request)
    if not token:
        raise HTTPException(status_code=401, detail="Missing bearer token")
    claims = decode_token(token)
    if not claims.get("sub"):
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    # Tokens outlive deleted accounts, so check the account is still there.
    try:
        user_id = uuid.UUID(claims["sub"])
    except ValueError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    async with AsyncSessionLocal() as db:
        if await db.scalar(select(User.id).where(User.id == user_id)) is None:
            raise HTTPException(status_code=401, detail="Account no longer exists")
    return claims


async def get_user_by_email(email: str, db: AsyncSession) -> User | None:
    # lower() on both sides: rows from older versions kept the original casing.
    result = await db.execute(select(User).where(func.lower(User.email) == email.strip().lower()))
    return result.scalar_one_or_none()


async def create_user(name: str, email: str, password: str | None, db: AsyncSession) -> User:
    user = User(
        name=name.strip(),
        email=email.strip().lower(),
        password=hash_password(password) if password else None,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user
