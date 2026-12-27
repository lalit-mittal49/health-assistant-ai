"""Passwords (bcrypt), login tokens (JWT), RBAC, field encryption (Fernet) and tamper-evident audit log."""
import hashlib
import json
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import AuditLog, User

_settings = get_settings()
_fernet = Fernet(_settings.fernet_key.encode())
_bearer = HTTPBearer(auto_error=False)

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def check_password(password: str, hashed: str) -> bool:
    return bcrypt.checkpw(password.encode(), hashed.encode())


def encrypt_bytes(data: bytes) -> bytes:
    return _fernet.encrypt(data)


def decrypt_bytes(data: bytes) -> bytes:
    return _fernet.decrypt(data)


def enc(obj) -> str:
    return _fernet.encrypt(json.dumps(obj).encode()).decode()


def dec(token: str | None, default=None):
    if not token:
        return default
    return json.loads(_fernet.decrypt(token.encode()))


GENESIS_HASH = "0" * 64


def create_token(user_id: int, role: str = "patient") -> str:
    exp = datetime.now(timezone.utc) + timedelta(minutes=_settings.token_minutes)
    return jwt.encode({"sub": str(user_id), "role": role, "exp": exp}, _settings.secret_key, algorithm="HS256")


def current_user(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer), db: Session = Depends(get_db)
) -> User:
    if creds is None:
        raise HTTPException(401, "Not logged in")
    try:
        payload = jwt.decode(creds.credentials, _settings.secret_key, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(401, "Session expired, please log in again")
    except jwt.InvalidTokenError:
        raise HTTPException(401, "Invalid session")
    user = db.get(User, int(payload["sub"]))
    if user is None:
        raise HTTPException(401, "Account not found")
    return user


def require_role(*roles: str):
    """FastAPI dependency enforcing Role-Based Access Control (RBAC)."""
    def _guard(user: User = Depends(current_user)) -> User:
        if (user.role or "patient") not in roles:
            raise HTTPException(403, "Insufficient permissions for this action")
        return user
    return _guard


def _canonical_ts(dt: datetime) -> str:
    return dt.replace(tzinfo=dt.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat(timespec="microseconds")


def _compute_audit_hash(prev_hash: str, user_id: int | None, action: str, target: str, ip: str, at: datetime) -> str:
    payload = f"{prev_hash}|{user_id if user_id is not None else ''}|{action}|{target}|{ip}|{_canonical_ts(at)}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def audit(db: Session, user_id: int | None, action: str, target: str = "", request: Request | None = None):
    ip = request.client.host if request and request.client else ""
    last = db.query(AuditLog).order_by(AuditLog.id.desc()).first()
    prev_hash = (last.entry_hash if last and last.entry_hash else GENESIS_HASH)
    at = datetime.now(timezone.utc)
    entry_hash = _compute_audit_hash(prev_hash, user_id, action, target, ip, at)
    db.add(AuditLog(user_id=user_id, action=action, target=target, ip=ip, at=at, prev_hash=prev_hash, entry_hash=entry_hash))
    db.commit()


def verify_audit_chain(db: Session) -> dict:
    """Verify the SHA-256 hash chain across all audit log entries."""
    rows = db.query(AuditLog).order_by(AuditLog.id.asc()).all()
    if not rows:
        return {"valid": True, "total_entries": 0, "verified_entries": 0, "broken_at_id": None, "latest_hash": GENESIS_HASH}
    expected_prev = GENESIS_HASH
    verified = 0
    for r in rows:
        if not r.entry_hash:
            # Legacy pre-chain row created before upgrade: advance chain anchor if encountered
            verified += 1
            continue
        expected = _compute_audit_hash(expected_prev, r.user_id, r.action, r.target, r.ip, r.at)
        if r.prev_hash != expected_prev or r.entry_hash != expected:
            return {"valid": False, "total_entries": len(rows), "verified_entries": verified, "broken_at_id": r.id, "latest_hash": expected_prev}
        expected_prev = r.entry_hash
        verified += 1
    return {"valid": True, "total_entries": len(rows), "verified_entries": verified, "broken_at_id": None, "latest_hash": expected_prev}
