from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.models import Task, User

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary")
def summary(current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(Task)
    if current.role != "Администратор":
        q = q.filter(Task.owner_login == current.login)
    tasks = q.all()

    return {
        "tasks_total": len(tasks),
        "tasks_running": sum(1 for t in tasks if t.status == "run"),
        "tasks_done": sum(1 for t in tasks if t.status == "done"),
        "tasks_err": sum(1 for t in tasks if t.status == "err"),
        "balance": current.balance,
        "expense_month": current.expense_month,
        "tokens_month": current.tokens_month,
        "users_total": db.query(User).count() if current.role == "Администратор" else 1,
    }
