from fastapi import Depends, Header, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User

DEFAULT_DEV_EMAIL = "student@notra.local"
DEFAULT_DEV_NAME = "Local Student"
DEFAULT_DEV_TOKEN = "notra-local-student-token"


def ensure_default_user(db: Session) -> User:
    user = db.scalar(select(User).where(User.api_token == DEFAULT_DEV_TOKEN))
    if user is None:
        user = User(
            email=DEFAULT_DEV_EMAIL,
            display_name=DEFAULT_DEV_NAME,
            api_token=DEFAULT_DEV_TOKEN,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def get_current_user(
    db: Session = Depends(get_db),
    x_api_token: str | None = Header(default=None, alias="X-API-Token"),
    authorization: str | None = Header(default=None),
    token: str | None = Query(default=None),
) -> User:
    """
    Resolve the authenticated user.
    - Supports `X-API-Token`, `Authorization: Bearer <token>`, or `?token=` (for PDF.js streaming).
    - If no token is supplied in local dev mode, falls back to the seeded local student account.
    - If a token IS supplied and does not match any user, raises 401 Unauthorized.
    """
    provided = x_api_token
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not provided and token:
        provided = token.strip()

    if not provided:
        return ensure_default_user(db)

    user = db.scalar(select(User).where(User.api_token == provided))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        )
    return user
