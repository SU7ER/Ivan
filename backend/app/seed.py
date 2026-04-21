from sqlalchemy import text

from app.db import Base, engine, SessionLocal
from app.models import User, Task, ParserSite
from app.security import get_password_hash


def _run_migrations(db):
    db.execute(text("ALTER TABLE news_jobs ADD COLUMN IF NOT EXISTS summary_time VARCHAR(10) DEFAULT '09:00'"))
    db.execute(text("ALTER TABLE news_jobs ADD COLUMN IF NOT EXISTS filters_text TEXT DEFAULT ''"))
    db.execute(text("ALTER TABLE news_sources ALTER COLUMN url TYPE VARCHAR(1000)"))
    db.execute(text("ALTER TABLE news_feed_items ADD COLUMN IF NOT EXISTS link VARCHAR(1000) DEFAULT ''"))
    db.execute(text("ALTER TABLE news_feed_items ADD COLUMN IF NOT EXISTS published_at TIMESTAMP NULL"))
    db.execute(text("ALTER TABLE parse_result_rows ADD COLUMN IF NOT EXISTS row_kind VARCHAR(20) DEFAULT 'lead'"))
    db.execute(text("UPDATE parse_result_rows SET row_kind = 'lead' WHERE row_kind IS NULL OR row_kind = ''"))
    # Fix historical mojibake task types so UI filters and parse history work.
    db.execute(text("UPDATE tasks SET type = 'Парсинг' WHERE type NOT IN ('Парсинг', 'Новости')"))
    db.commit()


def _ensure_default_parsers(db):
    wiki = db.query(ParserSite).filter(ParserSite.domain == "wiki-prom.ru").first()
    if not wiki:
        db.add(
            ParserSite(
                domain="wiki-prom.ru",
                parser_kind="builtin",
                status="active",
                is_active=True,
                script_code="",
                notes="Встроенный парсер wiki-prom.ru",
                created_by_login="admin",
            )
        )
        db.commit()


def _repair_core_users(db):
    expected = {
        "admin": {
            "name": "Хвостанцев Иван Дмитриевич",
            "role": "Администратор",
            "initials": "ХИ",
            "email": "ivan@magnapak.ru",
        },
        "vadim": {
            "name": "Пранов Вадим Алексевич",
            "role": "Администратор",
            "initials": "ПВ",
            "email": "vadim@magnapak.ru",
        },
    }
    short_names = {
        "admin": "Хвостанцев И.",
        "vadim": "Пранов В.",
    }

    changed = False
    for login, fields in expected.items():
        user = db.query(User).filter(User.login == login).first()
        if not user:
            continue

        # Protect against mojibake/manual updates where Cyrillic was replaced with question marks.
        if user.name != fields["name"] or "?" in (user.name or ""):
            user.name = fields["name"]
            changed = True
        if user.role != fields["role"] or "?" in (user.role or ""):
            user.role = fields["role"]
            changed = True
        if user.initials != fields["initials"] or "?" in (user.initials or ""):
            user.initials = fields["initials"]
            changed = True
        if user.email != fields["email"] or "?" in (user.email or ""):
            user.email = fields["email"]
            changed = True
        db.add(user)

    task_rows = db.query(Task).filter(Task.owner_login.in_(list(short_names.keys()))).all()
    for task in task_rows:
        expected_label = short_names.get(task.owner_login)
        if expected_label and task.user_label != expected_label:
            task.user_label = expected_label
            db.add(task)
            changed = True

    if changed:
        db.commit()


def init_db() -> None:
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        _run_migrations(db)

        if db.query(User).count() == 0:
            users = [
                User(
                    login="admin",
                    password_hash=get_password_hash("admin123"),
                    name="Хвостанцев Иван Дмитриевич",
                    role="Администратор",
                    email="ivan@magnapak.ru",
                    initials="ХИ",
                    balance="₽ 86 232",
                    expense_month="₽ 24 180",
                    tokens_month="512 000",
                ),
                User(
                    login="vadim",
                    password_hash=get_password_hash("vadim123"),
                    name="Пранов Вадим Алексевич",
                    role="Администратор",
                    email="vadim@magnapak.ru",
                    initials="ПВ",
                    balance="₽ 64 410",
                    expense_month="₽ 15 330",
                    tokens_month="319 000",
                ),
            ]
            db.add_all(users)
            db.commit()

        _ensure_default_parsers(db)
        _repair_core_users(db)
    finally:
        db.close()
