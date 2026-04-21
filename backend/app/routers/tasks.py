from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.models import Task, User
from app.schemas import TaskOut, TaskCreateIn, TaskFiltersIn
from app.services import now_label, task_to_out

router = APIRouter(prefix="/tasks", tags=["tasks"])



def _visible_tasks_query(db: Session, user: User):
    q = db.query(Task)
    if user.role != "Администратор":
        q = q.filter(Task.owner_login == user.login)
    return q


def _apply_filters(query, filters: TaskFiltersIn):
    if filters.type != "all":
        query = query.filter(Task.type == filters.type)
    if filters.status != "all":
        query = query.filter(Task.status == filters.status)
    if filters.method != "all":
        query = query.filter(Task.method == filters.method)
    if filters.source.strip():
        query = query.filter(Task.source.ilike(f"%{filters.source.strip()}%"))
    return query


@router.get("", response_model=list[TaskOut])
def list_tasks(current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    tasks = _visible_tasks_query(db, current).order_by(Task.created_at.desc()).all()
    return [task_to_out(t) for t in tasks]


@router.post("/filter", response_model=list[TaskOut])
def filter_tasks(filters: TaskFiltersIn, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = _visible_tasks_query(db, current)
    q = _apply_filters(q, filters)
    tasks = q.order_by(Task.created_at.desc()).all()
    return [task_to_out(t) for t in tasks]


@router.get("/latest", response_model=list[TaskOut])
def latest_tasks(current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    tasks = _visible_tasks_query(db, current).order_by(Task.created_at.desc()).limit(5).all()
    return [task_to_out(t) for t in tasks]


@router.post("", response_model=TaskOut)
def create_task(data: TaskCreateIn, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    task = Task(
        id=f"t_{int(__import__('time').time() * 1000)}",
        date_label=now_label(),
        type=data.type,
        source=data.source.strip(),
        method="auto",
        status="run",
        tokens="—",
        cost="—",
        user_label=f"{current.name.split(' ')[0]} {current.name.split(' ')[1][0]}." if len(current.name.split(' ')) > 1 else current.name,
        owner_login=current.login,
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return task_to_out(task)
