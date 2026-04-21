from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user, require_admin
from app.models import ParseResultRow, Task, User
from app.schemas import PasswordChangeIn, TaskOut, UserOut, UserProfileOut
from app.security import get_password_hash, verify_password
from app.services import parse_cost, parse_tokens, task_to_out

router = APIRouter(prefix="/users", tags=["users"])


@router.get("", response_model=list[UserOut])
def list_users(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.name.asc()).all()
    return [
        UserOut(
            login=u.login,
            name=u.name,
            role=u.role,
            email=u.email,
            initials=u.initials,
            balance=u.balance,
            expense_month=u.expense_month,
            tokens_month=u.tokens_month,
        )
        for u in users
    ]


@router.get("/{login}/profile", response_model=UserProfileOut)
def user_profile(login: str, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if current.role != "Администратор" and current.login != login:
        raise HTTPException(status_code=403, detail="Forbidden")

    user = db.query(User).filter(User.login == login).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    tasks = db.query(Task).filter(Task.owner_login == user.login).order_by(Task.created_at.desc()).all()
    total = len(tasks)
    running = sum(1 for t in tasks if t.status == "run")
    done = sum(1 for t in tasks if t.status == "done")
    err = sum(1 for t in tasks if t.status == "err")
    tokens_total = sum(parse_tokens(t.tokens) for t in tasks)
    spend_total = sum(abs(parse_cost(t.cost)) for t in tasks)

    parse_task_ids = [t.id for t in tasks if t.type == "Парсинг"]
    leads_total = 0
    if parse_task_ids:
        leads_total = db.query(ParseResultRow).filter(ParseResultRow.task_id.in_(parse_task_ids)).count()

    return UserProfileOut(
        user=UserOut(
            login=user.login,
            name=user.name,
            role=user.role,
            email=user.email,
            initials=user.initials,
            balance=user.balance,
            expense_month=user.expense_month,
            tokens_month=user.tokens_month,
        ),
        total=total,
        running=running,
        done=done,
        err=err,
        tokens_total=tokens_total,
        spend_total=round(spend_total, 2),
        leads_total=leads_total,
        last_tasks=[TaskOut(**task_to_out(t).model_dump()) for t in tasks[:10]],
    )


@router.post("/me/password")
def change_password(data: PasswordChangeIn, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not verify_password(data.old_password, current.password_hash):
        raise HTTPException(status_code=400, detail="Current password is invalid")
    if len(data.new_password) < 6:
        raise HTTPException(status_code=400, detail="New password is too short")

    current.password_hash = get_password_hash(data.new_password)
    db.add(current)
    db.commit()
    return {"status": "ok"}
