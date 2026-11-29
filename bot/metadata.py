import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Final
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from .url_cleaner import AMAZON_DOMAINS, BESTBUY_DOMAINS, is_facebook_url, is_supported_url

MAX_HTML_RESPONSE_BYTES: Final[int] = 1_000_000
# Discord rejects embed image URLs longer than this.
MAX_IMAGE_URL_LENGTH: Final[int] = 2048

# Title and preview-image tags live in <head>, so we stop reading there.
# Some listing pages (e.g. carfromjapan.com) are over 1 MB in total but have
# a <head> of a few hundred KB.
_HEAD_END = re.compile(rb"</head\s*>", re.IGNORECASE)


@dataclass(frozen=True)
class PageMetadata:
    title: str | None
    image_url: str | None
    price: str | None = None


def _meta_content(soup: BeautifulSoup, **attrs: str) -> str | None:
    tag = soup.find("meta", attrs=attrs)
    if tag and tag.get("content"):
        content = tag.get("content").strip()
        return content or None
    return None


def _absolute_http_url(base_url: str, candidate: str | None) -> str | None:
    """Resolve a possibly-relative image URL; only http(s) results are kept."""
    if not candidate:
        return None
    try:
        resolved = urljoin(base_url, candidate)
        parsed = urlparse(resolved)
        hostname = parsed.hostname
    except ValueError:  # e.g. a malformed IPv6 host
        return None
    if parsed.scheme not in {"http", "https"} or not hostname:
        return None
    if len(resolved) > MAX_IMAGE_URL_LENGTH:
        return None
    return resolved


_MONEY = r"(?:US\$|CA\$|AU\$|\$|€|£|¥)[ \t]*(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,12})(?:\.\d{1,2})?(?![\w,]|\.\d)"
_ASKING_PRICE = re.compile(
    r"^[ \t]*(?:asking(?:[ \t]+price)?|price)[ \t]*(?:is[ \t]*)?[:=]?[ \t]*("
    + _MONEY + r")[ \t]*(?:OBO|firm|negotiable)?[ \t]*[.!]?[ \t]*$", re.I | re.M
)
_HEADLINE_PRICE = re.compile(r",\s*(" + _MONEY + r")\s*(?:OBO)?[.!]?$", re.I)
_INCIDENTAL_COST = re.compile(r"\b(?:spent|deposit|paid|costs?|worth|down payment|original price)\b", re.I)


def _marketplace_price(soup: BeautifulSoup, url: str) -> str | None:
    """Use a public listing price, or a clearly labeled seller-description amount."""
    canonical = _meta_content(soup, property="og:url") or url
    if not is_facebook_url(url) or not any(
        is_facebook_url(candidate) and urlparse(candidate).path.startswith("/marketplace/item/")
        for candidate in (url, canonical)
    ):
        return None

    for prefix in ("product:price", "og:price"):
        amount = _meta_content(soup, property=f"{prefix}:amount")
        currency = _meta_content(soup, property=f"{prefix}:currency")
        if (
            amount and currency
            and re.fullmatch(r"\d{1,12}(?:\.\d{1,2})?", amount)
            and re.fullmatch(r"[A-Z]{3}", currency)
        ):
            symbol = {
                "USD": "$", "CAD": "CA$", "AUD": "AU$", "EUR": "€", "GBP": "£", "JPY": "¥"
            }.get(currency, f"{currency} ")
            value = Decimal(amount)
            formatted = f"{value:,.2f}" if value % 1 else f"{value:,.0f}"
            return f"{symbol}{formatted}"

    description = _meta_content(soup, property="og:description") or _meta_content(soup, name="description")
    if description:
        # Don't treat the first dollar amount in prose (repairs, deposits, etc.)
        # as a price. Accept an explicit asking price or a single headline price.
        match = _ASKING_PRICE.search(description)
        headline = description.splitlines()[0].strip()
        if not match and len(re.findall(_MONEY, headline)) == 1:
            match = _HEADLINE_PRICE.search(headline)
            if match and _INCIDENTAL_COST.search(headline[:match.start()]):
                match = None
        if match:
            return f"{match.group(1)} (seller description)"
    return None


async def fetch_metadata(url: str, timeout: float, user_agent: str) -> PageMetadata | None:
    """Fetch the title, preview image, and public Marketplace price of a URL.

    Title: OpenGraph og:title first, then the HTML <title> tag.
    Image: og:image first, then twitter:image, resolved to an absolute URL.
    Returns None if the request fails, times out, or the page isn't HTML.
    """
    headers = {"User-Agent": user_agent}
    body_chunks: bytearray | None = None
    final_url = url
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=timeout,
            headers=headers,
        ) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()

                final_url = str(response.url)
                if not is_supported_url(final_url):
                    return None

                content_type = response.headers.get("content-type", "").lower()
                if "text/html" not in content_type:
                    return None

                body_chunks = bytearray()
                async for chunk in response.aiter_bytes():
                    if not chunk:
                        continue
                    # Search only the tail that could contain a new </head>.
                    search_from = max(0, len(body_chunks) - 16)
                    body_chunks.extend(chunk)
                    head_end = _HEAD_END.search(body_chunks, search_from)
                    if head_end:
                        if head_end.end() > MAX_HTML_RESPONSE_BYTES:
                            return None
                        del body_chunks[head_end.end():]
                        break
                    if len(body_chunks) > MAX_HTML_RESPONSE_BYTES:
                        return None
    except (httpx.HTTPError, httpx.InvalidURL):
        # Network errors, 4xx/5xx responses, and malformed URLs all return None
        # so the caller can fall back to a generic label.
        return None
    if not body_chunks:
        return None

    soup = BeautifulSoup(bytes(body_chunks), "html.parser")

    # Prefer OpenGraph title — it's usually the cleaned page title the site sets.
    title = _meta_content(soup, property="og:title")
    if not title and soup.title and soup.title.string:
        title = soup.title.string.strip() or None

    # Retailers sometimes return a bot-check page with HTTP 200. Don't repost
    # its title as though it were the product's title.
    if urlparse(final_url).netloc.lower() in AMAZON_DOMAINS | BESTBUY_DOMAINS and title and title.lower() in {
        "amazon.com", "amazon.com: robot check", "robot check", "access denied", "just a moment..."
    }:
        return None

    image_url = _absolute_http_url(
        final_url, _meta_content(soup, property="og:image")
    ) or _absolute_http_url(final_url, _meta_content(soup, name="twitter:image"))

    price = _marketplace_price(soup, final_url)
    if not title and not image_url and not price:
        return None
    return PageMetadata(title=title, image_url=image_url, price=price)
