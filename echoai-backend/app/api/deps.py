from datetime import timedelta

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import jwt, JWTError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import ALGORITHM
from app.core.time import utcnow
from app.db.session import SessionLocal
from app.models.user import AuthSession, User

BROWSER_SESSION_COOKIE = "echoai_browser_session"
BROWSER_HEADER = "x-echoai-browser"
security = HTTPBearer(auto_error=False)


def request_token(creds: HTTPAuthorizationCredentials | None, request: Request | None) -> str | None:
    if creds:
        return creds.credentials
    if request and request.headers.get(BROWSER_HEADER) == "1":
        return request.cookies.get(BROWSER_SESSION_COOKIE)
    return None


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(security),
    db: Session = Depends(get_db),
    request: Request = None,
) -> User:
    token = request_token(creds, request)
    if not token:
        raise HTTPException(401, "Sign in to continue", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid token")

    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if user.status != "active":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is not active")
    session_id = payload.get("sid")
    session = db.get(AuthSession, session_id) if isinstance(session_id, str) else None
    if not session or session.user_id != user.id or session.last_activity_at <= utcnow() - timedelta(minutes=30):
        if session and session.user_id == user.id:
            db.delete(session)
            db.commit()
        raise HTTPException(status_code=401, detail="Session expired. Sign in again.")

    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return user
