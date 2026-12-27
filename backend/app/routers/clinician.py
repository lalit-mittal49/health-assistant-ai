"""Clinician review portal endpoints (RBAC: clinician or admin only)."""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Case, User
from ..pdf_report import build_pdf
from ..schemas import ClinicianReviewIn
from ..security import audit, dec, enc, require_role
from .cases import _out

router = APIRouter(prefix="/api/clinician", tags=["clinician"])


@router.get("/cases")
def list_review_queue(
    user: User = Depends(require_role("clinician", "admin")),
    db: Session = Depends(get_db),
):
    rows = db.query(Case).filter(Case.status == "analyzed").order_by(Case.id.desc()).all()
    out = []
    for c in rows:
        data = dec(c.data_enc) or {}
        result = dec(c.result_enc) or {}
        review = dec(c.clinician_review_enc)
        pt = result.get("patient", {})
        out.append({
            "id": c.id,
            "created_at": c.created_at.isoformat(),
            "patient_label": f"{pt.get('age', '?')}y / {pt.get('sex', '?')}",
            "complaint": (data.get("complaint") or "")[:100],
            "risk": (result.get("risk") or {}).get("level"),
            "top_condition": ((result.get("analysis") or {}).get("conditions") or [{}])[0].get("name"),
            "review_decision": review.get("decision") if review else "pending",
            "reviewed_at": review.get("reviewed_at") if review else None,
        })
    return out


@router.get("/cases/{case_id}")
def get_case_for_review(
    case_id: int,
    request: Request,
    user: User = Depends(require_role("clinician", "admin")),
    db: Session = Depends(get_db),
):
    c = db.get(Case, case_id)
    if not c or c.status != "analyzed":
        raise HTTPException(404, "Analyzed case not found")
    audit(db, user.id, "clinician_case_view", f"case:{c.id}", request)
    return _out(db, c)


@router.post("/cases/{case_id}/review")
def submit_review(
    case_id: int,
    body: ClinicianReviewIn,
    request: Request,
    user: User = Depends(require_role("clinician", "admin")),
    db: Session = Depends(get_db),
):
    c = db.get(Case, case_id)
    if not c or c.status != "analyzed":
        raise HTTPException(404, "Analyzed case not found")
    now = datetime.now(timezone.utc)
    review_payload = {
        **body.model_dump(),
        "reviewer_id": user.id,
        "reviewer_email": user.email,
        "reviewed_at": now.isoformat(),
    }
    c.clinician_review_enc = enc(review_payload)
    c.reviewed_by = user.id
    c.reviewed_at = now
    db.commit()
    audit(db, user.id, "clinician_review", f"case:{c.id}:{body.decision}", request)
    return _out(db, c)


@router.get("/cases/{case_id}/report.pdf")
def clinician_report_pdf(
    case_id: int,
    request: Request,
    user: User = Depends(require_role("clinician", "admin")),
    db: Session = Depends(get_db),
):
    c = db.get(Case, case_id)
    if not c or not c.result_enc:
        raise HTTPException(404, "Analyzed case not found")
    audit(db, user.id, "clinician_report_export", f"case:{c.id}", request)
    return Response(
        build_pdf(dec(c.result_enc), c.id, dec(c.clinician_review_enc)),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="health-report-{c.id}.pdf"'},
    )
