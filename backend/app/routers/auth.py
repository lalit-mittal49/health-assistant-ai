from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..models import AuditLog, Profile, User
from ..schemas import LoginIn, ProfileIn, RegisterIn, RoleUpdateIn
from ..security import (LOCK_MINUTES, MAX_FAILED_LOGINS, audit, check_password, create_token, current_user, dec, enc,
                        hash_password, require_role, verify_audit_chain)

router = APIRouter(prefix="/api", tags=["auth"])


def _token_out(user: User, db: Session) -> dict:
    role = user.role or "patient"
    return {"token": create_token(user.id, role), "email": user.email, "role": role, "has_profile": db.get(Profile, user.id) is not None}


@router.post("/auth/register")
def register(body: RegisterIn, request: Request, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    if db.query(User).filter_by(email=email).first():
        raise HTTPException(409, "An account with this email already exists")
    s = get_settings()
    if body.role == "clinician":
        if not s.clinician_invite_code or body.invite_code.strip() != s.clinician_invite_code:
            raise HTTPException(403, "Valid clinician invite code required")
    elif body.role == "admin":
        if not s.admin_invite_code or body.invite_code.strip() != s.admin_invite_code:
            raise HTTPException(403, "Valid admin invite code required")
    user = User(email=email, password_hash=hash_password(body.password), role=body.role)
    db.add(user)
    db.commit()
    audit(db, user.id, "register", f"role:{user.role}", request=request)
    return _token_out(user, db)


@router.post("/auth/login")
def login(body: LoginIn, request: Request, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=body.email.strip().lower()).first()
    now = datetime.now(timezone.utc)
    if user and user.locked_until and user.locked_until.replace(tzinfo=timezone.utc) > now:
        raise HTTPException(429, f"Too many failed attempts. Try again after {LOCK_MINUTES} minutes.")
    if not user or not check_password(body.password, user.password_hash):
        if user:
            user.failed_logins += 1
            if user.failed_logins >= MAX_FAILED_LOGINS:
                user.locked_until, user.failed_logins = now + timedelta(minutes=LOCK_MINUTES), 0
            db.commit()
        audit(db, user.id if user else None, "login_failed", body.email[:120], request)
        raise HTTPException(401, "Wrong email or password")
    user.failed_logins, user.locked_until = 0, None
    db.commit()
    audit(db, user.id, "login", request=request)
    return _token_out(user, db)


@router.get("/auth/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"email": user.email, "role": user.role or "patient", "has_profile": db.get(Profile, user.id) is not None}


@router.get("/profile")
def get_profile(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(Profile, user.id)
    if not p:
        return None
    audit(db, user.id, "profile_view", request=request)
    return dec(p.data_enc)


@router.put("/profile")
def put_profile(body: ProfileIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    p = db.get(Profile, user.id)
    if p:
        p.data_enc = enc(body.model_dump())
    else:
        db.add(Profile(user_id=user.id, data_enc=enc(body.model_dump())))
    db.commit()
    audit(db, user.id, "profile_update", request=request)
    return body.model_dump()


@router.get("/audit")
def my_audit(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(AuditLog).filter_by(user_id=user.id).order_by(AuditLog.id.desc()).limit(100).all()
    return [{"action": r.action, "target": r.target, "ip": r.ip, "at": r.at.isoformat(),
             "entry_hash": r.entry_hash[:12] if r.entry_hash else ""} for r in rows]


@router.get("/audit/verify")
def audit_verify(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return verify_audit_chain(db)


@router.get("/admin/users")
def admin_list_users(admin: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    return [{"id": u.id, "email": u.email, "role": u.role or "patient", "created_at": u.created_at.isoformat()}
            for u in db.query(User).order_by(User.id.asc()).all()]


@router.patch("/admin/users/{user_id}/role")
def admin_update_role(user_id: int, body: RoleUpdateIn, request: Request,
                      admin: User = Depends(require_role("admin")), db: Session = Depends(get_db)):
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(404, "User not found")
    target.role = body.role
    db.commit()
    audit(db, admin.id, "role_updated", f"user:{target.id}->{body.role}", request)
    return {"id": target.id, "email": target.email, "role": target.role}


@router.get("/admin/audit")
def admin_audit(admin: User = Depends(require_role("admin", "clinician")), db: Session = Depends(get_db)):
    rows = db.query(AuditLog).order_by(AuditLog.id.desc()).limit(200).all()
    return [{"id": r.id, "user_id": r.user_id, "action": r.action, "target": r.target, "ip": r.ip,
             "at": r.at.isoformat(), "prev_hash": r.prev_hash[:12], "entry_hash": r.entry_hash[:12]} for r in rows]


@router.delete("/account")
def delete_account(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from .cases import delete_case_files
    delete_case_files(db, user.id)
    audit(db, user.id, "account_deleted", "", request)
    if p := db.get(Profile, user.id):
        db.delete(p)
    db.delete(user)
    db.commit()
    return {"ok": True}
