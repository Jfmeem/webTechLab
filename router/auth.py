import logging
import os
from datetime import datetime, timedelta, timezone
from secrets import randbelow, token_urlsafe
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from passlib.context import CryptContext
from passlib.exc import PasswordSizeError, PasswordValueError
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from auth_codes import consume_challenge, issue_challenge, lock_user
from database import get_db
from mailer import send_email
from models import AuthChallenge, User


router = APIRouter()
logger = logging.getLogger(__name__)
bcrypt_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__truncate_error=True)
bearer = HTTPBearer(bearerFormat="JWT")
db_dependency = Annotated[Session, Depends(get_db)]
ALGORITHM = "HS256"
EmailAddress = Annotated[str, Field(max_length=254, pattern=r"^[A-Za-z0-9._%+!'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")]

secret_key = os.environ["JWT_SECRET_KEY"]
RESET_REQUEST_MESSAGE = "If this email is verified, a password reset token will be sent."


class CreateUser(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)
    email: EmailAddress
    role: str = "customer"


class EnrollEmail(BaseModel):
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)
    email: EmailAddress


class VerifyEmail(BaseModel):
    token: str = Field(min_length=1, max_length=128)


class VerifyLogin(BaseModel):
    challenge_id: str = Field(min_length=1, max_length=64)
    otp: str = Field(pattern=r"^[0-9]{6}$")


class ForgotPassword(BaseModel):
    email: EmailAddress


class ResetPassword(BaseModel):
    token: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=72)


def authenticate_user(username, password, db):
    if len(password.encode("utf-8")) > 72 or "\x00" in password:
        return None

    user = db.query(User).filter(User.email == username.lower()).first() if "@" in username else None
    if user is None:
        user = db.query(User).filter(User.username == username).first()
    if user is not None:
        user = lock_user(db, user.id)
    if user is not None and bcrypt_context.verify(password, user.hash_password):
        return user
    return None


def create_access_token(username, user_id, role, expires_in, session_version=0):
    payload = {
        "sub": username,
        "id": user_id,
        "role": role,
        "otp_verified": True,
        "session_version": session_version,
        "exp": datetime.now(timezone.utc) + expires_in,
    }
    return jwt.encode(payload, secret_key, algorithm=ALGORITHM)


def get_current_user(credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer)], db: db_dependency):
    try:
        payload = jwt.decode(credentials.credentials, secret_key, algorithms=[ALGORITHM], options={"require_exp": True})
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid token")

    username = payload.get("sub")
    user_id = payload.get("id")
    if username is None or type(user_id) is not int or payload.get("otp_verified") is not True:
        raise HTTPException(status_code=401, detail="Invalid token")

    user = db.query(User).filter(User.id == user_id, User.username == username).first()
    if user is None or not user.email_verified:
        raise HTTPException(status_code=401, detail="Account unavailable or email unverified")
    if payload.get("session_version", 0) != user.session_version:
        raise HTTPException(status_code=401, detail="Session expired. Sign in again.")

    return {"username": user.username, "user_id": user.id, "role": user.role}


def register_account(db, username, password, role, email=None):
    try:
        model_user = User(
            username=username,
            hash_password=bcrypt_context.hash(password),
            role=role,
            email=email.lower() if email else None,
        )
        db.add(model_user)
        db.commit()
    except (PasswordSizeError, PasswordValueError):
        raise HTTPException(status_code=422, detail="Password is too long or contains an unsupported character")
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Username or email already exists")

    return model_user


def send_verification(db, user):
    token = token_urlsafe(32)
    identifier = issue_challenge(db, user.id, "email", token, secret_key, lifetime=1800)
    recipient = user.email
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already exists")
    send_email(recipient, "Verify your SkillSwap email", f"Use this token in POST /verify-email:\n\n{identifier}.{token}\n\nIt expires in 30 minutes.")


@router.post("/users", status_code=201)
def create_user(db: db_dependency, new_user: CreateUser):
    if new_user.role not in ("customer", "provider"):
        raise HTTPException(status_code=422, detail="Role must be customer or provider")

    user = register_account(db, new_user.username, new_user.password, new_user.role, new_user.email)
    send_verification(db, lock_user(db, user.id))
    return {"id": user.id, "username": user.username, "role": user.role}


@router.post("/email/enroll", status_code=202)
def enroll_email(db: db_dependency, details: EnrollEmail):
    user = authenticate_user(details.username, details.password, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    if user.email_verified:
        raise HTTPException(status_code=409, detail="This account cannot enroll another email")
    user.email = details.email.lower()
    send_verification(db, user)
    return {"message": "Email verification token sent"}


@router.post("/verify-email")
def verify_email(db: db_dependency, details: VerifyEmail):
    identifier, separator, token = details.token.partition(".")
    if not separator or not identifier or not token:
        raise HTTPException(status_code=401, detail="Invalid or expired verification token")
    user = consume_challenge(db, identifier, "email", token, secret_key)
    user.email_verified = True
    db.commit()
    return {"message": "Email verified"}


@router.post("/login", status_code=202)
def login_user(db: db_dependency, form_data: Annotated[OAuth2PasswordRequestForm, Depends()]):
    user = authenticate_user(form_data.username, form_data.password, db)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid username or password")

    if not user.email_verified:
        raise HTTPException(status_code=403, detail="Verify your email before signing in")

    otp = f"{randbelow(1_000_000):06d}"
    identifier = issue_challenge(db, user.id, "login", otp, secret_key, lifetime=300)
    recipient = user.email
    db.commit()
    send_email(recipient, "Your SkillSwap login code", f"Your one-time code is {otp}. It expires in 5 minutes.")
    return {"challenge_id": identifier, "message": "One-time code sent"}


@router.post("/login/verify")
def verify_login(db: db_dependency, details: VerifyLogin):
    user = consume_challenge(db, details.challenge_id, "login", details.otp, secret_key)
    if not user.email_verified:
        raise HTTPException(status_code=401, detail="Email verification required")
    token = create_access_token(user.username, user.id, user.role, timedelta(minutes=30), user.session_version)
    db.commit()
    return {"access_token": token, "token_type": "bearer"}


def send_recovery_email(recipient, subject, body):
    try:
        send_email(recipient, subject, body)
    except HTTPException:
        logger.warning("SkillSwap password recovery email could not be delivered.")


@router.post("/forgot-password", status_code=202)
def forgot_password(db: db_dependency, details: ForgotPassword, background_tasks: BackgroundTasks):
    email = details.email.lower()
    user_id = db.query(User.id).filter(User.email == email, User.email_verified.is_(True)).scalar()
    if user_id is None:
        return {"message": RESET_REQUEST_MESSAGE}

    user = lock_user(db, user_id)
    if user is None or not user.email_verified or user.email != email:
        return {"message": RESET_REQUEST_MESSAGE}

    token = token_urlsafe(32)
    try:
        identifier = issue_challenge(db, user.id, "password_reset", token, secret_key, lifetime=900)
    except HTTPException as error:
        if error.status_code != 429:
            raise
        return {"message": RESET_REQUEST_MESSAGE}

    db.commit()
    background_tasks.add_task(
        send_recovery_email, email, "Reset your SkillSwap password",
        f"Use this token in POST /reset-password:\n\n{identifier}.{token}\n\nIt expires in 15 minutes.",
    )
    return {"message": RESET_REQUEST_MESSAGE}


@router.post("/reset-password")
def reset_password(db: db_dependency, details: ResetPassword, background_tasks: BackgroundTasks):
    identifier, separator, token = details.token.partition(".")
    if not separator or not identifier or not token:
        raise HTTPException(status_code=401, detail="Invalid or expired reset token")

    user = consume_challenge(db, identifier, "password_reset", token, secret_key)
    if not user.email_verified:
        raise HTTPException(status_code=401, detail="Invalid or expired reset token")

    try:
        user.hash_password = bcrypt_context.hash(details.new_password)
    except (PasswordSizeError, PasswordValueError):
        raise HTTPException(status_code=422, detail="Password is too long or contains an unsupported character")

    user.session_version += 1
    pending_login = db.get(AuthChallenge, (user.id, "login"))
    if pending_login is not None:
        db.delete(pending_login)
    email = user.email
    db.commit()
    background_tasks.add_task(
        send_recovery_email, email, "Your SkillSwap password changed",
        "Your SkillSwap password was reset. Sign in again with your new password.",
    )
    return {"message": "Password reset. Sign in with your new password."}
