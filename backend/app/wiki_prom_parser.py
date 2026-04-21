from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape
from urllib.parse import urljoin, urlparse

import requests

from app.magnapak_filters import get_magnapak_news_filters

WIKI_HOST = "https://www.wiki-prom.ru"
UA = "Mozilla/5.0 (MagnapakBot/1.0; +https://www.magnapak.ru)"
WIKI_MAX_CATEGORY_PAGES = 300


@dataclass
class WikiCompany:
    name: str
    card_url: str
    category: str
    main_product: str
    inn: str = "—"
    revenue: str = "—"
    site: str = "—"


def _norm(text: str) -> str:
    t = (text or "").lower()
    t = re.sub(r"[^a-zа-яё0-9\s]+", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()


def _tokens(text: str) -> set[str]:
    return {x for x in _norm(text).split(" ") if len(x) > 2}


def _score_relevance(text: str, filters: list[str]) -> int:
    source = _norm(text)
    source_tokens = _tokens(source)
    score = 0
    for f in filters:
        f_norm = _norm(f)
        if not f_norm:
            continue
        if f_norm in source:
            score += 5
            continue
        common = source_tokens.intersection(_tokens(f_norm))
        if common:
            score += min(3, len(common))
    return score


def _clean_html_text(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text, flags=re.S)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _find_categories(page_html: str, filters: list[str], top_n: int = 3) -> list[tuple[str, str]]:
    out: list[tuple[str, str, int]] = []
    pattern = re.compile(r'<a href="(https://www\.wiki-prom\.ru/\d+/[^"]+\.html)"[^>]*>(.*?)</a>', flags=re.I | re.S)
    for href, title_html in pattern.findall(page_html):
        title = _clean_html_text(title_html)
        if not title:
            continue
        score = _score_relevance(title, filters)
        if score > 0:
            out.append((href, title, score))

    out.sort(key=lambda x: x[2], reverse=True)
    uniq: list[tuple[str, str]] = []
    seen: set[str] = set()

    for href, title, _ in out:
        if href in seen:
            continue
        uniq.append((href, title))
        seen.add(href)
        if len(uniq) >= top_n:
            break

    return uniq


def _extract_company_blocks(category_html: str) -> list[str]:
    blocks: list[str] = []
    pattern = re.compile(
        r'<div class="com-list-item">(.*?)(?=<div class="com-list-item"|<div class="pagination"|</main>|<footer|$)',
        flags=re.I | re.S,
    )
    for m in pattern.finditer(category_html):
        block = m.group(1)
        if '<div class="title">' in block:
            blocks.append(block)
    return blocks


def _extract_companies_from_category(category_html: str, category_name: str) -> list[WikiCompany]:
    items: list[WikiCompany] = []

    for block in _extract_company_blocks(category_html):
        title_match = re.search(
            r'<div class="title">\s*<a href="([^"]+)">(.*?)</a>\s*(?:<span>\((.*?)\)</span>)?',
            block,
            flags=re.I | re.S,
        )
        if not title_match:
            continue

        card_url = title_match.group(1).strip()
        base_name = _clean_html_text(title_match.group(2))
        alias = _clean_html_text(title_match.group(3) or "")
        name = f"{base_name} ({alias})" if alias else base_name

        prod_match = re.search(r'Основная\s+продукция:\s*([^<]+)', block, flags=re.I | re.S)
        main_product = _clean_html_text(prod_match.group(1)) if prod_match else "—"

        if not base_name:
            continue

        items.append(WikiCompany(name=name, card_url=card_url, category=category_name, main_product=main_product))

    return items


def _extract_tax_id_and_revenue(card_html: str) -> tuple[str, str]:
    pairs = re.findall(r"<li><span>([^<]+)</span>\s*([^<]*)</li>", card_html, flags=re.I)
    tax_id = "—"
    revenue = "—"

    for key, val in pairs:
        k = _norm(unescape(key))
        v = _clean_html_text(val)
        if not v:
            continue
        if "инн" in k:
            tax_id = v
        elif tax_id == "—" and "огрн" in k:
            tax_id = f"ОГРН {v}"
        if "выручк" in k:
            revenue = v

    return tax_id, revenue


def _extract_external_site(card_html: str) -> str:
    links = re.findall(r'href="(https?://[^"]+)"', card_html, flags=re.I)
    for link in links:
        bad = (
            "wiki-prom.ru",
            "yandex.ru",
            "w3.org",
            "vk.com",
            "t.me",
            "wa.me",
        )
        if any(x in link for x in bad):
            continue
        return link
    return "—"


def _request(url: str) -> str:
    r = requests.get(url, timeout=25, headers={"User-Agent": UA})
    r.raise_for_status()
    return r.text


def _is_direct_category_url(url: str) -> bool:
    return re.search(r"https?://www\.wiki-prom\.ru/\d+/[^/?#]+\.html(?:\?.*)?$", url) is not None


def _category_group_key(url: str) -> str:
    parsed = urlparse(url)
    path = (parsed.path or "/").lower()
    path = re.sub(r"/page\d+/", "/", path, flags=re.I)
    path = re.sub(r"/{2,}", "/", path).rstrip("/") or "/"
    return path


def _wiki_page_no(url: str) -> int:
    m = re.search(r"/page(\d+)(?:/|$)", (urlparse(url).path or "").lower())
    if not m:
        return 1
    try:
        return max(1, int(m.group(1)))
    except Exception:
        return 1


def _is_wiki_pagination_hint(url: str, text: str) -> bool:
    low_url = (url or "").lower()
    low_text = (text or "").strip().lower()
    if re.search(r"/page\d+(?:/|$)", low_url):
        return True
    if low_text in {"next", "prev", "previous", "далее", "следующая", "предыдущая", ">", "<", ">>", "<<"}:
        return True
    if re.fullmatch(r"\d{1,4}", low_text):
        return True
    return False


def _collect_category_pages(category_url: str, first_html: str | None = None, max_pages: int = WIKI_MAX_CATEGORY_PAGES) -> list[tuple[str, str]]:
    start = category_url
    group_key = _category_group_key(start)
    queue: list[str] = [start]
    seen: set[str] = {start}
    page_html_map: dict[str, str] = {}
    if first_html is not None:
        page_html_map[start] = first_html

    while queue and len(seen) < max_pages:
        current = queue.pop(0)
        html = page_html_map.get(current)
        if html is None:
            try:
                html = _request(current)
            except Exception:
                continue
            page_html_map[current] = html

        for href, text_html in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", html, flags=re.I | re.S):
            absolute = urljoin(current, (href or "").strip())
            if not absolute.startswith("http"):
                continue
            if "wiki-prom.ru" not in absolute:
                continue
            if ".html" not in absolute.lower():
                continue
            if _category_group_key(absolute) != group_key:
                continue

            text = _clean_html_text(text_html)
            if not _is_wiki_pagination_hint(absolute, text) and absolute != start:
                continue

            if absolute in seen:
                continue
            seen.add(absolute)
            queue.append(absolute)
            if len(seen) >= max_pages:
                break

    ordered_urls = sorted(seen, key=lambda u: (_wiki_page_no(u), u))
    out: list[tuple[str, str]] = []
    for page_url in ordered_urls:
        html = page_html_map.get(page_url)
        if html is None:
            try:
                html = _request(page_url)
            except Exception:
                continue
        out.append((page_url, html))
    return out


def parse_wiki_prom(url: str, filters: list[str] | None = None, limit: int = 1000) -> list[dict]:
    filters = filters or get_magnapak_news_filters()
    html = _request(url)

    category_candidates: list[tuple[str, str]]
    direct_category = _is_direct_category_url(url)

    if direct_category:
        title_match = re.search(r"<h1>(.*?)</h1>", html, flags=re.I | re.S)
        cat = _clean_html_text(title_match.group(1)) if title_match else "Категория wiki-prom"
        category_candidates = [(url, cat)]
    else:
        category_candidates = _find_categories(html, filters, top_n=3)
        if not category_candidates:
            category_candidates = [(url, "Категория wiki-prom")]

    companies: list[WikiCompany] = []
    for category_url, category_name in category_candidates:
        first_html = html if category_url == url else None
        category_pages = _collect_category_pages(category_url, first_html=first_html)
        for _, cat_html in category_pages:
            companies.extend(_extract_companies_from_category(cat_html, category_name))

    if direct_category:
        ranked: list[tuple[int, WikiCompany]] = [(1, c) for c in companies]
    else:
        ranked = []
        for company in companies:
            score = _score_relevance(f"{company.category} {company.main_product} {company.name}", filters)
            if score > 0:
                ranked.append((score, company))
        ranked.sort(key=lambda x: x[0], reverse=True)

    unique_by_url: list[WikiCompany] = []
    seen_urls: set[str] = set()
    for _, company in ranked:
        abs_url = urljoin(WIKI_HOST, company.card_url)
        if abs_url in seen_urls:
            continue
        company.card_url = abs_url
        unique_by_url.append(company)
        seen_urls.add(abs_url)
        if len(unique_by_url) >= limit:
            break

    rows: list[dict] = []
    for i, company in enumerate(unique_by_url, start=1):
        try:
            card_html = _request(company.card_url)
            tax_id, revenue = _extract_tax_id_and_revenue(card_html)
            site = _extract_external_site(card_html)
            company.inn = tax_id
            company.revenue = revenue
            company.site = site
        except Exception:
            pass

        rows.append(
            {
                "n": i,
                "cat": company.category,
                "name": company.name,
                "inn": company.inn,
                "rev": company.revenue,
                "site": company.site if company.site != "—" else company.card_url,
            }
        )

    return rows
