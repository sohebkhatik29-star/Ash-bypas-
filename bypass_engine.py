"""
Independent Shortlink Bypass Engine
===================================
No external bots. Pure Playwright + HTTP based general purpose solver.
Works best on shorteners that do NOT require human verification / captcha.
"""

from __future__ import annotations

import asyncio
import re
import time
import urllib.parse
from typing import Optional, List, Tuple
from playwright.async_api import async_playwright, Page, Browser, BrowserContext

# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------

KNOWN_DESTINATION_PATTERNS = [
    r"https?://(?:drive\.google\.com|docs\.google\.com)[^\s\"'<>]+",
    r"https?://(?:mega\.nz|mega\.co\.nz)[^\s\"'<>]+",
    r"https?://(?:mediafire\.com|www\.mediafire\.com)[^\s\"'<>]+",
    r"https?://(?:terabox\.com|teraboxapp\.com|1024terabox\.com|teraboxapp\.com)[^\s\"'<>]+",
    r"https?://(?:www\.)?dropbox\.com[^\s\"'<>]+",
    r"https?://(?:www\.)?github\.com[^\s\"'<>]+",
    r"https?://t\.me/[^\s\"'<>]+",
    r"https?://(?:www\.)?youtube\.com[^\s\"'<>]+",
    r"https?://youtu\.be/[^\s\"'<>]+",
    r"https?://(?:www\.)?apkpure\.com[^\s\"'<>]+",
    r"https?://(?:www\.)?androidfilehost\.com[^\s\"'<>]+",
    r"https?://(?:pixeldrain\.com|filemoon\.|vidhide\.|streamwish\.)[^\s\"'<>]+",
]

SKIP_DOMAINS = {
    "google.com", "google.co.in", "youtube.com", "facebook.com",
    "twitter.com", "x.com", "instagram.com", "whatsapp.com",
    "t.me", "telegram.org", "telegram.me", "cloudflare.com",
    "recaptcha.net", "hcaptcha.com", "gstatic.com", "doubleclick.net",
    "googlesyndication.com", "googleadservices.com", "adservice.google.com",
}

BUTTON_TEXTS = [
    "get link", "getlink", "get links", "continue", "continue to",
    "download", "download now", "direct link", "direct download",
    "go to link", "visit link", "open link", "click here",
    "proceed", "next", "skip ad", "skip", "unlock", "generate",
    "get download", "free download", "access", "open", "go",
]

BUTTON_SELECTORS = [
    "a#btn-main", "button#btn-main", "#getlink", ".get-link",
    "#get-link", "a.get-link", "button.get-link",
    "a#link-target", "#final-download", "#download",
    "a.btn-main", "button.btn-main", ".btn-download",
    "a[href*='http']", "button[type='submit']",
]


def is_probably_destination(url: str, original_url: str) -> bool:
    """Check if a URL looks like a real destination (not another shortener page)."""
    if not url or not url.startswith("http"):
        return False

    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        orig_host = (urllib.parse.urlparse(original_url).hostname or "").lower()

        if not host or host == orig_host:
            return False

        # Skip pure ad / tracking domains
        for bad in SKIP_DOMAINS:
            if bad in host:
                return False

        # Known good destinations
        for pat in KNOWN_DESTINATION_PATTERNS:
            if re.search(pat, url, re.I):
                return True

        # Different domain + has path → likely destination
        if host != orig_host and parsed.path and len(parsed.path) > 1:
            return True

        return False
    except Exception:
        return False


def extract_destination_from_text(text: str, original_url: str) -> Optional[str]:
    """Scan page HTML / text for known destination URLs."""
    if not text:
        return None

    for pat in KNOWN_DESTINATION_PATTERNS:
        matches = re.findall(pat, text, re.I)
        for m in matches:
            clean = m.rstrip("\"').,;>")
            if is_probably_destination(clean, original_url):
                return clean
    return None


# -------------------------------------------------------------------
# Core Solver
# -------------------------------------------------------------------

async def _click_possible_buttons(page: Page, original_url: str) -> Optional[str]:
    """Try clicking common 'Get Link / Continue' buttons."""
    # Text based buttons
    for text in BUTTON_TEXTS:
        try:
            # Playwright text selector
            btn = page.get_by_role("link", name=re.compile(text, re.I))
            if await btn.count() > 0:
                first = btn.first
                if await first.is_visible():
                    href = await first.get_attribute("href")
                    if href and href.startswith("http") and is_probably_destination(href, original_url):
                        return href
                    await first.click(timeout=2500)
                    await asyncio.sleep(1.8)
                    return None  # page may have changed

            btn2 = page.get_by_role("button", name=re.compile(text, re.I))
            if await btn2.count() > 0:
                first = btn2.first
                if await first.is_visible():
                    await first.click(timeout=2500)
                    await asyncio.sleep(1.8)
                    return None
        except Exception:
            continue

    # CSS selectors
    for sel in BUTTON_SELECTORS:
        try:
            el = await page.query_selector(sel)
            if el and await el.is_visible():
                href = await el.get_attribute("href")
                if href and href.startswith("http") and is_probably_destination(href, original_url):
                    return href
                await el.click(timeout=2000)
                await asyncio.sleep(1.5)
                return None
        except Exception:
            continue

    return None


async def solve_with_playwright(
    url: str,
    timeout_sec: int = 35,
    max_steps: int = 6,
) -> Optional[str]:
    """
    General purpose headless browser solver.
    Best for timer + button based shorteners (no captcha / human verification).
    """
    browser: Optional[Browser] = None
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--no-sandbox",
                    "--disable-setuid-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-blink-features=AutomationControlled",
                    "--disable-infobars",
                    "--window-size=1366,768",
                ],
            )

            context = await browser.new_context(
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
                viewport={"width": 1366, "height": 768},
                locale="en-US",
                java_script_enabled=True,
            )

            # Hide webdriver flag
            await context.add_init_script(
                """
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                window.chrome = { runtime: {} };
                """
            )

            page = await context.new_page()
            original_url = url
            orig_domain = (urllib.parse.urlparse(url).hostname or "").lower()

            captured_redirects: List[str] = []

            def on_response(response):
                try:
                    loc = response.headers.get("location")
                    if loc and loc.startswith("http"):
                        captured_redirects.append(loc)
                except Exception:
                    pass

            page.on("response", on_response)

            # Navigate
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=timeout_sec * 1000)
            except Exception:
                # Still try to work with whatever loaded
                pass

            await asyncio.sleep(2.5)

            for step in range(max_steps):
                current_url = page.url
                current_domain = (urllib.parse.urlparse(current_url).hostname or "").lower()

                # 1. URL already changed to different domain?
                if current_domain and current_domain != orig_domain:
                    if is_probably_destination(current_url, original_url):
                        await browser.close()
                        return current_url

                # 2. Check captured redirects
                for r in reversed(captured_redirects):
                    if is_probably_destination(r, original_url):
                        await browser.close()
                        return r

                # 3. Scan page content for destination links
                try:
                    content = await page.content()
                    found = extract_destination_from_text(content, original_url)
                    if found:
                        await browser.close()
                        return found
                except Exception:
                    pass

                # 4. Try clicking buttons
                clicked_result = await _click_possible_buttons(page, original_url)
                if clicked_result:
                    await browser.close()
                    return clicked_result

                # Wait a bit for timers / JS
                await asyncio.sleep(2.2)

            # Final check
            final_url = page.url
            if is_probably_destination(final_url, original_url):
                await browser.close()
                return final_url

            # Last hope: any good redirect we saw
            for r in reversed(captured_redirects):
                if is_probably_destination(r, original_url):
                    await browser.close()
                    return r

            await browser.close()
            return None

    except Exception as e:
        print(f"[BypassEngine] Playwright error: {e}")
        if browser:
            try:
                await browser.close()
            except Exception:
                pass
        return None


# -------------------------------------------------------------------
# Fast HTTP-only path (no browser)
# -------------------------------------------------------------------

async def fast_http_bypass(url: str, max_hops: int = 10) -> Optional[str]:
    """Lightweight redirect + meta-refresh + JS location follower (no browser)."""
    import aiohttp

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.google.com/",
    }

    current = url
    try:
        timeout = aiohttp.ClientTimeout(total=12)
        async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
            for _ in range(max_hops):
                try:
                    async with session.get(current, allow_redirects=False) as resp:
                        # Explicit redirect
                        if resp.status in (301, 302, 303, 307, 308):
                            loc = resp.headers.get("Location")
                            if loc:
                                next_url = urllib.parse.urljoin(current, loc)
                                if is_probably_destination(next_url, url):
                                    return next_url
                                current = next_url
                                continue

                        if resp.status == 200:
                            text = await resp.text(errors="ignore")

                            # Meta refresh
                            m = re.search(
                                r'<meta[^>]+http-equiv=["\']?refresh["\']?[^>]+content=["\']?\d+\s*;\s*url=([^"\'>\s]+)',
                                text, re.I
                            )
                            if m:
                                next_url = urllib.parse.urljoin(current, m.group(1).strip())
                                if is_probably_destination(next_url, url):
                                    return next_url
                                current = next_url
                                continue

                            # window.location
                            m2 = re.search(
                                r'window\.location(?:\.href|\.replace)?\s*=\s*["\'](https?://[^"\']+)["\']',
                                text, re.I
                            )
                            if m2:
                                next_url = m2.group(1).strip()
                                if is_probably_destination(next_url, url):
                                    return next_url
                                current = next_url
                                continue

                            # Look for destination links in HTML
                            found = extract_destination_from_text(text, url)
                            if found:
                                return found

                        break
                except Exception:
                    break
    except Exception:
        pass

    if current != url and is_probably_destination(current, url):
        return current
    return None


# -------------------------------------------------------------------
# Public API
# -------------------------------------------------------------------

async def bypass(url: str, timeout_sec: int = 40) -> Optional[str]:
    """
    Main entry point.
    1. Try fast HTTP method first
    2. Fall back to full Playwright browser solver
    """
    if not url or not url.startswith("http"):
        return None

    # Stage 1: Fast path
    try:
        result = await asyncio.wait_for(fast_http_bypass(url), timeout=15)
        if result:
            return result
    except Exception:
        pass

    # Stage 2: Browser path
    try:
        result = await asyncio.wait_for(
            solve_with_playwright(url, timeout_sec=timeout_sec),
            timeout=timeout_sec + 5
        )
        if result:
            return result
    except Exception as e:
        print(f"[BypassEngine] Final error: {e}")

    return None
