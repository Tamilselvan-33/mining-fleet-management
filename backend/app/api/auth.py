from datetime import datetime, timezone
from typing import List
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import (
    ROLE_ADMINISTRATOR,
    create_access_token,
    get_current_user,
    hash_password,
    record_audit_log,
    require_roles,
    verify_password,
)
from app.models.user import Role, User
from app.schemas.schemas import LoginRequest, TokenResponse, UserCreate, UserOut, UserUpdate

router = APIRouter(tags=["Authentication & Users"])


@router.post("/api/auth/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == payload.username).first()
    if not user or not verify_password(payload.password, user.hashed_password):
        record_audit_log(
            db=db,
            action="login_failed",
            resource_type="auth",
            resource_id=payload.username,
            details={"reason": "Invalid username or password"},
            request=request,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )

    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is disabled.")

    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(user)

    token = create_access_token(subject=user.username, role=user.role.name)
    record_audit_log(
        db=db,
        action="login_success",
        resource_type="auth",
        resource_id=str(user.id),
        user=user,
        request=request,
    )
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.post("/api/auth/logout")
def logout(request: Request, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    record_audit_log(
        db=db,
        action="logout",
        resource_type="auth",
        resource_id=str(current_user.id),
        user=current_user,
        request=request,
    )
    return {"message": "Logged out successfully."}


@router.get("/api/auth/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user


@router.get("/api/users", response_model=List[UserOut])
def list_users(
    db: Session = Depends(get_db),
    _: User = Depends(require_roles([ROLE_ADMINISTRATOR])),
):
    return db.query(User).order_by(User.id).all()


@router.post("/api/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR])),
):
    if db.query(User).filter((User.username == payload.username) | (User.email == payload.email)).first():
        raise HTTPException(status_code=400, detail="Username or email already exists.")

    role = db.query(Role).filter(Role.name == payload.role_name).first()
    if not role:
        raise HTTPException(status_code=400, detail=f"Invalid role '{payload.role_name}'.")

    user = User(
        username=payload.username,
        email=payload.email,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
        role_id=role.id,
        assigned_truck_id=payload.assigned_truck_id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    record_audit_log(
        db=db,
        action="user_created",
        resource_type="user",
        resource_id=str(user.id),
        user=current_user,
        details={"username": user.username, "role": role.name},
        request=request,
    )
    return user


@router.put("/api/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: int,
    payload: UserUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_roles([ROLE_ADMINISTRATOR])),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    if payload.full_name is not None:
        user.full_name = payload.full_name
    if payload.is_active is not None:
        user.is_active = payload.is_active
    if payload.assigned_truck_id is not None:
        user.assigned_truck_id = payload.assigned_truck_id
    if payload.role_name is not None:
        role = db.query(Role).filter(Role.name == payload.role_name).first()
        if not role:
            raise HTTPException(status_code=400, detail="Invalid role name.")
        user.role_id = role.id

    db.commit()
    db.refresh(user)
    record_audit_log(
        db=db,
        action="user_updated",
        resource_type="user",
        resource_id=str(user.id),
        user=current_user,
        details=payload.model_dump(exclude_none=True),
        request=request,
    )
    return user
