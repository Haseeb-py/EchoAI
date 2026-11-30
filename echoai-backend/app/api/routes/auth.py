from datetime import timedelta
from hashlib import sha256
import os
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials
from jose import JWTError, jwt
from sqlalchemy import case, update
from sqlalchemy.orm import Session

from app.api.deps import BROWSER_HEADER, BROWSER_SESSION_COOKIE, get_current_user, get_db, request_token, security
from app.core.config import production_mode, settings
from app.core.security import ALGORITHM, create_access_token, hash_password, verify_password
from app.core.time import utcnow
from app.models.user import AuthSession, PasswordRecovery, User
from app.services.security_audit import record_security_event
from app.schemas.auth import LoginPayload, RecoveryPayload, SignupPayload, TokenResponse
from app.schemas.user import UserOut

router = APIRouter(prefix="/auth")


@router.post("/signup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupPayload, db: Session = Depends(get_db)):
    # Production setup uses the local provisioning command.
    if production_mode() or os.getenv("ECHOAI_ALLOW_DEV_SIGNUP") != "1" or db.query(User).filter(User.role == "admin").first():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Self-signup is unavailable. Ask an administrator to create your account.")
    existing = db.query(User).filter(User.email == payload.email).first()
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    user = User(
        id=str(uuid4()),
        name=payload.name,
        email=payload.email,
        hashed_password=hash_password(payload.password),
        role="admin",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/login", response_model=TokenResponse, response_model_exclude_none=True)
def login(payload: LoginPayload, request: Request, response: Response, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email).first()
    if user and user.status != "active":
        raise HTTPException(status_code=403, detail="Account is not active")
    if not user or not verify_password(payload.password, user.hashed_password):
        if user:
            db.execute(update(User).where(User.id == user.id, User.status == "active").values(
                failed_logins=User.failed_logins + 1,
                status=case((User.failed_logins >= 4, "locked"), else_=User.status),
            ))
            db.refresh(user)
            record_security_event(db, actor_id=user.id, user_email=user.email, event="Login failed",
                                  severity="warning", context=f"Invalid password. Account state: {user.status}.")
            db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    values = {"failed_logins": 0}
    if user.hashed_password.startswith("$pbkdf2-sha256$"):
        values["hashed_password"] = hash_password(payload.password)
    updated = db.execute(update(User).where(
        User.id == user.id, User.status == "active", User.hashed_password == user.hashed_password,
    ).values(**values))
    if not updated.rowcount:
        db.rollback()
        raise HTTPException(401, "Account changed during sign-in. Try again.")
    session = AuthSession(id=str(uuid4()), user_id=user.id)
    db.add(session)
    record_security_event(
        db, actor_id=user.id, user_email=user.email, event="Login successful",
        context="Account access approved with an active account state.",
    )
    db.commit()
    token = create_access_token(subject=user.id, role=user.role, session_id=session.id)
    response.headers["Cache-Control"] = "no-store"
    if request.headers.get(BROWSER_HEADER) == "1":
        response.set_cookie(BROWSER_SESSION_COOKIE, token, httponly=True,
                            secure=production_mode() or request.url.scheme == "https", samesite="strict",
                            max_age=settings.access_token_expire_minutes * 60)
        return TokenResponse(user=user)
    return TokenResponse(access_token=token, user=user)


@router.post("/activity", status_code=204)
def touch_session(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(security), user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    payload = jwt.decode(request_token(creds, request), settings.secret_key, algorithms=[ALGORITHM])
    db.query(AuthSession).filter_by(id=payload["sid"], user_id=user.id).update({"last_activity_at": utcnow()})
    db.commit()
    return Response(status_code=204)


@router.get("/session", status_code=204)
def session_status(_user: User = Depends(get_current_user)):
    return Response(status_code=204)


@router.post("/logout", status_code=204)
def logout(request: Request, creds: HTTPAuthorizationCredentials | None = Depends(security), db: Session = Depends(get_db)):
    token = request_token(creds, request)
    if token:
        try:
            payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
            db.query(AuthSession).filter_by(id=payload.get("sid"), user_id=payload.get("sub")).delete()
            db.commit()
        except JWTError:
            pass
    response = Response(status_code=204)
    if request.headers.get(BROWSER_HEADER) == "1":
        response.delete_cookie(BROWSER_SESSION_COOKIE, httponly=True, secure=production_mode(), samesite="strict")
    return response


@router.post("/recover", status_code=204)
def recover_password(payload: RecoveryPayload, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=payload.email).first()
    if not user or user.status != "active":
        raise HTTPException(400, "Invalid or expired recovery code")
    consumed = db.query(PasswordRecovery).filter(
        PasswordRecovery.user_id == user.id, PasswordRecovery.expires_at > utcnow(),
        PasswordRecovery.digest == sha256(payload.code.encode()).hexdigest(),
    ).delete()
    if not consumed:
        raise HTTPException(400, "Invalid or expired recovery code")
    user.hashed_password = hash_password(payload.password)
    user.failed_logins = 0
    db.query(AuthSession).filter_by(user_id=user.id).delete()
    record_security_event(db, actor_id=user.id, user_email=user.email, event="Password recovered",
                          context="Single-use recovery code redeemed.")
    db.commit()
    return Response(status_code=204)
