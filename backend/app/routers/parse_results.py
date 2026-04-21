import re
from functools import lru_cache

from fastapi import APIRouter, Depends
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.db import get_db
from app.deps import get_current_user
from app.models import CrmCompany, ParseResultRow, Task, User
from app.schemas import ParsingDatabaseRowOut

router = APIRouter(prefix="/parse-results", tags=["parse-results"])

LEGAL_FORM_TOKENS = {
    "ооо",
    "ао",
    "зао",
    "оао",
    "пао",
    "ип",
    "ao",
    "ooo",
    "zao",
    "oao",
    "pao",
    "llc",
    "inc",
    "ltd",
    "corp",
    "company",
    "group",
    "акционерное",
    "общество",
    "ограниченной",
    "ответственностью",
    "публичное",
}


def _normalize_name(value: str) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[^0-9a-zа-яё\s]+", " ", text, flags=re.I)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _normalize_inn(value: str) -> str:
    digits = re.sub(r"\D+", "", str(value or ""))
    if len(digits) in {10, 12}:
        return digits
    return ""


def _normalize_site(value: str) -> str:
    site = str(value or "").strip().lower()
    site = re.sub(r"^https?://", "", site)
    site = re.sub(r"^www\.", "", site)
    return site.rstrip("/")


@lru_cache(maxsize=20000)
def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)

    if len(a) < len(b):
        a, b = b, a

    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        cur = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost))
        prev = cur
    return prev[-1]


def _similarity(a: str, b: str) -> float:
    left = _normalize_name(a)
    right = _normalize_name(b)
    if left == right:
        return 1.0
    max_len = max(len(left), len(right))
    if max_len == 0:
        return 1.0
    distance = _levenshtein(left, right)
    return 1.0 - (distance / max_len)


@lru_cache(maxsize=50000)
def _canonical_name(value: str) -> str:
    raw = _normalize_name(value)
    if not raw:
        return ""
    tokens = [t for t in raw.split() if t and t not in LEGAL_FORM_TOKENS and len(t) > 1]
    if not tokens:
        return raw
    return " ".join(tokens)


@lru_cache(maxsize=50000)
def _tokenize_name(value: str) -> frozenset[str]:
    canonical = _canonical_name(value)
    tokens = [t for t in canonical.split() if len(t) >= 3]
    return frozenset(tokens)


def _bucket_key(name: str) -> str:
    parts = (name or "").split()
    if not parts:
        return ""
    return parts[0][:4]


def _bucket_names(
    names: list[str],
) -> tuple[
    dict[str, list[tuple[str, frozenset[str]]]],
    dict[str, list[tuple[str, frozenset[str]]]],
]:
    by_prefix: dict[str, list[tuple[str, frozenset[str]]]] = {}
    by_first_char: dict[str, list[tuple[str, frozenset[str]]]] = {}
    for name in names:
        if not name:
            continue
        tokens = _tokenize_name(name)
        entry = (name, tokens)

        prefix = _bucket_key(name)
        if prefix:
            by_prefix.setdefault(prefix, []).append(entry)
        by_first_char.setdefault(name[0], []).append(entry)
    return by_prefix, by_first_char


def _has_name_match(name: str, candidates: list[tuple[str, frozenset[str]]], threshold: float = 0.84, max_candidates: int = 70) -> bool:
    if not name or not candidates:
        return False

    base_tokens = _tokenize_name(name)
    shortlist: list[tuple[float, str]] = []

    for candidate_name, candidate_tokens in candidates:
        if not candidate_name:
            continue
        if name == candidate_name:
            return True

        max_len = max(len(name), len(candidate_name))
        if max_len <= 0:
            return True

        if abs(len(name) - len(candidate_name)) / max_len > 0.45:
            continue

        if len(name) >= 10 and (name in candidate_name or candidate_name in name):
            return True

        if base_tokens and candidate_tokens:
            common = len(base_tokens.intersection(candidate_tokens))
            if common == 0:
                continue
            overlap = common / max(len(base_tokens), len(candidate_tokens))
            if overlap >= 0.95:
                return True
            shortlist.append((overlap, candidate_name))
            continue

        shortlist.append((0.0, candidate_name))

    if not shortlist:
        return False

    shortlist.sort(key=lambda x: x[0], reverse=True)
    for _score, candidate_name in shortlist[:max_candidates]:
        if _similarity(name, candidate_name) >= threshold:
            return True
    return False


def _load_visible_collected_rows(db: Session, user: User):
    query = (
        db.query(ParseResultRow, Task)
        .join(Task, Task.id == ParseResultRow.task_id)
        .filter(or_(ParseResultRow.row_kind.is_(None), ParseResultRow.row_kind != "category"))
    )
    if user.role != "Администратор":
        query = query.filter(Task.owner_login == user.login)
    return query.order_by(Task.created_at.desc(), ParseResultRow.row_no.asc()).all()


def _crm_to_out(rows: list[CrmCompany]) -> list[ParsingDatabaseRowOut]:
    out: list[ParsingDatabaseRowOut] = []
    for idx, row in enumerate(rows, start=1):
        out.append(
            ParsingDatabaseRowOut(
                n=idx,
                category="CRM выгрузка",
                name=(row.company_name or "—"),
                inn=(row.inn or "—"),
                site=(row.site or "—"),
                source="CRM",
                date=row.updated_at.strftime("%d.%m.%Y %H:%M") if row.updated_at else None,
            )
        )
    return out


def _collected_to_out(rows) -> list[ParsingDatabaseRowOut]:
    out: list[ParsingDatabaseRowOut] = []
    for idx, (row, task) in enumerate(rows, start=1):
        out.append(
            ParsingDatabaseRowOut(
                n=idx,
                category=(row.category or "—"),
                name=(row.company_name or "—"),
                inn=(row.inn or "—"),
                site=(row.site or "—"),
                source=(task.source or "—"),
                date=(task.date_label or None),
            )
        )
    return out


def _result_to_out(crm_rows: list[CrmCompany], collected_rows) -> list[ParsingDatabaseRowOut]:
    crm_inn = {
        normalized
        for normalized in (_normalize_inn(row.inn) for row in crm_rows)
        if normalized
    }
    crm_names = [canonical for canonical in (_canonical_name(row.company_name) for row in crm_rows) if canonical]
    crm_name_exact = set(crm_names)
    crm_buckets_prefix, crm_buckets_first_char = _bucket_names(crm_names)

    seen_keys: set[tuple[str, ...]] = set()
    out: list[ParsingDatabaseRowOut] = []

    for row, task in collected_rows:
        name = _canonical_name(row.company_name)
        inn = _normalize_inn(row.inn)

        if inn:
            if inn in crm_inn:
                continue
            dedupe_key = ("inn", inn)
        else:
            if not name:
                continue
            if name in crm_name_exact:
                continue

            candidates = list(crm_buckets_prefix.get(_bucket_key(name), []))
            if len(candidates) < 25:
                candidates.extend(crm_buckets_first_char.get(name[0], []))
            unique_candidates = list({candidate_name: (candidate_name, token_set) for candidate_name, token_set in candidates}.values())

            if _has_name_match(name, unique_candidates, threshold=0.84, max_candidates=70):
                continue
            dedupe_key = ("name", name, _normalize_site(row.site))

        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)

        out.append(
            ParsingDatabaseRowOut(
                n=len(out) + 1,
                category=(row.category or "—"),
                name=(row.company_name or "—"),
                inn=(row.inn or "—"),
                site=(row.site or "—"),
                source=(task.source or "—"),
                date=(task.date_label or None),
            )
        )

    return out


@router.get("/crm", response_model=list[ParsingDatabaseRowOut])
def crm_rows(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.query(CrmCompany).filter(CrmCompany.is_active.is_(True)).order_by(CrmCompany.company_name.asc()).all()
    return _crm_to_out(rows)


@router.get("/collected", response_model=list[ParsingDatabaseRowOut])
def collected_rows(current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = _load_visible_collected_rows(db, current)
    return _collected_to_out(rows)


@router.get("/result", response_model=list[ParsingDatabaseRowOut])
def result_rows(current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    crm = db.query(CrmCompany).filter(CrmCompany.is_active.is_(True)).all()
    collected = _load_visible_collected_rows(db, current)
    return _result_to_out(crm, collected)
