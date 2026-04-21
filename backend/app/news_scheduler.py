from __future__ import annotations

import html
import random
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Iterable
from urllib.parse import urlparse
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

import requests
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.exc import OperationalError

from app.config import get_settings
from app.db import SessionLocal
from app.models import NewsFeedItem, NewsJob, NewsJobRun, NewsSource, Task, User
from app.parser_registry import (
    build_news_draft_script_with_meta,
    execute_news_parser_script,
    get_or_create_news_parser_site,
    mark_parser_run,
    normalize_domain,
    normalize_url,
)
from app.services import now_label

UA = "Mozilla/5.0 (MagnapakNewsBot/1.0)"
DEFAULT_NEWS_IMAGE = "https://images.unsplash.com/photo-1504711434969-e33886168f5c?auto=format&fit=crop&w=1200&q=70"
RSS_MAX_AGE_DAYS = 30

_scheduler: BackgroundScheduler | None = None

STOPWORDS = {
    "для",
    "при",
    "под",
    "над",
    "про",
    "или",
    "и",
    "в",
    "на",
    "по",
    "из",
    "к",
    "с",
    "от",
}
SHORT_KEYWORDS = {"гпа", "гпэс", "дэс", "ктп", "бктп", "агрс", "нку", "азс", "пнг"}


def _norm(text: str) -> str:
    t = (text or "").lower()
    t = re.sub(r"[^a-zа-яё0-9\s]+", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def _interval_minutes(freq: str) -> int:
    f = (freq or "").lower()
    if "15" in f and "мин" in f:
        return 15
    if "30" in f and "мин" in f:
        return 30
    if "3" in f and "час" in f:
        return 180
    if "день" in f or "сутк" in f:
        return 24 * 60
    if "час" in f:
        return 60
    return 60


def _parse_hhmm(value: str) -> tuple[int, int]:
    v = (value or "09:00").strip()
    if ":" not in v:
        return 9, 0
    h, m = v.split(":", 1)
    try:
        hh = min(23, max(0, int(h)))
        mm = min(59, max(0, int(m)))
        return hh, mm
    except ValueError:
        return 9, 0


def _short_user_name(name: str) -> str:
    parts = [x for x in (name or "").split(" ") if x]
    if len(parts) > 1:
        return f"{parts[0]} {parts[1][0]}."
    return name or "Пользователь"


def _strip_html(text: str) -> str:
    if not text:
        return ""
    plain = re.sub(r"<[^>]+>", " ", text)
    plain = html.unescape(plain)
    return re.sub(r"\s+", " ", plain).strip()


def _extract_image_url(node: ET.Element) -> str:
    enclosure = node.find("enclosure")
    if enclosure is not None and enclosure.attrib.get("url"):
        return enclosure.attrib.get("url", "")

    media_ns = "{http://search.yahoo.com/mrss/}"
    for tag in ("content", "thumbnail"):
        media_node = node.find(f"{media_ns}{tag}")
        if media_node is not None and media_node.attrib.get("url"):
            return media_node.attrib.get("url", "")

    raw = ET.tostring(node, encoding="unicode", method="xml")
    img_match = re.search(r"<img[^>]+src=[\"']([^\"']+)[\"']", raw, flags=re.I)
    return img_match.group(1) if img_match else ""


def _extract_first_url(text: str) -> str:
    if not text:
        return ""
    href_match = re.search(r"href=[\"'](https?://[^\"']+)[\"']", text, flags=re.I)
    if href_match:
        return href_match.group(1).strip()
    url_match = re.search(r"(https?://\S+)", text, flags=re.I)
    if url_match:
        return url_match.group(1).strip().rstrip(").,;")
    return ""


def _extract_image_from_text(text: str) -> str:
    if not text:
        return ""
    plain = html.unescape(text)
    img_match = re.search(r"<img[^>]+src=[\"']([^\"']+)[\"']", plain, flags=re.I)
    if img_match:
        return img_match.group(1).strip()
    url_match = re.search(r"(https?://\\S+\\.(?:jpg|jpeg|png|webp|gif)(?:\\?\\S*)?)", plain, flags=re.I)
    if url_match:
        return url_match.group(1).strip()
    return ""


def _extract_source_domain_from_description(text: str) -> str:
    if not text:
        return ""
    plain = html.unescape(text)
    source_match = re.search(r"<font[^>]*>([^<]+)</font>", plain, flags=re.I)
    if source_match:
        candidate = source_match.group(1).strip().lower()
        candidate = candidate.replace("www.", "")
        if "." in candidate and " " not in candidate:
            return candidate
    return ""


def _fallback_image_for_source(source_domain: str) -> str:
    if not source_domain:
        return DEFAULT_NEWS_IMAGE
    return f"https://www.google.com/s2/favicons?domain={source_domain}&sz=256"


def _parse_feed_datetime(value: str) -> datetime | None:
    raw = (value or "").strip()
    if not raw:
        return None
    try:
        parsed = parsedate_to_datetime(raw)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        pass
    try:
        iso = raw.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return None


def _is_recent_feed_item(value: str, now_utc: datetime) -> bool:
    parsed = _parse_feed_datetime(value)
    if not parsed:
        return True
    return parsed >= now_utc - timedelta(days=RSS_MAX_AGE_DAYS)


def _parse_item_published_at(item: dict) -> datetime | None:
    raw_values = [
        item.get("published_at"),
        item.get("published"),
        item.get("pub_date"),
        item.get("pubDate"),
        item.get("date"),
    ]
    for raw in raw_values:
        parsed = _parse_feed_datetime(str(raw or ""))
        if parsed:
            return parsed
    return None


def _extract_rss_items(url: str, limit: int = 15) -> list[dict]:
    resp = requests.get(url, timeout=20, headers={"User-Agent": UA})
    resp.raise_for_status()
    root = ET.fromstring(resp.text)

    out: list[dict] = []
    host = urlparse(url).hostname or url
    now_utc = datetime.now(timezone.utc)

    for item in root.findall(".//item"):
        pub_raw = (item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date") or "").strip()
        if not _is_recent_feed_item(pub_raw, now_utc):
            continue
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc_raw = (item.findtext("description") or "").strip()
        desc = _strip_html(desc_raw)
        image = _extract_image_url(item)
        source_domain = _extract_source_domain_from_description(desc_raw)
        if not link:
            link = _extract_first_url(desc_raw)
        if not image:
            image = _extract_image_from_text(desc_raw)
        source_label = source_domain or host
        if not image:
            image = _fallback_image_for_source(source_label)
        published = _parse_feed_datetime(pub_raw)
        if title:
            out.append(
                {
                    "title": title,
                    "link": link or url,
                    "desc": desc,
                    "source": source_label,
                    "image": image or DEFAULT_NEWS_IMAGE,
                    "published_at": (published.isoformat() if published else ""),
                }
            )
        if len(out) >= limit:
            return out

    for item in root.findall(".//{http://www.w3.org/2005/Atom}entry"):
        pub_raw = (
            item.findtext("{http://www.w3.org/2005/Atom}updated")
            or item.findtext("{http://www.w3.org/2005/Atom}published")
            or ""
        ).strip()
        if not _is_recent_feed_item(pub_raw, now_utc):
            continue
        title = (item.findtext("{http://www.w3.org/2005/Atom}title") or "").strip()
        link = url
        for link_node in item.findall("{http://www.w3.org/2005/Atom}link"):
            rel = (link_node.attrib.get("rel") or "").lower()
            href = (link_node.attrib.get("href") or "").strip()
            if href and rel in {"", "alternate"}:
                link = href
                break

        desc_raw = item.findtext("{http://www.w3.org/2005/Atom}summary") or item.findtext("{http://www.w3.org/2005/Atom}content") or ""
        desc = _strip_html(desc_raw.strip())
        image = _extract_image_url(item)
        if not link:
            link = _extract_first_url(desc_raw)
        if not image:
            image = _extract_image_from_text(desc_raw)
        published = _parse_feed_datetime(pub_raw)
        if title:
            out.append(
                {
                    "title": title,
                    "link": link,
                    "desc": desc,
                    "source": host,
                    "image": image or DEFAULT_NEWS_IMAGE,
                    "published_at": (published.isoformat() if published else ""),
                }
            )
        if len(out) >= limit:
            return out

    return out


def _source_mode(source_type: str) -> str:
    v = (source_type or "").strip().lower()
    if "rss" in v:
        return "rss"
    if "авто" in v or "script" in v or "скрипт" in v or "ai" in v:
        return "auto"
    return "auto"


def _guess_rss_urls(domain: str) -> list[str]:
    d = normalize_domain(domain)
    if not d:
        return []
    return [
        f"https://{d}/rss",
        f"https://{d}/rss.xml",
        f"https://{d}/feed",
        f"https://{d}/news/rss",
        f"https://{d}/feeds/all.rss",
    ]


def _collect_auto_news_items(db, source: NewsSource, limit_per_source: int = 10) -> list[dict]:
    run_url = normalize_url(source.url)
    domain = normalize_domain(run_url)
    if not run_url or not domain:
        return []

    parser_site = get_or_create_news_parser_site(db, domain, created_by_login=source.owner_login)
    rows: list[dict] = []
    script_error = ""

    if parser_site.is_active and (parser_site.script_code or "").strip():
        try:
            rows = execute_news_parser_script(parser_site.script_code, run_url, domain)
            parser_site.status = "active"
            if parser_site.parser_kind not in {"custom_script", "builtin"}:
                parser_site.parser_kind = "news_ai_draft"
        except Exception as exc:
            script_error = str(exc)

    if not rows and parser_site.is_active:
        template_script, _ = build_news_draft_script_with_meta(
            domain,
            sample_url=run_url,
            prefer_ai=False,
        )
        try:
            rows = execute_news_parser_script(template_script, run_url, domain)
            parser_site.script_code = template_script
            parser_site.status = "active"
            parser_site.parser_kind = "news_auto_script"
            parser_site.notes = "News parser recovered by built-in template fallback."
        except Exception as exc:
            if not script_error:
                script_error = str(exc)

    if (
        not rows
        and parser_site.is_active
        and parser_site.parser_kind in {"news_auto_script", "ai_draft", "draft", ""}
    ):
        ai_script, ai_note = build_news_draft_script_with_meta(
            domain,
            sample_url=run_url,
            prefer_ai=True,
        )
        parser_site.script_code = ai_script
        parser_site.status = "draft"
        parser_site.parser_kind = "news_ai_draft"
        parser_site.notes = ai_note
        try:
            rows = execute_news_parser_script(ai_script, run_url, domain)
            parser_site.status = "active"
        except Exception as exc:
            script_error = str(exc)

    if not rows:
        for rss_url in _guess_rss_urls(domain):
            try:
                rows = _extract_rss_items(rss_url, limit=limit_per_source)
                if rows:
                    parser_site.notes = f"Auto parser fallback to discovered RSS endpoint: {rss_url}"
                    parser_site.status = "active"
                    parser_site.parser_kind = "news_auto_script"
                    break
            except Exception:
                continue

    if not rows:
        note = "Auto parser returned no rows."
        if script_error:
            note += f" Last error: {script_error[:350]}"
        parser_site.notes = (parser_site.notes + "\n" if parser_site.notes else "") + note
    elif script_error:
        parser_site.notes = (parser_site.notes + "\n" if parser_site.notes else "") + f"Last error: {script_error[:350]}"

    mark_parser_run(parser_site, ok=bool(rows))
    db.add(parser_site)

    for row in rows:
        row["source_type_label"] = "Авто (скрипт + ИИ)"
    return rows[:limit_per_source]


def _collect_news(db, sources: Iterable[NewsSource], limit_per_source: int = 10) -> list[dict]:
    result: list[dict] = []
    for source in sources:
        mode = _source_mode(source.source_type)
        run_url = normalize_url(source.url)
        try:
            if mode == "rss":
                rows = _extract_rss_items(run_url, limit=limit_per_source)
                for row in rows:
                    row["source_type_label"] = "RSS"
                result.extend(rows)
            else:
                result.extend(_collect_auto_news_items(db, source, limit_per_source=limit_per_source))
        except Exception:
            db.rollback()
            continue
    return result


def _build_filter_clauses(filters: list[str]) -> list[tuple[str, list[str], int]]:
    clauses: list[tuple[str, list[str], int]] = []
    for raw in filters:
        phrase = _norm(raw)
        if not phrase:
            continue

        words = []
        for token in phrase.split():
            if token in STOPWORDS:
                continue
            if len(token) >= 4 or token in SHORT_KEYWORDS:
                words.append(token)

        dedup_words = list(dict.fromkeys(words))
        min_hits = 1 if len(dedup_words) <= 2 else 2
        clauses.append((phrase, dedup_words, min_hits))
    return clauses


def _apply_filters(items: list[dict], filters: list[str]) -> list[dict]:
    clauses = _build_filter_clauses(filters)
    if not clauses:
        return items

    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        hay = _norm(f"{item.get('title', '')} {item.get('desc', '')}")
        matched = False

        for phrase, words, min_hits in clauses:
            if phrase and phrase in hay:
                matched = True
                break
            if not words:
                continue
            hits = sum(1 for token in words if token in hay)
            if hits >= min_hits:
                matched = True
                break

        if not matched:
            continue

        key = ((item.get("title") or "").strip(), (item.get("link") or "").strip())
        if key in seen:
            continue
        seen.add(key)
        out.append(item)

    return out


def _build_summary(items: list[dict], summary_time: str) -> tuple[str, str]:
    if not items:
        return (
            f"Сводка новостей {summary_time}",
            "По текущим источникам релевантных новостей не найдено.",
        )
    top = items[:8]
    lines = [f"• {x['title']} ({x.get('source', 'источник')})" for x in top]
    return (
        f"Сводка новостей {summary_time}",
        "\n".join(lines),
    )


def _is_duplicate_feed_item(db, title: str, source: str) -> bool:
    since = datetime.utcnow() - timedelta(days=14)
    try:
        return db.query(NewsFeedItem.id).filter(
            NewsFeedItem.title == title,
            NewsFeedItem.source == source,
            NewsFeedItem.created_at >= since,
        ).first() is not None
    except OperationalError:
        db.rollback()
        return False


def _append_feed_news_items(db, items: list[dict]) -> int:
    appended = 0

    for item in items[:10]:
        title = (item.get("title") or "").strip()
        source_label = str(item.get("source_type_label") or "RSS").strip()
        source = f"{item.get('source', 'Источник')} · {source_label}"
        link = (item.get("link") or "").strip()
        desc = (item.get("desc") or "").strip()
        published_at = _parse_item_published_at(item)

        if not title:
            continue
        if _is_duplicate_feed_item(db, title, source):
            continue

        db.add(
            NewsFeedItem(
                title=title[:255],
                text=desc[:650],
                source=source[:120],
                image=(item.get("image") or DEFAULT_NEWS_IMAGE)[:500],
                link=link[:1000],
                published_at=published_at,
            )
        )
        appended += 1

    return appended


def _is_due(job: NewsJob, now_local: datetime, tz: ZoneInfo) -> bool:
    last_run = max((run.run_at for run in job.runs), default=None)
    hh, mm = _parse_hhmm(job.summary_time or "09:00")
    anchor = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
    freq_text = (job.frequency or "").lower()
    is_daily = ("день" in freq_text) or ("сутк" in freq_text)

    # Daily mode should run once per calendar day at configured HH:MM in local timezone.
    if is_daily:
        if now_local < anchor:
            return False
        if last_run is None:
            return True
        if last_run.tzinfo is None:
            last_run = last_run.replace(tzinfo=timezone.utc)
        last_local = last_run.astimezone(tz)
        return last_local.date() < now_local.date()

    if last_run is None:
        return now_local >= anchor

    interval = _interval_minutes(job.frequency)
    if last_run.tzinfo is None:
        last_run = last_run.replace(tzinfo=timezone.utc)

    now_utc = datetime.now(timezone.utc)
    elapsed_minutes = (now_utc - last_run.astimezone(timezone.utc)).total_seconds() / 60.0
    return elapsed_minutes >= interval


def run_news_job_once(db, job: NewsJob, reason: str = "scheduler") -> dict:
    owner = db.query(User).filter(User.login == job.owner_login).first()
    if not owner:
        return {"status": "skip", "items": 0}

    sources = db.query(NewsSource).filter(NewsSource.owner_login == job.owner_login).order_by(NewsSource.created_at.desc()).all()
    items = _collect_news(db, sources)
    filters = [x for x in (job.filters_text or "").split("\n") if x.strip()]
    filtered = _apply_filters(items, filters)
    effective = filtered if filters else items[:5]

    try:
        appended = _append_feed_news_items(db, effective)
        summary_title, _ = _build_summary(effective, job.summary_time or "09:00")

        db.add(
            Task(
                id=f"t_{int(__import__('time').time() * 1000)}_{random.randint(100, 999)}",
                date_label=now_label(),
                type="Новости",
                source=f"Сводка ({job.summary_time or '09:00'})",
                method=job.mode or "auto",
                status="done",
                tokens="—",
                cost="—",
                user_label=_short_user_name(owner.name),
                owner_login=owner.login,
            )
        )

        db.add(
            NewsJobRun(
                job_id=job.id,
                status="ok",
                items_count=appended,
                summary_title=summary_title,
                run_at=datetime.utcnow(),
            )
        )
        db.commit()
    except OperationalError as exc:
        db.rollback()
        return {"status": "err", "items": 0, "reason": reason, "detail": f"Database error: {exc}"}
    except Exception as exc:
        db.rollback()
        return {"status": "err", "items": 0, "reason": reason, "detail": str(exc)}

    return {
        "status": "ok",
        "items": appended,
        "reason": reason,
        "matched": len(filtered),
        "fetched": len(items),
        "detail": (
            f"Fetched {len(items)}, matched {len(filtered)}, appended {appended}."
            if filters
            else f"Fetched {len(items)}, appended {appended}."
        ),
    }


def scheduler_tick() -> None:
    settings = get_settings()
    if not settings.news_scheduler_enabled:
        return

    tz = ZoneInfo(settings.news_scheduler_timezone)
    now_local = datetime.now(tz)

    db = SessionLocal()
    try:
        jobs = db.query(NewsJob).order_by(NewsJob.created_at.asc()).all()
        for job in jobs:
            try:
                if _is_due(job, now_local, tz):
                    run_news_job_once(db, job, reason="scheduler")
            except Exception:
                db.add(
                    NewsJobRun(
                        job_id=job.id,
                        status="err",
                        items_count=0,
                        summary_title="Ошибка автозапуска сводки",
                        run_at=datetime.utcnow(),
                    )
                )
                db.commit()
    finally:
        db.close()


def start_news_scheduler() -> None:
    global _scheduler
    settings = get_settings()
    if not settings.news_scheduler_enabled:
        return
    if _scheduler and _scheduler.running:
        return

    _scheduler = BackgroundScheduler(timezone=settings.news_scheduler_timezone)
    _scheduler.add_job(scheduler_tick, "interval", minutes=1, id="news_tick", replace_existing=True)
    _scheduler.start()


def stop_news_scheduler() -> None:
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
    _scheduler = None
