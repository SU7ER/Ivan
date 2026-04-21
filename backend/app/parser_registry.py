from __future__ import annotations

import html
import builtins
import re
from datetime import datetime
from urllib.parse import urljoin, urlparse

from sqlalchemy.orm import Session

from app.ai_client import AIClientError, complete_text, is_openai_configured
from app.browser_fetch import fetch_html_with_fallback
from app.config import get_settings
from app.models import ParserSite

UA = "Mozilla/5.0 (MagnapakParser/1.0)"
NEWS_PARSER_PREFIX = "news::"

SAFE_BUILTINS = {
    "len": len,
    "range": range,
    "enumerate": enumerate,
    "str": str,
    "int": int,
    "float": float,
    "bool": bool,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "min": min,
    "max": max,
    "sum": sum,
    "any": any,
    "all": all,
    "abs": abs,
    "sorted": sorted,
    "Exception": Exception,
}

ALLOWED_IMPORT_ROOTS = {"re", "html", "json", "math", "urllib"}


def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = (name or "").split(".", 1)[0].lower()
    if root in ALLOWED_IMPORT_ROOTS:
        return builtins.__import__(name, globals, locals, fromlist, level)
    raise ImportError(f"Import '{name}' is not allowed in parser sandbox")


SAFE_BUILTINS["__import__"] = _safe_import


def normalize_url(url_or_domain: str) -> str:
    raw = (url_or_domain or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = f"https://{raw.lstrip('/')}"
    return raw


def normalize_domain(url_or_domain: str) -> str:
    raw = normalize_url(url_or_domain).lower()
    if not raw:
        return ""
    parsed = urlparse(raw)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def to_news_parser_domain(domain: str) -> str:
    d = normalize_domain(domain)
    return f"{NEWS_PARSER_PREFIX}{d}" if d else ""


def is_news_parser_domain(value: str) -> bool:
    return (value or "").startswith(NEWS_PARSER_PREFIX)


def _template_script(domain: str) -> str:
    return f'''# Auto-generated parser draft for {domain}
# Function parse(url, html, domain) must return list[dict] with keys:
# cat, name, inn, rev, site

import re


def _clean_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = re.sub(r"\\s+", " ", value).strip()
    return value


def parse(url: str, html: str, domain: str):
    rows = []
    seen = set()

    title_match = re.search(r"<title[^>]*>(.*?)</title>", html, flags=re.I | re.S)
    category = _clean_text(title_match.group(1))[:120] if title_match else "Не определена"

    for href, text in re.findall(r"<a[^>]+href=[\\"\\']([^\\"\\']+)[\\"\\'][^>]*>(.*?)</a>", html, flags=re.I | re.S):
        name = _clean_text(text)
        if len(name) < 3:
            continue

        key = name.lower()
        if key in seen:
            continue
        seen.add(key)

        site = (href or "").strip()
        if site.startswith("/"):
            site = urljoin(url, site)
        if site.startswith("//"):
            site = "https:" + site

        rows.append({{
            "cat": category,
            "name": name,
            "inn": "—",
            "rev": "—",
            "site": site or "—",
        }})
        if len(rows) >= 25:
            break
    return rows
'''


def _template_news_script(domain: str) -> str:
    return f'''# Auto-generated news parser draft for {domain}
# Function parse_news(url, html, domain) must return list[dict] with keys:
# title, link, desc, image, source

import re

SKIP_TITLES = {{
    "читать", "читать далее", "подробнее", "далее", "комментарии", "видео", "фото", "share",
}}


def _clean_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = html.unescape(value)
    return re.sub(r"\\s+", " ", value).strip()


def _is_valid_title(title: str) -> bool:
    t = (title or "").strip()
    if len(t) < 20:
        return False
    low = t.lower()
    if low in SKIP_TITLES:
        return False
    return True


def parse_news(url: str, html: str, domain: str):
    out = []
    seen = set()

    article_blocks = re.findall(r"<article\\b[\\s\\S]{{0,7000}}?</article>", html, flags=re.I)
    for block in article_blocks:
        href_match = re.search(r"<a[^>]+href=[\\"\\']([^\\"\\']+)[\\"\\']", block, flags=re.I)
        title_match = re.search(r"<h[1-4][^>]*>([\\s\\S]*?)</h[1-4]>", block, flags=re.I)
        desc_match = re.search(r"<p[^>]*>([\\s\\S]*?)</p>", block, flags=re.I)
        if not href_match:
            continue

        link = href_match.group(1).strip()
        if link.startswith("//"):
            link = "https:" + link
        elif link.startswith("/"):
            link = urljoin(url, link)

        title = _clean_text(title_match.group(1) if title_match else "")
        if not title:
            anchor_match = re.search(r"<a[^>]*>([\\s\\S]{{10,350}}?)</a>", block, flags=re.I)
            title = _clean_text(anchor_match.group(1) if anchor_match else "")

        if not _is_valid_title(title):
            continue

        key = (title.lower(), link.lower())
        if key in seen:
            continue
        seen.add(key)

        desc = _clean_text(desc_match.group(1) if desc_match else "")[:650]
        image_match = re.search(r"<img[^>]+src=[\\"\\']([^\\"\\']+)[\\"\\']", block, flags=re.I)
        image = image_match.group(1).strip() if image_match else ""
        if image.startswith("//"):
            image = "https:" + image
        elif image.startswith("/"):
            image = urljoin(url, image)

        out.append({{
            "title": title[:255],
            "link": link[:1000],
            "desc": desc,
            "image": image[:500],
            "source": domain,
        }})
        if len(out) >= 30:
            return out

    if out:
        return out

    for href, text in re.findall(r"<a[^>]+href=[\\"\\']([^\\"\\']+)[\\"\\'][^>]*>([\\s\\S]{{10,350}}?)</a>", html, flags=re.I):
        title = _clean_text(text)
        if not _is_valid_title(title):
            continue

        link = (href or "").strip()
        if link.startswith("//"):
            link = "https:" + link
        elif link.startswith("/"):
            link = urljoin(url, link)

        key = (title.lower(), link.lower())
        if key in seen:
            continue
        seen.add(key)

        out.append({{
            "title": title[:255],
            "link": link[:1000],
            "desc": "",
            "image": "",
            "source": domain,
        }})
        if len(out) >= 30:
            break

    return out
'''


def _safe_exec_entrypoint(
    script_code: str,
    *,
    entrypoint: str,
    url: str,
    html_text: str,
    domain: str,
) -> list[dict]:
    sandbox = {
        "__builtins__": SAFE_BUILTINS,
        "re": re,
        "html": html,
        "urljoin": urljoin,
    }
    exec(script_code, sandbox, sandbox)
    fn = sandbox.get(entrypoint)
    if not callable(fn):
        raise ValueError(f"Script does not contain callable {entrypoint}(...)")
    rows = fn(url=url, html=html_text, domain=domain)
    if not isinstance(rows, list):
        raise ValueError(f"{entrypoint}(...) must return list")
    return rows


def _normalize_script_rows(rows: list[dict], default_domain: str, base_url: str) -> list[dict]:
    out: list[dict] = []
    for i, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            continue
        site = str(row.get("site") or "—").strip() or "—"
        if site.startswith("/"):
            site = urljoin(base_url, site)
        elif site.startswith("//"):
            site = f"https:{site}"
        out.append(
            {
                "n": i,
                "cat": str(row.get("cat") or "Не определена"),
                "name": str(row.get("name") or "Без названия"),
                "inn": str(row.get("inn") or "—"),
                "rev": str(row.get("rev") or "—"),
                "site": site,
            }
        )
    return out


def _normalize_news_rows(rows: list[dict], default_domain: str, base_url: str) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue

        title = re.sub(r"\s+", " ", str(row.get("title") or "")).strip()[:255]
        if len(title) < 10:
            continue

        link = str(row.get("link") or "").strip()
        if link.startswith("/"):
            link = urljoin(base_url, link)
        elif link.startswith("//"):
            link = f"https:{link}"

        desc = re.sub(r"\s+", " ", str(row.get("desc") or "")).strip()[:650]
        source = re.sub(r"\s+", " ", str(row.get("source") or default_domain)).strip()[:120] or default_domain
        image = str(row.get("image") or "").strip()
        if image.startswith("/"):
            image = urljoin(base_url, image)
        elif image.startswith("//"):
            image = f"https:{image}"
        image = image[:500]

        key = (title.lower(), link.lower())
        if key in seen:
            continue
        seen.add(key)

        out.append(
            {
                "title": title,
                "link": link,
                "desc": desc,
                "source": source,
                "image": image,
                "published_at": str(row.get("published_at") or row.get("published") or row.get("date") or row.get("pub_date") or row.get("pubDate") or "").strip(),
            }
        )
    return out


def _fetch_html(url: str) -> tuple[str, str]:
    resolved = normalize_url(url)
    if not resolved:
        raise ValueError("URL is empty")
    settings = get_settings()
    html_text, _ = fetch_html_with_fallback(
        resolved,
        request_timeout_sec=25,
        browser_enabled=settings.parser_browser_enabled,
        browser_timeout_sec=settings.parser_browser_timeout_sec,
        user_agent=UA,
        try_browser_when_shell=True,
    )
    return resolved, html_text


def execute_parser_script(script_code: str, url: str, domain: str) -> list[dict]:
    resolved_url, html_text = _fetch_html(url)
    rows = _safe_exec_entrypoint(
        script_code,
        entrypoint="parse",
        url=resolved_url,
        html_text=html_text,
        domain=domain,
    )
    return _normalize_script_rows(rows, default_domain=domain, base_url=resolved_url)


def execute_news_parser_script(script_code: str, url: str, domain: str) -> list[dict]:
    resolved_url, html_text = _fetch_html(url)
    rows = _safe_exec_entrypoint(
        script_code,
        entrypoint="parse_news",
        url=resolved_url,
        html_text=html_text,
        domain=domain,
    )
    return _normalize_news_rows(rows, default_domain=domain, base_url=resolved_url)


def _extract_code(text: str) -> str:
    match = re.search(r"```(?:python)?\s*(.*?)```", text, flags=re.I | re.S)
    if match:
        return match.group(1).strip()
    return text.strip()


def _fetch_html_sample(domain: str, sample_url: str | None = None) -> tuple[str, str]:
    target_url = normalize_url(sample_url or f"https://{domain}/")
    settings = get_settings()
    html_sample, _ = fetch_html_with_fallback(
        target_url,
        request_timeout_sec=25,
        browser_enabled=settings.parser_browser_enabled,
        browser_timeout_sec=settings.parser_browser_timeout_sec,
        user_agent=UA,
        try_browser_when_shell=True,
    )
    if len(html_sample) > 120_000:
        html_sample = html_sample[:120_000]
    return target_url, html_sample


def _build_ai_prompt_for_parser(domain: str, sample_url: str, html_sample: str) -> tuple[str, str]:
    system_prompt = (
        "You are a senior Python developer. Return only Python code, no markdown. "
        "Write function parse(url, html, domain) -> list[dict] with keys: cat, name, inn, rev, site. "
        "No imports. You can use re, html, urljoin and built-in Python types. "
        "The parser must be resilient to missing fields, deduplicate by name, and limit to 25 rows."
    )
    user_prompt = (
        f"Domain: {domain}\n"
        f"Sample URL: {sample_url}\n\n"
        "HTML sample:\n"
        "-----BEGIN HTML-----\n"
        f"{html_sample}\n"
        "-----END HTML-----\n\n"
        "Return only valid Python code with parse(url, html, domain)."
    )
    return system_prompt, user_prompt


def _build_ai_prompt_for_news(domain: str, sample_url: str, html_sample: str) -> tuple[str, str]:
    system_prompt = (
        "You are a senior Python developer. Return only Python code, no markdown. "
        "Write function parse_news(url, html, domain) -> list[dict] with keys: title, link, desc, image, source. "
        "No imports. You can use re, html, urljoin and built-in Python types. "
        "Extract real news headlines (not menu links), deduplicate by (title, link), limit to 30 rows."
    )
    user_prompt = (
        f"Domain: {domain}\n"
        f"Sample URL: {sample_url}\n\n"
        "HTML sample:\n"
        "-----BEGIN HTML-----\n"
        f"{html_sample}\n"
        "-----END HTML-----\n\n"
        "Return only valid Python code with parse_news(url, html, domain)."
    )
    return system_prompt, user_prompt


def build_draft_script_with_meta(
    domain: str,
    *,
    sample_url: str | None = None,
    prefer_ai: bool = False,
) -> tuple[str, str]:
    if not prefer_ai:
        return _template_script(domain), "Draft parser created from built-in template."

    if not is_openai_configured():
        return _template_script(domain), "OPENAI_API_KEY is not configured, built-in template used."

    try:
        resolved_url, html_sample = _fetch_html_sample(domain, sample_url=sample_url)
        system_prompt, user_prompt = _build_ai_prompt_for_parser(domain, resolved_url, html_sample)
        result = complete_text(system_prompt=system_prompt, user_prompt=user_prompt, complexity="complex")
        script = _extract_code(result.text)
        if not script:
            raise AIClientError("empty model output")
        _safe_exec_entrypoint(
            script,
            entrypoint="parse",
            url=resolved_url,
            html_text=html_sample,
            domain=domain,
        )
        return script, f"Draft parser generated by GPT ({result.model})."
    except Exception as exc:
        return _template_script(domain), f"AI draft failed ({exc}). Built-in template used."


def build_news_draft_script_with_meta(
    domain: str,
    *,
    sample_url: str | None = None,
    prefer_ai: bool = False,
) -> tuple[str, str]:
    if not prefer_ai:
        return _template_news_script(domain), "News draft parser created from built-in template."

    if not is_openai_configured():
        return _template_news_script(domain), "OPENAI_API_KEY is not configured, built-in news template used."

    try:
        resolved_url, html_sample = _fetch_html_sample(domain, sample_url=sample_url)
        system_prompt, user_prompt = _build_ai_prompt_for_news(domain, resolved_url, html_sample)
        result = complete_text(system_prompt=system_prompt, user_prompt=user_prompt, complexity="complex")
        script = _extract_code(result.text)
        if not script:
            raise AIClientError("empty model output")
        _safe_exec_entrypoint(
            script,
            entrypoint="parse_news",
            url=resolved_url,
            html_text=html_sample,
            domain=domain,
        )
        return script, f"News draft parser generated by GPT ({result.model})."
    except Exception as exc:
        return _template_news_script(domain), f"AI news draft failed ({exc}). Built-in template used."


def build_draft_script(domain: str) -> str:
    script, _ = build_draft_script_with_meta(domain, prefer_ai=False)
    return script


def get_or_create_parser_site(db: Session, domain: str, created_by_login: str | None = None) -> ParserSite:
    d = normalize_domain(domain)
    item = db.query(ParserSite).filter(ParserSite.domain == d).first()
    if item:
        return item

    script, note = build_draft_script_with_meta(d, prefer_ai=False)
    item = ParserSite(
        domain=d,
        parser_kind="ai_draft",
        status="draft",
        is_active=True,
        script_code=script,
        notes=note,
        created_by_login=created_by_login,
    )
    db.add(item)
    db.flush()
    return item


def get_or_create_news_parser_site(db: Session, domain: str, created_by_login: str | None = None) -> ParserSite:
    d = normalize_domain(domain)
    storage_domain = to_news_parser_domain(d)
    item = db.query(ParserSite).filter(ParserSite.domain == storage_domain).first()
    if item:
        return item

    script, note = build_news_draft_script_with_meta(d, prefer_ai=False)
    item = ParserSite(
        domain=storage_domain,
        parser_kind="news_auto_script",
        status="draft",
        is_active=True,
        script_code=script,
        notes=note,
        created_by_login=created_by_login,
    )
    db.add(item)
    db.flush()
    return item


def mark_parser_run(site: ParserSite, ok: bool):
    site.last_used_at = datetime.utcnow()
    if ok:
        site.success_runs = int(site.success_runs or 0) + 1
    else:
        site.fail_runs = int(site.fail_runs or 0) + 1
