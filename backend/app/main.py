from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.seed import init_db
from app.schemas import HealthOut
from app.routers import auth, tasks, parsing, news, finance, users, dashboard, parsers, parse_results
from app.news_scheduler import start_news_scheduler, stop_news_scheduler

settings = get_settings()
app = FastAPI(title=settings.app_name, debug=settings.debug)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup():
    init_db()
    start_news_scheduler()


@app.on_event("shutdown")
def on_shutdown():
    stop_news_scheduler()


@app.get("/health", response_model=HealthOut)
def health():
    return HealthOut(status="ok")


app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(tasks.router)
app.include_router(parsing.router)
app.include_router(news.router)
app.include_router(finance.router)
app.include_router(users.router)
app.include_router(parsers.router)
app.include_router(parse_results.router)
