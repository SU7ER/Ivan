import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.magnapak_filters import get_magnapak_news_filters
from app.models import NewsFeedItem, NewsJob, NewsJobRun, NewsSource, Task, User
from app.news_scheduler import run_news_job_once
from app.parser_registry import normalize_url
from app.schemas import NewsFeedOut, NewsJobCreateIn, NewsJobOut, NewsSourceCreateIn, NewsSourceOut, TaskOut
from app.services import now_label, task_to_out

router = APIRouter(prefix="/news", tags=["news"])


def _normalize_source_type(value: str) -> str:
    v = (value or "").strip().lower()
    if "rss" in v:
        return "RSS"
    if "авто" in v or "script" in v or "скрипт" in v or "ai" in v:
        return "Авто (скрипт + ИИ)"
    return "Авто (скрипт + ИИ)"


@router.get("/filter-presets", response_model=list[str])
def filter_presets(_: User = Depends(get_current_user)):
    return get_magnapak_news_filters()


@router.get("/sources", response_model=list[NewsSourceOut])
def list_sources(current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(NewsSource)
    if current.role != "Администратор":
        q = q.filter(NewsSource.owner_login == current.login)
    items = q.order_by(NewsSource.created_at.desc()).all()
    return [NewsSourceOut(id=i.id, url=i.url, source_type=i.source_type, owner=i.owner_login) for i in items]


@router.post("/sources", response_model=NewsSourceOut)
def add_source(data: NewsSourceCreateIn, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    url = normalize_url(data.url)
    if not url:
        raise HTTPException(status_code=400, detail="URL is empty")

    source_type = _normalize_source_type(data.source_type)

    existing = db.query(NewsSource).filter(
        NewsSource.owner_login == current.login,
        NewsSource.url == url,
    ).first()
    if existing:
        if existing.source_type != source_type:
            existing.source_type = source_type
            db.add(existing)
            db.commit()
            db.refresh(existing)
        return NewsSourceOut(id=existing.id, url=existing.url, source_type=existing.source_type, owner=existing.owner_login)

    item = NewsSource(url=url, source_type=source_type, owner_login=current.login)
    db.add(item)
    db.commit()
    db.refresh(item)
    return NewsSourceOut(id=item.id, url=item.url, source_type=item.source_type, owner=item.owner_login)


@router.get("/feed", response_model=list[NewsFeedOut])
def feed(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    items = db.query(NewsFeedItem).filter(NewsFeedItem.title != "Сводка новостей обновлена").order_by(NewsFeedItem.created_at.desc()).all()
    result: list[NewsFeedOut] = []
    for i in items:
        link = (i.link or "").strip()
        if not link:
            m = re.search(r"(https?://\S+)", i.text or "", flags=re.I)
            link = m.group(1).rstrip(").,;") if m else ""
        result.append(
            NewsFeedOut(
                id=i.id,
                title=i.title,
                text=i.text,
                source=i.source,
                image=i.image,
                link=link,
                published_at=(i.published_at.isoformat() if i.published_at else None),
                created_at=(i.created_at.isoformat() if i.created_at else None),
            )
        )
    return result


@router.get("/jobs", response_model=list[NewsJobOut])
def jobs(current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = db.query(NewsJob)
    if current.role != "Администратор":
        q = q.filter(NewsJob.owner_login == current.login)
    items = q.order_by(NewsJob.created_at.desc()).all()
    return [
        NewsJobOut(
            id=i.id,
            title=i.title,
            description=i.description,
            frequency=i.frequency,
            mode=i.mode,
            summary_time=i.summary_time or "09:00",
            filters=[x for x in (i.filters_text or "").split("\n") if x.strip()],
            last_run_at=(max((r.run_at for r in i.runs), default=None).isoformat() if i.runs else None),
            owner=i.owner_login,
        )
        for i in items
    ]


@router.post("/jobs", response_model=TaskOut)
def create_news_job(data: NewsJobCreateIn, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    title = data.description[:44] + ("..." if len(data.description) > 44 else "")
    filters = [x.strip() for x in data.filters if x.strip()] or get_magnapak_news_filters()
    summary_time = (data.summary_time or "09:00").strip()[:5]
    mode = "auto"

    job = NewsJob(
        title=title,
        description=data.description,
        frequency=data.frequency,
        mode=mode,
        summary_time=summary_time,
        filters_text="\n".join(filters),
        owner_login=current.login,
    )
    db.add(job)

    task = Task(
        id=f"t_{int(__import__('time').time() * 1000)}",
        date_label=now_label(),
        type="Новости",
        source=f"Новостная задача ({summary_time})",
        method=mode,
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


@router.post("/jobs/{job_id}/run-now")
def run_job_now(job_id: int, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    job = db.query(NewsJob).filter(NewsJob.id == job_id).first()
    if not job:
        return {"status": "error", "detail": "Job not found"}
    if current.role != "Администратор" and job.owner_login != current.login:
        return {"status": "error", "detail": "Forbidden"}

    try:
        result = run_news_job_once(db, job, reason="manual")
    except Exception as exc:
        db.rollback()
        return {"status": "error", "items": 0, "detail": str(exc)[:400]}
    return {
        "status": result.get("status", "ok"),
        "items": result.get("items", 0),
        "fetched": result.get("fetched", 0),
        "matched": result.get("matched", 0),
        "detail": result.get("detail"),
    }


@router.get("/jobs/{job_id}/runs")
def job_runs(job_id: int, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    job = db.query(NewsJob).filter(NewsJob.id == job_id).first()
    if not job:
        return []
    if current.role != "Администратор" and job.owner_login != current.login:
        return []

    rows = db.query(NewsJobRun).filter(NewsJobRun.job_id == job_id).order_by(NewsJobRun.run_at.desc()).limit(30).all()
    return [
        {
            "status": r.status,
            "items_count": r.items_count,
            "summary_title": r.summary_title,
            "run_at": r.run_at.isoformat() if r.run_at else None,
        }
        for r in rows
    ]
