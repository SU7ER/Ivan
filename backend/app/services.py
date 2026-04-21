from datetime import datetime
from app.models import Task
from app.schemas import TaskOut


def now_label() -> str:
    return datetime.now().strftime("%d.%m.%Y %H:%M")


def parse_cost(value: str) -> float:
    if not value or value == "—":
        return 0.0
    cleaned = value.replace("−", "-").replace("₽", "").replace(" ", "").replace(",", ".")
    try:
        return float(cleaned)
    except ValueError:
        return 0.0


def parse_tokens(value: str) -> int:
    if not value or value == "—":
        return 0
    try:
        return int(value.replace(" ", ""))
    except ValueError:
        return 0


def task_to_out(task: Task) -> TaskOut:
    return TaskOut(
        id=task.id,
        date=task.date_label,
        type=task.type,
        source=task.source,
        method=task.method,
        status=task.status,
        tokens=task.tokens,
        cost=task.cost,
        user=task.user_label,
        owner=task.owner_login,
    )
