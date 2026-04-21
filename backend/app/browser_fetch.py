from __future__ import annotations

import re
from functools import lru_cache

import requests

DEFAULT_BROWSER_UA = "Mozilla/5.0 (MagnapakBrowserParser/1.0)"


def _strip_html_for_signal(html_text: str) -> str:
    text = re.sub(r"<script[\s\S]*?</script>", " ", html_text or "", flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def looks_like_js_shell(html_text: str) -> bool:
    html_text = html_text or ""
    if not html_text.strip():
        return True

    low = html_text.lower()
    script_count = low.count("<script")
    anchor_count = low.count("<a ")
    plain = _strip_html_for_signal(html_text)
    has_spa_root = bool(re.search(r'id=["\'](?:root|app|__next|svelte|vue|angular)', low))
    has_wait_phrase = any(
        key in low
        for key in (
            "enable javascript",
            "requires javascript",
            "please wait",
            "loading...",
        )
    )
    if has_wait_phrase:
        return True
    if has_spa_root and anchor_count <= 5:
        return True
    if script_count >= 18 and anchor_count <= 4:
        return True
    if len(plain) < 120 and script_count >= 8 and anchor_count <= 2:
        return True
    return False


@lru_cache(maxsize=1)
def _get_playwright_runtime():
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright

        return sync_playwright, PlaywrightError, ""
    except Exception as exc:  # pragma: no cover - optional dependency
        return None, None, str(exc)


def _fetch_html_with_browser(url: str, *, timeout_sec: int = 35, user_agent: str = DEFAULT_BROWSER_UA) -> str:
    sync_playwright, PlaywrightError, err = _get_playwright_runtime()
    if sync_playwright is None or PlaywrightError is None:
        raise RuntimeError(f"Playwright is not available: {err}")

    timeout_ms = max(5_000, int(timeout_sec * 1000))
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(ignore_https_errors=True, user_agent=user_agent)
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 12_000))
            except PlaywrightError:
                pass
            try:
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(250)
            except PlaywrightError:
                pass
            html_text = page.content()
            context.close()
            browser.close()
            return html_text or ""
    except Exception as exc:
        raise RuntimeError(f"Browser rendering failed: {exc}") from exc


def fetch_html_with_fallback(
    url: str,
    *,
    request_timeout_sec: int = 25,
    browser_enabled: bool = False,
    browser_timeout_sec: int = 35,
    user_agent: str = DEFAULT_BROWSER_UA,
    try_browser_when_shell: bool = True,
) -> tuple[str, str]:
    req_error: Exception | None = None
    html_text = ""

    try:
        resp = requests.get(url, timeout=request_timeout_sec, headers={"User-Agent": user_agent})
        resp.raise_for_status()
        html_text = resp.text or ""
    except Exception as exc:
        req_error = exc

    should_try_browser = browser_enabled and (
        req_error is not None or (try_browser_when_shell and looks_like_js_shell(html_text))
    )
    if should_try_browser:
        try:
            browser_html = _fetch_html_with_browser(url, timeout_sec=browser_timeout_sec, user_agent=user_agent)
            if browser_html and (req_error is not None or len(browser_html) >= int(len(html_text) * 0.7)):
                return browser_html, "browser"
        except Exception:
            pass

    if req_error is not None and not html_text:
        raise req_error
    return html_text, "http"
