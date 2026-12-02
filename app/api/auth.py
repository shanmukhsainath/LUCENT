import logging
import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.security import create_access_token, hash_password, verify_password
from app.database.session import get_db
from app.models import User
from app.schemas.auth import AuthResponse, LoginResponse, RegisterRequest, UserResponse, UserUpdateRequest

router = APIRouter(prefix="/api/auth", tags=["authentication"])
logger = logging.getLogger(__name__)
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]

DATABASE_UNAVAILABLE = (
    "Cannot connect to the database. Check DATABASE_URL in the backend deployment "
    "environment and confirm the Supabase project is reachable. See backend logs "
    "for the connection error."
)


def reachable_database(db: Session) -> None:
    """Turn a connection failure into a readable 503 instead of an opaque 500."""
    try:
        db.execute(select(func.now()))
    except SQLAlchemyError as error:
        logger.exception("Database connectivity check failed")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=DATABASE_UNAVAILABLE,
        ) from error


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: DbSession) -> AuthResponse:
    reachable_database(db)
    normalized_email = payload.email.lower()
    existing_user = db.scalar(select(User).where(func.lower(User.email) == normalized_email))
    if existing_user:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists")

    user = User(
        name=payload.name.strip(),
        display_name=payload.name.strip(),
        username=f"member_{secrets.token_hex(4)}",
        email=normalized_email,
        password_hash=hash_password(payload.password),
        preferred_language=payload.preferred_language,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists") from None
    db.refresh(user)
    return AuthResponse(access_token=create_access_token(user.id), user=UserResponse.model_validate(user))


@router.post("/login", response_model=LoginResponse)
def login(form_data: Annotated[OAuth2PasswordRequestForm, Depends()], db: DbSession) -> LoginResponse:
    reachable_database(db)
    normalized_email = form_data.username.lower()
    user = db.scalar(select(User).where(func.lower(User.email) == normalized_email))
    if user is None or not verify_password(form_data.password, user.password_hash) or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return LoginResponse(access_token=create_access_token(user.id), user=UserResponse.model_validate(user))


@router.get("/me", response_model=UserResponse)
def get_me(current_user: CurrentUser) -> UserResponse:
    return UserResponse.model_validate(current_user)


@router.patch("/me", response_model=UserResponse)
def update_me(payload: UserUpdateRequest, current_user: CurrentUser, db: DbSession) -> UserResponse:
    changes = payload.model_dump(exclude_unset=True)
    if "name" in changes:
        current_user.name = changes["name"].strip()
        current_user.display_name = current_user.name
    if "preferred_language" in changes:
        current_user.preferred_language = changes["preferred_language"].strip().lower()
    if "timezone" in changes:
        current_user.timezone = changes["timezone"].strip()
    if "username" in changes:
        new_username = changes["username"].strip().lower() if changes["username"] else None
        if new_username and db.scalar(select(User.id).where(func.lower(User.username) == new_username, User.id != current_user.id)):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That username is already taken")
        current_user.username = new_username
    if "profile_picture_url" in changes:
        current_user.profile_picture_url = changes["profile_picture_url"].strip() or None
    for field in (
        "professional_title",
        "organization",
        "department",
        "bio",
        "phone",
        "portfolio_url",
        "linkedin_url",
        "github_url",
    ):
        if field in changes:
            value = changes[field]
            setattr(current_user, field, (value.strip() or None) if value is not None else None)
    db.commit()
    db.refresh(current_user)
    return UserResponse.model_validate(current_user)
