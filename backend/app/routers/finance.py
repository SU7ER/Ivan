from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import require_admin
from app.models import Task, User
from app.schemas import FinanceSummaryOut, FinanceRowOut
from app.services import parse_cost, parse_tokens

router = APIRouter(prefix="/finance", tags=["finance"])


@router.get("/summary", response_model=FinanceSummaryOut)
def summary(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.query(Task).all()
    expense = sum(abs(parse_cost(r.cost)) for r in rows)
    tokens = sum(parse_tokens(r.tokens) for r in rows)
    return FinanceSummaryOut(balance=admin.balance, expense_total=round(expense, 2), tokens_total=tokens)


@router.get("/rows", response_model=list[FinanceRowOut])
def finance_rows(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    rows = db.query(Task).filter(Task.cost != "—").order_by(Task.created_at.desc()).all()
    return [
        FinanceRowOut(
            date=r.date_label,
            type=r.type,
            source=r.source,
            method=r.method,
            tokens=r.tokens,
            cost=r.cost,
            user=r.user_label,
        )
        for r in rows
    ]
