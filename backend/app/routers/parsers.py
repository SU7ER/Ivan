from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_admin
from app.models import ParserSite, User
from app.parser_registry import NEWS_PARSER_PREFIX, normalize_domain, build_draft_script_with_meta
from app.schemas import ParserSiteOut, ParserSiteDetailOut, ParserSiteUpsertIn, ParserGenerateDraftIn

router = APIRouter(prefix="/parsers", tags=["parsers"])


def _dt(x):
    return x.isoformat() if x else None


def _to_out(item: ParserSite) -> ParserSiteOut:
    return ParserSiteOut(
        id=item.id,
        domain=item.domain,
        parser_kind=item.parser_kind,
        status=item.status,
        is_active=item.is_active,
        has_script=bool((item.script_code or "").strip()),
        success_runs=item.success_runs or 0,
        fail_runs=item.fail_runs or 0,
        notes=item.notes or "",
        last_used_at=_dt(item.last_used_at),
        updated_at=_dt(item.updated_at) or "",
    )


def _to_detail(item: ParserSite) -> ParserSiteDetailOut:
    return ParserSiteDetailOut(
        id=item.id,
        domain=item.domain,
        parser_kind=item.parser_kind,
        status=item.status,
        is_active=item.is_active,
        script_code=item.script_code or "",
        notes=item.notes or "",
        success_runs=item.success_runs or 0,
        fail_runs=item.fail_runs or 0,
        last_used_at=_dt(item.last_used_at),
        updated_at=_dt(item.updated_at) or "",
    )


@router.get("/sites", response_model=list[ParserSiteOut])
def list_sites(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.query(ParserSite).filter(~ParserSite.domain.like(f"{NEWS_PARSER_PREFIX}%")).order_by(ParserSite.updated_at.desc()).all()
    return [_to_out(r) for r in rows]


@router.get("/sites/{domain}", response_model=ParserSiteDetailOut)
def site_details(domain: str, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    d = normalize_domain(domain)
    row = db.query(ParserSite).filter(ParserSite.domain == d).first()
    if not row:
        raise HTTPException(status_code=404, detail="Parser site not found")
    return _to_detail(row)


@router.post("/sites/upsert", response_model=ParserSiteDetailOut)
def upsert_site(data: ParserSiteUpsertIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    domain = normalize_domain(data.domain)
    if not domain:
        raise HTTPException(status_code=400, detail="Domain is empty")

    row = db.query(ParserSite).filter(ParserSite.domain == domain).first()
    if not row:
        row = ParserSite(domain=domain, created_by_login=admin.login)
        db.add(row)

    row.parser_kind = data.parser_kind
    row.status = data.status
    row.is_active = data.is_active
    row.script_code = data.script_code
    row.notes = data.notes

    db.commit()
    db.refresh(row)
    return _to_detail(row)


@router.post("/sites/generate-draft", response_model=ParserSiteDetailOut)
def generate_draft(data: ParserGenerateDraftIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    domain = normalize_domain(data.domain or data.sample_url or "")
    if not domain:
        raise HTTPException(status_code=400, detail="Domain is empty")

    row = db.query(ParserSite).filter(ParserSite.domain == domain).first()
    if not row:
        row = ParserSite(domain=domain, created_by_login=admin.login)
        db.add(row)

    if (row.script_code or "").strip() and not data.force:
        return _to_detail(row)

    script_code, note = build_draft_script_with_meta(
        domain,
        sample_url=data.sample_url,
        prefer_ai=True,
    )
    row.parser_kind = "ai_draft"
    row.status = "draft"
    row.is_active = True
    row.script_code = script_code
    row.notes = note

    db.commit()
    db.refresh(row)
    return _to_detail(row)
