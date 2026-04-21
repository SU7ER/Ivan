from datetime import datetime
from sqlalchemy import String, Integer, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db import Base


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    login: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(50))
    email: Mapped[str] = mapped_column(String(200))
    initials: Mapped[str] = mapped_column(String(10))
    balance: Mapped[str] = mapped_column(String(50), default="₽ 0")
    expense_month: Mapped[str] = mapped_column(String(50), default="₽ 0")
    tokens_month: Mapped[str] = mapped_column(String(50), default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    tasks: Mapped[list["Task"]] = relationship(back_populates="owner")
    news_jobs: Mapped[list["NewsJob"]] = relationship(back_populates="owner")
    news_sources: Mapped[list["NewsSource"]] = relationship(back_populates="owner")


class Task(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    date_label: Mapped[str] = mapped_column(String(30))
    type: Mapped[str] = mapped_column(String(30))
    source: Mapped[str] = mapped_column(String(255))
    method: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    tokens: Mapped[str] = mapped_column(String(30), default="—")
    cost: Mapped[str] = mapped_column(String(30), default="—")
    user_label: Mapped[str] = mapped_column(String(100))
    owner_login: Mapped[str] = mapped_column(ForeignKey("users.login"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    owner: Mapped[User] = relationship(back_populates="tasks")
    parse_rows: Mapped[list["ParseResultRow"]] = relationship(back_populates="task", cascade="all, delete-orphan")


class ParseResultRow(Base):
    __tablename__ = "parse_result_rows"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    row_no: Mapped[int] = mapped_column(Integer)
    row_kind: Mapped[str] = mapped_column(String(20), default="lead")
    category: Mapped[str] = mapped_column(String(120))
    company_name: Mapped[str] = mapped_column(String(255))
    inn: Mapped[str] = mapped_column(String(20))
    revenue: Mapped[str] = mapped_column(String(80))
    site: Mapped[str] = mapped_column(String(255))

    task: Mapped[Task] = relationship(back_populates="parse_rows")


class CrmCompany(Base):
    __tablename__ = "crm_companies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    company_name: Mapped[str] = mapped_column(String(255))
    inn: Mapped[str] = mapped_column(String(20), default="")
    site: Mapped[str] = mapped_column(String(255), default="")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class NewsJob(Base):
    __tablename__ = "news_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(Text)
    frequency: Mapped[str] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(20))
    summary_time: Mapped[str] = mapped_column(String(10), default="09:00")
    filters_text: Mapped[str] = mapped_column(Text, default="")
    owner_login: Mapped[str] = mapped_column(ForeignKey("users.login"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    owner: Mapped[User] = relationship(back_populates="news_jobs")
    runs: Mapped[list["NewsJobRun"]] = relationship(back_populates="job", cascade="all, delete-orphan")


class NewsSource(Base):
    __tablename__ = "news_sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(String(1000))
    source_type: Mapped[str] = mapped_column(String(80))
    owner_login: Mapped[str] = mapped_column(ForeignKey("users.login"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    owner: Mapped[User] = relationship(back_populates="news_sources")


class NewsFeedItem(Base):
    __tablename__ = "news_feed_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    text: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(120))
    image: Mapped[str] = mapped_column(String(500))
    link: Mapped[str] = mapped_column(String(1000), default="")
    published_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ParserSite(Base):
    __tablename__ = "parser_sites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    domain: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    parser_kind: Mapped[str] = mapped_column(String(30), default="ai_draft")
    status: Mapped[str] = mapped_column(String(20), default="draft")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    script_code: Mapped[str] = mapped_column(Text, default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_by_login: Mapped[str | None] = mapped_column(ForeignKey("users.login"), nullable=True)
    success_runs: Mapped[int] = mapped_column(Integer, default=0)
    fail_runs: Mapped[int] = mapped_column(Integer, default=0)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class ParseSheetExport(Base):
    __tablename__ = "parse_sheet_exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("tasks.id"), index=True)
    row_no: Mapped[int] = mapped_column(Integer)
    target: Mapped[str] = mapped_column(String(40), default="google_sheets")
    exported_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class NewsJobRun(Base):
    __tablename__ = "news_job_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("news_jobs.id"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="ok")
    items_count: Mapped[int] = mapped_column(Integer, default=0)
    summary_title: Mapped[str] = mapped_column(String(255), default="")
    run_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

    job: Mapped[NewsJob] = relationship(back_populates="runs")
