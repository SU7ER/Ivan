import io
import random
import re
from datetime import datetime
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse

import requests
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.ai_client import AIClientError, complete_text, is_openai_configured
from app.browser_fetch import fetch_html_with_fallback
from app.config import get_settings
from app.db import get_db
from app.deps import get_current_user
from app.google_sheets import append_rows as append_rows_to_gsheet
from app.magnapak_filters import get_magnapak_news_filters
from app.models import ParseResultRow, ParseSheetExport, ParserSite, Task, User
from app.parser_registry import (
    build_draft_script_with_meta,
    execute_parser_script,
    get_or_create_parser_site,
    mark_parser_run,
    normalize_domain,
    normalize_url,
)
from app.schemas import ParseResultRowOut, ParseRunIn, TaskOut
from app.services import now_label, task_to_out
from app.wiki_prom_parser import parse_wiki_prom

router = APIRouter(prefix="/parsing", tags=["parsing"])

UA = "Mozilla/5.0 (MagnapakParser/1.0)"
AI_REGEN_FAIL_THRESHOLD = 1
MAX_CATEGORY_LEN = 120
MAX_NAME_LEN = 255
MAX_INN_LEN = 20
MAX_REVENUE_LEN = 80
MAX_SITE_LEN = 255
MAX_PARSE_ROWS = 1000
MAX_ANALYSIS_CATEGORIES = 120
MAX_PAGINATION_URLS = 120
DISCOVERY_CRAWL_MAX_PAGES = 7
DISCOVERY_CRAWL_MAX_QUEUE_PER_PAGE = 4
DISCOVERY_AI_MAX_RETURN = 20

CATEGORY_HINTS = (
    "catalog",
    "category",
    "categories",
    "rubric",
    "rubrics",
    "section",
    "sections",
    "topic",
    "topics",
    "directory",
    "list",
    "lists",
    "exhibitor",
    "exhibitors",
    "participant",
    "participants",
    "company",
    "companies",
    "vendor",
    "vendors",
    "product",
    "products",
    "equipment",
    "collection",
    "goods",
    "каталог",
    "катег",
    "продукц",
    "оборуд",
    "товар",
)

SKIP_LINK_HINTS = (
    "login",
    "signin",
    "signup",
    "register",
    "cart",
    "basket",
    "privacy",
    "policy",
    "about",
    "contacts",
    "contact",
    "vacancy",
    "career",
    "forum",
)

NON_CATEGORY_SEGMENTS = {
    "news",
    "novosti",
    "article",
    "articles",
    "post",
    "posts",
    "blog",
    "tovar",
    "tovary",
    "product",
    "products",
    "sitemap",
    "obyavleniya",
    "obyavlenie",
    "event",
    "events",
    "tag",
    "search",
    "vacancy",
    "vacancies",
    "career",
    "careers",
    "about",
    "contacts",
    "contact",
    "privacy",
    "policy",
    "login",
    "signin",
    "signup",
    "register",
    "cart",
    "basket",
    "forum",
}


def _clean_html_text(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "", flags=re.S)
    return re.sub(r"\s+", " ", text).strip()


def _fetch_html_page(url: str) -> str:
    settings = get_settings()
    html_text, _ = fetch_html_with_fallback(
        url,
        request_timeout_sec=25,
        browser_enabled=settings.parser_browser_enabled,
        browser_timeout_sec=settings.parser_browser_timeout_sec,
        user_agent=UA,
        try_browser_when_shell=True,
    )
    return html_text


def _truncate(value: str, limit: int, default: str = "—") -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        text = default
    return text[:limit]


def _is_pdf_url(url: str) -> bool:
    low = (url or "").lower()
    parsed = urlparse(low)
    path = parsed.path or ""
    return path.endswith(".pdf") or ".pdf" in (parsed.query or "")


def _norm(text: str) -> str:
    t = (text or "").lower()
    t = re.sub(r"[^a-zа-яё0-9\s]+", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def _tokens(text: str) -> set[str]:
    return {x for x in _norm(text).split() if len(x) > 2}


RU_TO_LAT = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "e",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "h",
    "ц": "c",
    "ч": "ch",
    "ш": "sh",
    "щ": "sch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}


def _translit_ru_to_lat(text: str) -> str:
    return "".join(RU_TO_LAT.get(ch, ch) for ch in (text or "").lower())


def _filter_variants(text: str) -> set[str]:
    variants: set[str] = set()
    base = _norm(text)
    if base:
        variants.add(base)
    translit = _norm(_translit_ru_to_lat(text))
    if translit:
        variants.add(translit)

    expanded: set[str] = set(variants)
    for v in variants:
        for token in v.split():
            if len(token) >= 7:
                expanded.add(token[:-2])
            if len(token) >= 9:
                expanded.add(token[:-3])
    return {x for x in expanded if x}


def _score_relevance(text: str, filters: list[str]) -> int:
    source = _norm(text)
    source_lat = _norm(_translit_ru_to_lat(text))
    source_tokens = _tokens(source) | _tokens(source_lat)
    score = 0
    for f in filters:
        best = 0
        for f_norm in _filter_variants(f):
            if f_norm in source or f_norm in source_lat:
                best = max(best, 5)
                continue
            common = source_tokens.intersection(_tokens(f_norm))
            if common:
                best = max(best, min(3, len(common)))
        score += best
    return score


def _is_non_category_path(path: str) -> bool:
    p = (path or "").strip("/").lower()
    if not p:
        return True
    segments = [x for x in p.split("/") if x]
    if any(seg in NON_CATEGORY_SEGMENTS for seg in segments):
        return True
    if re.search(r"\d{4}/\d{2}/\d{2}", p):
        return True
    if re.search(r"\.(?:jpg|jpeg|png|gif|svg|webp|pdf|doc|docx|xls|xlsx|zip|rar)$", p):
        return True
    return False


def _is_fabricators_category_path(path: str) -> bool:
    p = (path or "").strip("/").lower()
    if not p:
        return False
    segments = [x for x in p.split("/") if x]
    if len(segments) < 2:
        return False
    if segments[0] != "proizvodstvo":
        return False
    if any(seg in NON_CATEGORY_SEGMENTS for seg in segments[1:]):
        return False
    return True


def _is_wiki_prom_category_path(path: str) -> bool:
    p = (path or "").strip("/").lower()
    if not p:
        return False
    return re.search(r"^\d+/[^/?#]+\.html$", p) is not None


IBPROM_REGION_HINTS = (
    "oblast",
    "krai",
    "respublik",
    "avtonomn",
    "okrug",
    "rayon",
    "federalny",
    "federaln",
    "moskva",
    "sankt-peterburg",
)

IBPROM_INDUSTRY_HINTS = (
    "promysh",
    "zavod",
    "oborud",
    "material",
    "metall",
    "mashin",
    "neftegaz",
    "energet",
    "khim",
    "pribor",
    "stroitel",
    "dobyv",
    "izolyat",
    "ogneuporn",
    "kabel",
    "armaturn",
    "kompressor",
    "nasos",
    "yuvelir",
)

GENERIC_REGION_HINTS = (
    "oblast",
    "krai",
    "respublik",
    "avtonomn",
    "okrug",
    "rayon",
    "moskva",
    "moskovsk",
    "sankt",
    "peterburg",
    "sevastopol",
    "yakuti",
    "chukot",
    "yamalo",
    "nenec",
    "sibir",
    "ural",
    "volga",
)

GENERIC_COMPANY_HINTS = (
    "ooo",
    "ao",
    "oao",
    "zao",
    "pao",
    "npp",
    "npo",
    "fabrika",
    "kombinat",
    "factory",
    "plant",
    "company",
    "group",
    "holding",
    "imeni",
    "zavod",
)

GENERIC_CATEGORY_CORE_HINTS = (
    "catalog",
    "category",
    "categories",
    "rubric",
    "section",
    "directory",
    "list",
    "lists",
    "spisok",
    "predpriyatiya",
    "zavody",
    "proizvoditeli",
    "promysh",
    "oborud",
    "mashin",
    "metall",
    "neftegaz",
    "khim",
    "energet",
    "pribor",
    "nasos",
    "kompressor",
    "koteln",
    "каталог",
    "катег",
    "список",
    "предприят",
    "завод",
    "производител",
    "промышлен",
    "оборуд",
    "машин",
    "энергет",
    "прибор",
    "насосн",
    "компресс",
    "котельн",
)


GENERIC_CATEGORY_STRONG_HINTS = (
    "catalog",
    "category",
    "categories",
    "rubric",
    "section",
    "directory",
    "list",
    "lists",
    "spisok",
    "predpriyatiya",
    "zavody",
    "proizvoditeli",
    "promyshlennost",
    "oborudovani",
    "equipment",
    "каталог",
    "катег",
    "список",
    "предприятия",
    "заводы",
    "производител",
    "промышлен",
    "оборуд",
)


def _is_ibprom_category_path(path: str) -> bool:
    p = (path or "").strip("/").lower()
    if not p:
        return False
    if "/" in p:
        return False
    if p in {"spisok_predpriyatiy", "spisok-predpriyatiy"}:
        return True
    if _is_non_category_path(p):
        return False
    if any(h in p for h in IBPROM_REGION_HINTS):
        return False

    # ibprom category pages are usually broad industrial rubrics.
    if p.startswith("predpriyatiya-"):
        tail = p[len("predpriyatiya-") :]
        return any(h in tail for h in IBPROM_INDUSTRY_HINTS)
    if p.startswith(("zavody-", "proizvoditeli-")):
        return True
    if p.endswith(("-predpriyatiya", "-zavody")):
        return True
    if "promyshlennost" in p:
        return True
    if "mashinostroenie" in p:
        return True
    if "oborudovani" in p and "predpriyati" in p:
        return True

    # Singular factory pages are usually company cards, not categories.
    if re.search(r"(^|-)zavod($|-)", p):
        return False
    return False


def _slug_tokens(value: str) -> list[str]:
    raw = unquote(str(value or "")).lower()
    raw = re.sub(r"\.html?$", "", raw, flags=re.I)
    raw = raw.replace("_", "-")
    raw = re.sub(r"[^a-zа-яё0-9-]+", "-", raw, flags=re.I)
    raw = re.sub(r"-+", "-", raw).strip("-")
    return [token for token in raw.split("-") if token and not token.isdigit()]


def _has_category_core_hint(text: str) -> bool:
    normalized = _norm(text)
    if not normalized:
        return False
    return any(h in normalized for h in GENERIC_CATEGORY_CORE_HINTS)


def _has_strong_category_hint(text: str) -> bool:
    normalized = _norm(text)
    if not normalized:
        return False
    return any(h in normalized for h in GENERIC_CATEGORY_STRONG_HINTS)


def _is_probably_company_or_region_url(url: str, title: str = "") -> bool:
    parsed = urlparse(normalize_url(url))
    path = (parsed.path or "").strip("/").lower()
    if not path:
        return False

    tokens = _slug_tokens(path)
    if not tokens:
        return False

    has_category_hint = _has_strong_category_hint(f"{path} {title}")
    joined = " ".join(tokens)

    if any(h in joined for h in GENERIC_REGION_HINTS) and not has_category_hint:
        return True

    low_title = _norm(title)
    if re.search(r"\b(ооо|ао|оао|пао|зао|ип)\b", low_title):
        return True

    if any(token in GENERIC_COMPANY_HINTS for token in tokens) and not has_category_hint:
        return True

    if "zavod" in tokens and "zavody" not in tokens and not has_category_hint:
        return True

    segments = [s for s in path.split("/") if s]
    if len(segments) == 1 and len(tokens) >= 3 and not has_category_hint:
        return True
    if len(segments) == 1 and len(tokens) == 2 and not has_category_hint:
        if any(token in GENERIC_COMPANY_HINTS for token in tokens):
            return True
    if len(segments) == 1 and not has_category_hint:
        if len(tokens) == 1 and len(tokens[0]) <= 6:
            return True
        if len(tokens) <= 2 and all(len(t) <= 8 for t in tokens):
            return True

    return False


def _is_probably_category_url(url: str, title: str = "") -> bool:
    parsed = urlparse(url)
    path = (parsed.path or "").strip("/").lower()
    if not path:
        return False
    has_strong_hint = _has_strong_category_hint(f"{path} {title}")
    if _is_non_category_path(path):
        return False
    if any(h in path for h in CATEGORY_HINTS):
        return True
    if re.search(r"\d{4}/\d{2}/\d{2}", path):
        return False
    if any(h in path for h in SKIP_LINK_HINTS):
        return False
    if _is_probably_company_or_region_url(url, title):
        return False
    if path.count("/") == 0 and not has_strong_hint:
        return False
    if path.count("/") == 0 and 1 < len(path) <= 48:
        return True
    if path.count("/") >= 1 and not any(h in path for h in SKIP_LINK_HINTS):
        return True
    return False


def _is_homepage_url(url: str) -> bool:
    parsed = urlparse(url)
    path = (parsed.path or "").strip().lower()
    if path in {"", "/", "/index", "/index.html", "/index.htm", "/index.php"}:
        return True
    segment = path.strip("/")
    if segment in {"ru", "en"}:
        return True
    return False


def _pretty_category_name(url: str) -> str:
    parsed = urlparse(url)
    path = (parsed.path or "").strip("/")
    if not path:
        return "Главная"
    last_segment = unquote(path.split("/")[-1]).strip()
    last_segment = re.sub(r"\.html?$", "", last_segment, flags=re.I)
    cleaned = re.sub(r"[-_]+", " ", last_segment)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) >= 2:
        return cleaned[:MAX_NAME_LEN]
    return path[:MAX_NAME_LEN]


def _build_category_suggestion_rows(run_url: str, domain: str, candidate_urls: list[str], limit: int = MAX_ANALYSIS_CATEGORIES) -> list[dict]:
    rows: list[dict] = []
    seen: set[str] = set()

    for raw in candidate_urls:
        u = normalize_url(raw)
        if not u:
            continue
        if normalize_domain(u) != domain:
            continue
        if u in seen:
            continue
        seen.add(u)
        rows.append(
            {
                "n": len(rows) + 1,
                "kind": "category",
                "cat": "Подходящая категория",
                "name": _pretty_category_name(u),
                "inn": "—",
                "rev": "—",
                "site": u,
            }
        )
        if len(rows) >= limit:
            break

    if rows:
        return rows

    fallback_url = normalize_url(run_url)
    if (
        fallback_url
        and normalize_domain(fallback_url) == domain
        and not _is_homepage_url(fallback_url)
        and _is_probably_category_url(fallback_url)
    ):
        return [
            {
                "n": 1,
                "kind": "category",
                "cat": "Подходящая категория",
                "name": _pretty_category_name(fallback_url),
                "inn": "—",
                "rev": "—",
                "site": fallback_url,
            }
        ]
    return []


def _unique_urls(urls: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        normalized = normalize_url(raw)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        out.append(normalized)
    return out


def _discover_fabricators_category_urls(run_url: str, filters: list[str], limit: int = MAX_ANALYSIS_CATEGORIES) -> list[str]:
    domain = "fabricators.ru"
    seeds = [
        urljoin(run_url, "/sitemap/rubriki"),
        urljoin(run_url, "/proizvodstvo"),
        urljoin(run_url, "/zavody"),
    ]
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()

    for seed in seeds:
        normalized_seed = normalize_url(seed)
        if not normalized_seed:
            continue
        try:
            html = _fetch_html_page(normalized_seed)
        except Exception:
            continue

        for href, title_html in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html, flags=re.I | re.S):
            absolute = normalize_url(urljoin(normalized_seed, (href or "").strip()))
            if not absolute:
                continue
            if normalize_domain(absolute) != domain:
                continue
            path = (urlparse(absolute).path or "").strip("/").lower()
            if not _is_fabricators_category_path(path):
                continue
            if _is_non_category_path(path):
                continue
            if absolute in seen:
                continue
            seen.add(absolute)

            title = _clean_html_text(title_html)
            relevance = _score_relevance(f"{title} {absolute}", filters)
            seed_bonus = 6 if "/sitemap/rubriki" in normalized_seed else 3
            score = relevance + seed_bonus
            scored.append((score, absolute))

    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[str] = []
    for _, u in scored:
        out.append(u)
        if len(out) >= limit:
            break
    return out


def _discover_wiki_prom_category_urls(run_url: str, filters: list[str], limit: int = MAX_ANALYSIS_CATEGORIES) -> list[str]:
    domain = "wiki-prom.ru"
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()

    try:
        home_html = _fetch_html_page(run_url)
    except Exception:
        home_html = ""

    mr_pages: list[str] = []
    if home_html:
        for href, _title_html in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", home_html, flags=re.I | re.S):
            absolute = normalize_url(urljoin(run_url, (href or "").strip()))
            if not absolute:
                continue
            if normalize_domain(absolute) != domain:
                continue
            path = (urlparse(absolute).path or "").strip("/").lower()
            if re.search(r"^mr/[^/?#]+\.html$", path) is None:
                continue
            if absolute in mr_pages:
                continue
            mr_pages.append(absolute)

    if not mr_pages:
        mr_pages = [normalize_url(run_url)] if normalize_url(run_url) else []
    mr_pages = mr_pages[:40]

    for seed in mr_pages:
        if not seed:
            continue
        try:
            html = _fetch_html_page(seed)
        except Exception:
            continue

        for href, title_html in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html, flags=re.I | re.S):
            absolute = normalize_url(urljoin(seed, (href or "").strip()))
            if not absolute:
                continue
            if normalize_domain(absolute) != domain:
                continue
            path = (urlparse(absolute).path or "").strip("/").lower()
            if not _is_wiki_prom_category_path(path):
                continue
            if absolute in seen:
                continue
            seen.add(absolute)

            title = _clean_html_text(title_html)
            relevance = _score_relevance(f"{title} {absolute}", filters)
            if re.search(r"завод|оборуд|техник|агрегат|насосн|компресс|котельн|газов", _norm(f"{title} {absolute}")):
                relevance += 2
            score = relevance + 2
            scored.append((score, absolute))

    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[str] = []
    for _score, u in scored:
        out.append(u)
        if len(out) >= limit:
            break
    return out


def _discover_ibprom_category_urls(run_url: str, filters: list[str], limit: int = MAX_ANALYSIS_CATEGORIES) -> list[str]:
    domain = "ibprom.ru"
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()

    seeds = [
        run_url,
        urljoin(run_url, "/"),
        urljoin(run_url, "/spisok_predpriyatiy"),
        urljoin(run_url, "/spisok-predpriyatiy"),
    ]
    for seed in seeds:
        normalized_seed = normalize_url(seed)
        if not normalized_seed:
            continue
        try:
            html = _fetch_html_page(normalized_seed)
        except Exception:
            continue

        for href, title_html in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html, flags=re.I | re.S):
            absolute = normalize_url(urljoin(normalized_seed, (href or "").strip()))
            if not absolute:
                continue
            if normalize_domain(absolute) != domain:
                continue
            path = (urlparse(absolute).path or "").strip("/").lower()
            if not _is_ibprom_category_path(path):
                continue
            if absolute in seen:
                continue
            seen.add(absolute)

            title = _clean_html_text(title_html)
            relevance = _score_relevance(f"{title} {absolute}", filters)
            score = relevance + 2
            scored.append((score, absolute))

    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[str] = []
    for _score, u in scored:
        out.append(u)
        if len(out) >= limit:
            break
    return out


def _filter_category_candidates(run_url: str, domain: str, urls: list[str], filters: list[str], limit: int = MAX_ANALYSIS_CATEGORIES) -> list[str]:
    def _category_dedupe_key(candidate_url: str) -> tuple[str, str]:
        parsed = urlparse(normalize_url(candidate_url))
        path = (parsed.path or "/").strip("/").lower()
        path = path.replace("_", "-")
        path = re.sub(r"-+", "-", path)
        return normalize_domain(candidate_url), path

    scored: list[tuple[int, str]] = []
    seen: set[str] = set()

    for raw in urls:
        u = normalize_url(raw)
        if not u:
            continue
        if normalize_domain(u) != domain:
            continue
        if u in seen:
            continue
        if _is_homepage_url(u):
            continue

        path = (urlparse(u).path or "").strip("/").lower()
        if _is_non_category_path(path):
            continue

        if domain == "fabricators.ru":
            if not _is_fabricators_category_path(path):
                continue
        if domain.endswith("wiki-prom.ru"):
            if not _is_wiki_prom_category_path(path):
                continue
        if domain.endswith("ibprom.ru"):
            if not _is_ibprom_category_path(path):
                continue

        row_name = _pretty_category_name(u)
        if _is_probably_company_or_region_url(u, row_name):
            continue
        category_like = _is_probably_category_url(u, row_name)
        score = _score_relevance(f"{_pretty_category_name(u)} {u}", filters)
        if category_like:
            score += 2
        if domain == "fabricators.ru" and path.startswith("proizvodstvo/"):
            score += 3
        if domain == "fabricators.ru" and score <= 0:
            score = 1
        if domain.endswith("wiki-prom.ru") and score <= 0:
            score = 1
        if domain.endswith("ibprom.ru") and score <= 0:
            score = 1
        if score <= 0 and not category_like:
            continue

        seen.add(u)
        scored.append((score, u))

    if domain == "fabricators.ru":
        for u in _discover_fabricators_category_urls(run_url, filters, limit=max(60, limit)):
            if u in seen:
                continue
            seen.add(u)
            path = (urlparse(u).path or "").strip("/").lower()
            score = _score_relevance(f"{_pretty_category_name(u)} {u}", filters) + (3 if path.startswith("proizvodstvo/") else 1)
            scored.append((score, u))
    if domain.endswith("wiki-prom.ru"):
        for u in _discover_wiki_prom_category_urls(run_url, filters, limit=max(60, limit)):
            if u in seen:
                continue
            seen.add(u)
            score = _score_relevance(f"{_pretty_category_name(u)} {u}", filters) + 2
            if score <= 0:
                score = 1
            scored.append((score, u))
    if domain.endswith("ibprom.ru"):
        for u in _discover_ibprom_category_urls(run_url, filters, limit=max(60, limit)):
            if u in seen:
                continue
            seen.add(u)
            score = _score_relevance(f"{_pretty_category_name(u)} {u}", filters) + 2
            if score <= 0:
                score = 1
            scored.append((score, u))

    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[str] = []
    seen_out: set[tuple[str, str]] = set()
    for _, u in scored:
        key = _category_dedupe_key(u)
        if key in seen_out:
            continue
        seen_out.add(key)
        out.append(u)
        if len(out) >= limit:
            break

    if not out and domain == "fabricators.ru":
        fallback = _discover_fabricators_category_urls(run_url, filters=[], limit=limit)
        out = [u for u in fallback if normalize_domain(u) == domain][:limit]
    if not out and domain.endswith("wiki-prom.ru"):
        fallback = _discover_wiki_prom_category_urls(run_url, filters=[], limit=limit)
        out = [u for u in fallback if normalize_domain(u) == domain][:limit]
    if not out and domain.endswith("ibprom.ru"):
        fallback = _discover_ibprom_category_urls(run_url, filters=[], limit=limit)
        out = [u for u in fallback if normalize_domain(u) == domain][:limit]
    return out


def _pagination_group_key(url: str) -> tuple[str, str, str]:
    normalized = normalize_url(url)
    parsed = urlparse(normalized)
    path = (parsed.path or "/").lower()
    path = re.sub(r"/page\d+/", "/", path, flags=re.I)
    path = re.sub(r"/page\d+$", "/", path, flags=re.I)
    path = re.sub(r"[-_/]page[-_/]?\d+$", "", path, flags=re.I)
    path = re.sub(r"/{2,}", "/", path).rstrip("/") or "/"

    query_pairs = [(k, v) for k, v in parse_qsl(parsed.query or "", keep_blank_values=True) if "page" not in k.lower()]
    query_key = urlencode(sorted(query_pairs))
    return normalize_domain(normalized), path, query_key


def _extract_page_no(url: str) -> int:
    normalized = normalize_url(url)
    parsed = urlparse(normalized)
    low = normalized.lower()

    path_match = re.search(r"/page(\d+)(?:/|$)", (parsed.path or "").lower())
    if path_match:
        try:
            return max(1, int(path_match.group(1)))
        except Exception:
            return 1

    query_match = re.search(r"(?:[?&](?:page|p|pagen|pagen_\d+|pg)=(\d+))", low)
    if query_match:
        try:
            return max(1, int(query_match.group(1)))
        except Exception:
            return 1

    return 1


def _is_pagination_hint(url: str, anchor_text: str) -> bool:
    low = (url or "").lower()
    text = (anchor_text or "").strip().lower()
    if re.search(r"/page\d+(?:/|$)", low):
        return True
    if re.search(r"/(?:stranica|page|p)/?\d+(?:/|$)", low):
        return True
    if re.search(r"/\d+(?:/|$)", urlparse(low).path or ""):
        return True
    if re.search(r"(?:[?&](?:page|p|pagen|pagen_\d+|pg)=\d+)", low):
        return True
    if text in {"next", "prev", "previous", "далее", "следующая", "предыдущая", ">", "<", ">>", "<<"}:
        return True
    return False


def _discover_pagination_urls(base_url: str, domain: str, max_pages: int = MAX_PAGINATION_URLS) -> list[str]:
    base = normalize_url(base_url)
    if not base:
        return []
    if normalize_domain(base) != domain:
        return [base]

    group_key = _pagination_group_key(base)
    queue: list[str] = [base]
    seen: set[str] = {base}

    while queue and len(seen) < max_pages:
        current = queue.pop(0)
        try:
            html = _fetch_html_page(current)
        except Exception:
            continue

        for href, text_html in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html, flags=re.I | re.S):
            absolute = urljoin(current, (href or "").strip())
            if not absolute.startswith("http"):
                continue
            if normalize_domain(absolute) != domain:
                continue
            if any(h in absolute.lower() for h in SKIP_LINK_HINTS):
                continue

            text = _clean_html_text(text_html)
            if not _is_pagination_hint(absolute, text):
                continue
            if _pagination_group_key(absolute) != group_key:
                continue

            normalized = normalize_url(absolute)
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            queue.append(normalized)
            if len(seen) >= max_pages:
                break

    ordered = sorted(seen, key=lambda u: (_extract_page_no(u), u))
    if base in ordered:
        ordered.remove(base)
        ordered.insert(0, base)
    return ordered


def _expand_urls_with_pagination(urls: list[str], domain: str, max_total: int = MAX_PAGINATION_URLS) -> list[str]:
    if not urls:
        return []

    out: list[str] = []
    seen: set[str] = set()

    for raw in urls:
        u = normalize_url(raw)
        if not u:
            continue
        pages = _discover_pagination_urls(u, domain, max_pages=max_total)
        if not pages:
            pages = [u]

        for page_url in pages:
            if page_url in seen:
                continue
            seen.add(page_url)
            out.append(page_url)
            if len(out) >= max_total:
                return out
    return out


def _score_candidate_url(url: str, filters: list[str]) -> int:
    score = _score_relevance(f"{_pretty_category_name(url)} {url}", filters)
    name = _pretty_category_name(url)
    if _is_probably_category_url(url, name):
        score += 2
    if _is_probably_company_or_region_url(url, name):
        score -= 4
    path = (urlparse(url).path or "").strip("/").lower()
    if re.search(r"^\d+/[^/?#]+\.html$", path):
        score += 2
    return score


def _rank_candidate_urls(urls: list[str], filters: list[str], limit: int) -> list[str]:
    scored: list[tuple[int, str]] = []
    seen: set[str] = set()
    for raw in urls:
        u = normalize_url(raw)
        if not u:
            continue
        if u in seen:
            continue
        seen.add(u)
        scored.append((_score_candidate_url(u, filters), u))

    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[str] = []
    for _score, u in scored:
        out.append(u)
        if len(out) >= limit:
            break
    return out


def _is_discovery_enough(urls: list[str], filters: list[str], top_n: int) -> bool:
    ranked = _rank_candidate_urls(urls, filters, limit=max(30, top_n))
    if not ranked:
        return False
    required_count = min(20, max(4, top_n // 10))
    strong_count = 0
    for u in ranked[:required_count]:
        if _score_candidate_url(u, filters) >= 2:
            strong_count += 1
    return len(ranked) >= required_count and strong_count >= max(2, required_count // 2)


def _extract_candidate_links_from_html(
    base_url: str,
    html: str,
    domain: str,
    filters: list[str],
    *,
    strict: bool,
) -> list[tuple[int, str, str]]:
    scored: list[tuple[int, str, str]] = []
    for href, title_html in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html or "", flags=re.I | re.S):
        href = (href or "").strip()
        if not href:
            continue

        absolute = normalize_url(urljoin(base_url, href))
        if not absolute or not absolute.startswith("http"):
            continue
        if normalize_domain(absolute) != domain:
            continue
        if _is_homepage_url(absolute):
            continue

        low_url = absolute.lower()
        if any(h in low_url for h in SKIP_LINK_HINTS):
            continue
        if re.search(r"/\d{4}/\d{2}/\d{2}/", low_url):
            continue
        if _is_non_category_path(urlparse(absolute).path or ""):
            continue

        title = _clean_html_text(title_html)
        if len(title) < 2:
            continue
        if _is_probably_company_or_region_url(absolute, title):
            continue

        category_like = _is_probably_category_url(absolute, title)
        score = _score_relevance(f"{title} {absolute}", filters)
        if category_like:
            score += 2
        if title.lower() in {"каталог", "продукция", "товары", "оборудование"}:
            score += 2

        if strict:
            if not category_like and score < 3:
                continue
            if score <= 0:
                continue
        else:
            if score <= 0 and not category_like:
                continue

        scored.append((score, absolute, title))
    return scored


def _discover_candidate_urls_deep_crawl(
    url: str,
    domain: str,
    filters: list[str],
    *,
    top_n: int,
    max_pages: int = DISCOVERY_CRAWL_MAX_PAGES,
) -> list[str]:
    start = normalize_url(url)
    if not start:
        return []
    queue: list[str] = [start]
    crawled: set[str] = set()
    collected: list[str] = []

    while queue and len(crawled) < max_pages:
        current = queue.pop(0)
        if current in crawled:
            continue
        crawled.add(current)

        try:
            html = _fetch_html_page(current)
        except Exception:
            continue

        links = _extract_candidate_links_from_html(current, html, domain, filters, strict=False)
        links.sort(key=lambda x: x[0], reverse=True)
        collected.extend([u for _score, u, _title in links])

        queued_now = 0
        for _score, candidate_url, title in links:
            if queued_now >= DISCOVERY_CRAWL_MAX_QUEUE_PER_PAGE:
                break
            if candidate_url in crawled or candidate_url in queue:
                continue
            path = (urlparse(candidate_url).path or "").strip("/").lower()
            segments = [s for s in path.split("/") if s]
            depth = len(segments)
            looks_hub = (
                depth <= 2
                or any(h in candidate_url.lower() for h in CATEGORY_HINTS)
                or any(h in _norm(title) for h in ("каталог", "промышлен", "оборуд", "машино", "завод"))
            )
            if not looks_hub:
                continue
            queue.append(candidate_url)
            queued_now += 1

    return _rank_candidate_urls(collected, filters, limit=top_n)


def _discover_candidate_urls(url: str, domain: str, filters: list[str], top_n: int = 4) -> list[str]:
    if _is_probably_category_url(url):
        return [url]

    try:
        html = _fetch_html_page(url)
    except Exception:
        return [url]

    scored = _extract_candidate_links_from_html(url, html, domain, filters, strict=True)
    scored.sort(key=lambda x: x[0], reverse=True)
    out: list[str] = []
    seen: set[str] = set()
    for _score, u, _title in scored:
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
        if len(out) >= top_n:
            break
    return out or [url]


def _extract_urls_from_ai_output(text: str, base_url: str, domain: str) -> list[str]:
    urls: list[str] = []
    for raw in re.findall(r"https?://[^\s<>\"]+", text or "", flags=re.I):
        candidate = raw.strip().rstrip(".,);")
        if normalize_domain(candidate) == domain:
            urls.append(normalize_url(candidate))

    for line in (text or "").splitlines():
        line = line.strip(" -*\t")
        if not line.startswith("/"):
            continue
        candidate = urljoin(base_url, line)
        if normalize_domain(candidate) == domain:
            urls.append(normalize_url(candidate))

    out: list[str] = []
    seen: set[str] = set()
    for u in urls:
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
    return out


def _discover_candidate_urls_with_ai(
    url: str,
    domain: str,
    filters: list[str],
    *,
    top_n: int = 4,
    prefer_ai: bool = False,
) -> list[str]:
    heuristic = _discover_candidate_urls(url, domain, filters, top_n=max(8, top_n))
    if _is_probably_category_url(url):
        return [url]
    deep = _discover_candidate_urls_deep_crawl(
        url,
        domain,
        filters,
        top_n=max(24, top_n * 3),
        max_pages=DISCOVERY_CRAWL_MAX_PAGES,
    )
    merged_seed = _rank_candidate_urls([*heuristic, *deep], filters, limit=max(24, top_n * 3))
    if _is_discovery_enough(merged_seed, filters, top_n):
        return merged_seed[:top_n]
    if not prefer_ai or not is_openai_configured():
        return merged_seed[:top_n] or heuristic[:top_n]

    try:
        html = _fetch_html_page(url)
    except Exception:
        return merged_seed[:top_n] or heuristic[:top_n]

    scored = _extract_candidate_links_from_html(url, html, domain, filters, strict=False)

    scored.sort(key=lambda x: x[0], reverse=True)
    shortlist = scored[:140]
    if not shortlist:
        return merged_seed[:top_n] or heuristic[:top_n]

    candidates_text = "\n".join(f"- {u} | {t[:120]}" for _, u, t in shortlist)
    filters_text = "; ".join(filters[:30])
    max_return = max(4, min(top_n, DISCOVERY_AI_MAX_RETURN))
    system_prompt = (
        "Select category/listing URLs for industrial equipment vendor parsing. "
        f"Return only absolute URLs, one per line, max {max_return}. No comments."
    )
    user_prompt = (
        f"Domain: {domain}\n"
        f"Homepage: {url}\n"
        f"Target products: {filters_text}\n\n"
        "Choose the most relevant category/list pages from this list:\n"
        f"{candidates_text}"
    )

    try:
        ai_result = complete_text(system_prompt=system_prompt, user_prompt=user_prompt, complexity="default")
        ai_urls = _extract_urls_from_ai_output(ai_result.text, base_url=url, domain=domain)
    except AIClientError:
        ai_urls = []
    except Exception:
        ai_urls = []

    merged: list[str] = []
    seen: set[str] = set()
    for u in ai_urls + merged_seed + heuristic:
        if normalize_domain(u) != domain:
            continue
        if u in seen:
            continue
        seen.add(u)
        merged.append(u)
        if len(merged) >= top_n:
            break
    if _is_discovery_enough(merged, filters, top_n):
        return merged[:top_n]

    claw = _discover_candidate_urls_with_openclaw(url, domain, filters, top_n=max(top_n, 8))
    if claw:
        final_ranked = _rank_candidate_urls([*claw, *merged, *merged_seed], filters, limit=max(24, top_n * 3))
        return final_ranked[:top_n]
    return merged[:top_n] or merged_seed[:top_n] or heuristic[:top_n]


def _extract_urls_from_openclaw_output(payload, base_url: str, domain: str) -> list[str]:
    urls: list[str] = []

    def _collect(value):
        if isinstance(value, str):
            candidate = value.strip()
            if candidate.startswith("http://") or candidate.startswith("https://"):
                urls.append(candidate)
            elif candidate.startswith("/"):
                urls.append(urljoin(base_url, candidate))
            return
        if isinstance(value, dict):
            for key in ("url", "link", "href"):
                raw = value.get(key)
                if isinstance(raw, str):
                    _collect(raw)
            return
        if isinstance(value, list):
            for item in value:
                _collect(item)

    if isinstance(payload, dict):
        for key in ("urls", "items", "categories", "results", "data"):
            if key in payload:
                _collect(payload.get(key))
    else:
        _collect(payload)

    out: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        u = normalize_url(raw)
        if not u:
            continue
        if normalize_domain(u) != domain:
            continue
        if _is_homepage_url(u):
            continue
        if _is_non_category_path(urlparse(u).path or ""):
            continue
        if u in seen:
            continue
        seen.add(u)
        out.append(u)
    return out


def _discover_candidate_urls_with_openclaw(url: str, domain: str, filters: list[str], *, top_n: int = 8) -> list[str]:
    settings = get_settings()
    endpoint = (settings.parser_openclaw_endpoint or "").strip()
    if not settings.parser_openclaw_enabled or not endpoint:
        return []

    payload = {
        "url": url,
        "domain": domain,
        "filters": filters[:120],
        "top_n": max(8, min(top_n, MAX_ANALYSIS_CATEGORIES)),
        "mode": "category_discovery",
    }
    headers = {"Content-Type": "application/json"}
    if settings.parser_openclaw_api_key:
        headers["Authorization"] = f"Bearer {settings.parser_openclaw_api_key}"

    try:
        resp = requests.post(endpoint, json=payload, headers=headers, timeout=settings.parser_openclaw_timeout_sec)
        resp.raise_for_status()
        try:
            data = resp.json()
        except Exception:
            data = resp.text
    except Exception:
        return []

    urls = _extract_urls_from_openclaw_output(data, base_url=url, domain=domain)
    if not urls and isinstance(data, str):
        urls = _extract_urls_from_ai_output(data, base_url=url, domain=domain)
    ranked = _rank_candidate_urls(urls, filters, limit=max(8, top_n))
    return ranked[:top_n]


def _should_retry_with_ai(site: ParserSite) -> bool:
    if not site.is_active:
        return False
    if site.parser_kind == "custom_script":
        return False
    if site.status != "error":
        return False
    return int(site.fail_runs or 0) >= AI_REGEN_FAIL_THRESHOLD


def _extract_pdf_text(url: str) -> str:
    try:
        raw = requests.get(url, timeout=40, headers={"User-Agent": UA}).content
    except Exception:
        return ""
    if not raw:
        return ""

    try:
        from pypdf import PdfReader
    except Exception:
        return ""

    try:
        reader = PdfReader(io.BytesIO(raw))
    except Exception:
        return ""

    parts: list[str] = []
    for page in reader.pages:
        try:
            chunk = page.extract_text() or ""
        except Exception:
            chunk = ""
        if chunk:
            parts.append(chunk)
    return "\n".join(parts).strip()


def _is_probably_company_line(line: str) -> bool:
    low = (line or "").lower()
    if len(low) < 3 or len(low) > 220:
        return False
    if not re.search(r"[a-zа-яё]", low, flags=re.I):
        return False
    if re.fullmatch(r"[\d\W_]+", low, flags=re.I):
        return False
    skip = ("стр.", "страница", "page ", "www.", "http://", "https://", "@")
    if any(s in low for s in skip):
        return False
    return True


def _parse_pdf_rows(url: str, filters: list[str], limit: int = MAX_PARSE_ROWS) -> list[dict]:
    text = _extract_pdf_text(url)
    if not text:
        return []

    lines = [re.sub(r"\s+", " ", x).strip() for x in text.splitlines()]
    lines = [x for x in lines if x]

    seen: set[str] = set()
    scored: list[tuple[int, str, str]] = []
    for line in lines:
        if not _is_probably_company_line(line):
            continue
        key = line.lower()
        if key in seen:
            continue
        seen.add(key)
        score = _score_relevance(line, filters)
        inn_match = re.search(r"\b\d{10,12}\b", line)
        inn = inn_match.group(0) if inn_match else "—"
        if inn_match:
            score += 1
        scored.append((score, line, inn))

    scored.sort(key=lambda x: x[0], reverse=True)
    selected = [item for item in scored if item[0] > 0] or scored

    out: list[dict] = []
    for idx, (_, line, inn) in enumerate(selected[:limit], start=1):
        out.append(
            {
                "n": idx,
                "cat": "PDF document",
                "name": line,
                "inn": inn,
                "rev": "—",
                "site": url,
            }
        )
    return out


def _generic_rows(url: str, domain: str, limit: int = 12) -> list[dict]:
    try:
        html = _fetch_html_page(url)
    except Exception:
        return []

    title = "Не определена"
    m = re.search(r"<title>(.*?)</title>", html, flags=re.I | re.S)
    if m:
        title = _clean_html_text(m.group(1))[:120] or "Не определена"

    rows = []
    seen = set()
    for href, text_html in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html, flags=re.I | re.S):
        name = _clean_html_text(text_html)
        if len(name) < 3:
            continue

        key = name.lower()
        if key in seen:
            continue
        seen.add(key)

        site = urljoin(url, href.strip())
        if not site.startswith("http"):
            site = f"https://{domain}"

        rows.append(
            {
                "n": len(rows) + 1,
                "cat": title,
                "name": name,
                "inn": "—",
                "rev": "—",
                "site": site,
            }
        )
        if len(rows) >= limit:
            break
    return rows


def _execute_script_on_urls(script_code: str, urls: list[str], domain: str) -> tuple[list[dict], str | None]:
    rows: list[dict] = []
    last_error: str | None = None
    for u in urls:
        try:
            rows.extend(execute_parser_script(script_code, u, domain))
        except Exception as exc:
            last_error = str(exc)
    return rows, last_error


def _postprocess_rows(rows: list[dict], filters: list[str], direct_category_input: bool, limit: int = MAX_PARSE_ROWS) -> list[dict]:
    dedup: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue

        cat = _truncate(row.get("cat") or "Не определена", MAX_CATEGORY_LEN, "Не определена")
        name = _truncate(row.get("name"), MAX_NAME_LEN, "")
        if len(name) < 2:
            continue

        inn = _truncate(row.get("inn"), MAX_INN_LEN, "—")
        rev = _truncate(row.get("rev"), MAX_REVENUE_LEN, "—")
        site = _truncate(row.get("site"), MAX_SITE_LEN, "—")

        key = (name.lower(), site.lower())
        if key in seen:
            continue
        seen.add(key)
        dedup.append({"cat": cat, "name": name, "inn": inn, "rev": rev, "site": site})

    scored = []
    for item in dedup:
        score = _score_relevance(f"{item['cat']} {item['name']} {item['site']}", filters)
        scored.append((score, item))
    scored.sort(key=lambda x: x[0], reverse=True)

    selected: list[dict]
    if direct_category_input:
        selected = [r for _, r in scored]
    else:
        relevant = [r for s, r in scored if s > 0]
        selected = relevant if relevant else [r for _, r in scored]

    out: list[dict] = []
    for i, item in enumerate(selected[:limit], start=1):
        out.append(
            {
                "n": i,
                "cat": item["cat"],
                "name": item["name"],
                "inn": item["inn"],
                "rev": item["rev"],
                "site": item["site"],
            }
        )
    return out

def _build_sheet_values(rows: list[ParseResultRow]) -> list[list[str]]:
    values: list[list[str]] = []
    for r in rows:
        values.append(
            [
                str(r.row_no),
                r.category or "—",
                r.company_name or "—",
                r.inn or "—",
                r.revenue or "—",
                r.site or "—",
            ]
        )
    return values


def _commit_with_retry(db: Session, attempts: int = 2) -> None:
    last_exc: Exception | None = None
    for _ in range(max(1, attempts)):
        try:
            db.commit()
            return
        except OperationalError as exc:
            last_exc = exc
            db.rollback()
    if last_exc:
        raise last_exc


def _export_task_rows_to_sheet(db: Session, task_id: str) -> dict:
    settings = get_settings()
    if not settings.gsheet_enabled:
        return {"status": "disabled", "appended": 0, "skipped": 0}

    all_rows = db.query(ParseResultRow).filter(ParseResultRow.task_id == task_id).order_by(ParseResultRow.row_no.asc()).all()
    rows = [r for r in all_rows if (r.row_kind or "lead") != "category"]
    if not rows:
        return {"status": "empty", "appended": 0, "skipped": 0}

    existing = db.query(ParseSheetExport).filter(
        ParseSheetExport.task_id == task_id,
        ParseSheetExport.target == "google_sheets",
    ).all()
    exported_n = {x.row_no for x in existing}
    pending = [r for r in rows if r.row_no not in exported_n]
    skipped = len(rows) - len(pending)

    if not pending:
        return {"status": "already_exported", "appended": 0, "skipped": skipped}

    values = _build_sheet_values(pending)
    export_result = append_rows_to_gsheet(values)
    appended = int(export_result.get("appended", 0))
    dedup_skipped = int(export_result.get("skipped", 0))
    now = datetime.utcnow()

    processed_idx = set(export_result.get("appended_indices", [])) | set(export_result.get("skipped_indices", []))
    for idx, r in enumerate(pending):
        if idx not in processed_idx:
            continue
        db.add(ParseSheetExport(task_id=task_id, row_no=r.row_no, target="google_sheets", exported_at=now))
    _commit_with_retry(db, attempts=2)

    return {"status": "ok", "appended": appended, "skipped": skipped + dedup_skipped}


@router.post("/run", response_model=TaskOut)
def run_parse(data: ParseRunIn, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    run_url = normalize_url(data.url)
    if not run_url:
        raise HTTPException(status_code=400, detail="URL is empty")
    domain = normalize_domain(run_url)
    source = domain or run_url
    is_pdf_source = _is_pdf_url(run_url)
    selected_filters = [str(x or "").strip() for x in (data.filters or []) if str(x or "").strip()]
    filters = selected_filters or get_magnapak_news_filters()
    direct_category_input = _is_probably_category_url(run_url) and not is_pdf_source
    existing_site = db.query(ParserSite).filter(ParserSite.domain == source).first()
    is_new_domain = existing_site is None
    parsed_run_url = urlparse(run_url)
    is_fabricators_home = source == "fabricators.ru" and (parsed_run_url.path or "").strip("/") in {"", "index.html"}
    analysis_mode = (
        not is_pdf_source
        and not direct_category_input
        and _is_homepage_url(run_url)
    )

    if analysis_mode and is_fabricators_home:
        discovered_fabricators = _discover_fabricators_category_urls(
            run_url,
            filters,
            limit=MAX_ANALYSIS_CATEGORIES,
        )
        discovered_urls = _discover_candidate_urls_with_ai(
            run_url,
            source,
            filters,
            top_n=MAX_ANALYSIS_CATEGORIES,
            prefer_ai=True,
        )
        candidate_urls = _unique_urls([*discovered_fabricators, *discovered_urls])
    elif analysis_mode and source.endswith("wiki-prom.ru"):
        discovered_wiki_prom = _discover_wiki_prom_category_urls(
            run_url,
            filters,
            limit=MAX_ANALYSIS_CATEGORIES,
        )
        discovered_urls = _discover_candidate_urls_with_ai(
            run_url,
            source,
            filters,
            top_n=MAX_ANALYSIS_CATEGORIES,
            prefer_ai=True,
        )
        candidate_urls = _unique_urls([*discovered_wiki_prom, *discovered_urls])
    elif analysis_mode:
        candidate_urls = _discover_candidate_urls_with_ai(
            run_url,
            source,
            filters,
            top_n=MAX_ANALYSIS_CATEGORIES,
            prefer_ai=True,
        )
    elif is_pdf_source or source.endswith("wiki-prom.ru") or direct_category_input:
        candidate_urls = [run_url]
    elif is_fabricators_home:
        discovered_fabricators = _discover_fabricators_category_urls(run_url, filters, limit=6)
        discovered_urls = _discover_candidate_urls_with_ai(
            run_url,
            source,
            filters,
            top_n=6,
            prefer_ai=True,
        )
        candidate_urls = _unique_urls([*discovered_fabricators, *discovered_urls])
    else:
        candidate_urls = _discover_candidate_urls_with_ai(
            run_url,
            source,
            filters,
            top_n=4,
            prefer_ai=True,
        )

    if analysis_mode:
        candidate_urls = _filter_category_candidates(
            run_url,
            source,
            candidate_urls,
            filters,
            limit=MAX_ANALYSIS_CATEGORIES,
        )

    parse_urls = _expand_urls_with_pagination(candidate_urls, source, max_total=MAX_PAGINATION_URLS) if not analysis_mode else candidate_urls
    if not parse_urls:
        parse_urls = candidate_urls or [run_url]

    task = Task(
        id=f"t_{int(__import__('time').time() * 1000)}_{random.randint(100, 999)}",
        date_label=now_label(),
        type="Парсинг",
        source=source,
        method=("analysis" if analysis_mode else "auto"),
        status="run",
        tokens="—",
        cost="—",
        user_label=f"{current.name.split(' ')[0]} {current.name.split(' ')[1][0]}." if len(current.name.split(' ')) > 1 else current.name,
        owner_login=current.login,
    )
    db.add(task)
    try:
        db.flush()
    except OperationalError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=f"Database is temporarily unavailable: {exc}")

    parser_site = existing_site or get_or_create_parser_site(db, source, created_by_login=current.login)
    rows: list[dict] = []
    row_kind = "lead"
    script_error: str | None = None
    parser_success = False
    should_mark_parser_run = True

    if analysis_mode:
        row_kind = "category"
        should_mark_parser_run = False
        rows = _build_category_suggestion_rows(run_url, source, parse_urls, limit=MAX_ANALYSIS_CATEGORIES)
        parser_success = bool(rows)

        if is_new_domain:
            ai_script, ai_note = build_draft_script_with_meta(
                source,
                sample_url=(candidate_urls[0] if candidate_urls else run_url),
                prefer_ai=True,
            )
            parser_site.script_code = ai_script
            parser_site.parser_kind = "ai_draft"
            parser_site.is_active = True
            parser_site.status = "draft"
            parser_site.notes = ai_note

        status_note = "Сайт проанализирован. Выберите категории в результатах задачи."
        parser_site.notes = (parser_site.notes + "\n" if parser_site.notes else "") + status_note
        if not rows:
            parser_site.status = "error"
    elif is_pdf_source:
        rows = _parse_pdf_rows(run_url, filters=filters, limit=MAX_PARSE_ROWS)
        parser_site.parser_kind = "pdf_builtin"
        parser_site.is_active = True
        if rows:
            parser_site.status = "active"
            parser_site.notes = "Built-in PDF parser"
            parser_success = True
        else:
            parser_site.status = "error"
            parser_site.notes = "PDF parser found no text rows"
            script_error = "PDF parser found no text rows"
    elif source.endswith("wiki-prom.ru"):
        try:
            rows = parse_wiki_prom(run_url, filters=filters, limit=MAX_PARSE_ROWS)
            parser_site.parser_kind = "builtin"
            parser_site.status = "active"
            parser_site.is_active = True
            parser_site.notes = "Built-in parser wiki-prom.ru"
            parser_success = bool(rows)
        except Exception as exc:
            script_error = str(exc)
            parser_site.status = "error"
    else:
        if is_new_domain:
            ai_script, ai_note = build_draft_script_with_meta(
                source,
                sample_url=parse_urls[0],
                prefer_ai=True,
            )
            parser_site.script_code = ai_script
            parser_site.parser_kind = "ai_draft"
            parser_site.status = "draft"
            parser_site.is_active = True
            parser_site.notes = ai_note
            rows, script_error = _execute_script_on_urls(ai_script, parse_urls, source)
            if rows:
                parser_success = True
                parser_site.status = "active"
            else:
                parser_site.status = "error"
                if not script_error:
                    script_error = "Parser script returned 0 rows"
        else:
            if parser_site.is_active and (parser_site.script_code or "").strip():
                rows, script_error = _execute_script_on_urls(parser_site.script_code, parse_urls, source)
                if rows:
                    parser_success = True
                    parser_site.status = "active"
                    if parser_site.parser_kind not in {"custom_script", "builtin"}:
                        parser_site.parser_kind = "ai_draft"
                else:
                    parser_site.status = "error"
                    if not script_error:
                        script_error = "Parser script returned 0 rows"

            if not rows and _should_retry_with_ai(parser_site):
                ai_script, ai_note = build_draft_script_with_meta(
                    source,
                    sample_url=parse_urls[0],
                    prefer_ai=True,
                )
                parser_site.script_code = ai_script
                parser_site.parser_kind = "ai_draft"
                parser_site.status = "draft"
                parser_site.notes = ai_note
                rows, ai_error = _execute_script_on_urls(ai_script, parse_urls, source)
                if rows:
                    parser_success = True
                    parser_site.status = "active"
                else:
                    parser_site.status = "error"
                    if ai_error:
                        script_error = ai_error

        if not rows:
            fallback_rows: list[dict] = []
            for idx, u in enumerate(parse_urls):
                fallback_rows.extend(_generic_rows(u, source, limit=120 if idx == 0 else 80))
            rows = fallback_rows
            if rows and not parser_success:
                parser_site.status = "error"

    if row_kind == "lead":
        rows = _postprocess_rows(rows, filters=filters, direct_category_input=direct_category_input, limit=MAX_PARSE_ROWS)

    if should_mark_parser_run:
        mark_parser_run(parser_site, ok=parser_success)
    if script_error:
        parser_site.notes = f"Последняя ошибка: {script_error[:350]}"

    if rows:
        task.status = "done"
        for row in rows:
            db.add(
                ParseResultRow(
                    task_id=task.id,
                    row_no=row["n"],
                    row_kind=(row.get("kind") or row_kind)[:20],
                    category=row["cat"],
                    company_name=row["name"],
                    inn=row["inn"],
                    revenue=row["rev"],
                    site=row["site"],
                )
            )
    else:
        task.status = "err"
        parser_site.notes = (parser_site.notes + "\n" if parser_site.notes else "") + "Результаты не найдены"

    db.add(parser_site)
    db.add(task)
    try:
        _commit_with_retry(db, attempts=2)
    except OperationalError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=f"Database is temporarily unavailable: {exc}")
    db.refresh(task)
    task_out = task_to_out(task)

    if get_settings().gsheet_auto_export:
        try:
            _export_task_rows_to_sheet(db, task.id)
        except Exception:
            db.rollback()

    return task_out


@router.get("/results/{task_id}", response_model=list[ParseResultRowOut])
def parse_results(task_id: str, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if current.role != "Администратор" and task.owner_login != current.login:
        raise HTTPException(status_code=403, detail="Forbidden")

    rows = db.query(ParseResultRow).filter(ParseResultRow.task_id == task_id).order_by(ParseResultRow.row_no.asc()).all()
    return [
        ParseResultRowOut(
            n=r.row_no,
            kind=(r.row_kind or "lead"),
            cat=r.category,
            name=r.company_name,
            inn=r.inn,
            rev=r.revenue,
            site=r.site,
        )
        for r in rows
    ]


@router.post("/export/{task_id}/google-sheet")
def export_to_google_sheet(task_id: str, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if current.role != "Администратор" and task.owner_login != current.login:
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        result = _export_task_rows_to_sheet(db, task_id)
        return {
            "task_id": task_id,
            "status": result["status"],
            "appended": result["appended"],
            "skipped": result["skipped"],
        }
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Google Sheets export failed: {exc}")

