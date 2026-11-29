import asyncio
from html import escape
from unittest.mock import patch

import httpx
import pytest

from bot.metadata import MAX_HTML_RESPONSE_BYTES, PageMetadata, fetch_metadata


class DummyResponse:
    def __init__(self, final_url: str, headers: dict[str, str], body: bytes) -> None:
        self.url = httpx.URL(final_url)
        self.headers = headers
        self._body = body

    async def aiter_bytes(self):
        # Yield in small chunks so tests exercise the cross-chunk </head> search.
        for start in range(0, len(self._body), 7):
            yield self._body[start:start + 7]

    def raise_for_status(self) -> None:
        return None


class FakeStreamContext:
    def __init__(self, response: DummyResponse) -> None:
        self._response = response

    async def __aenter__(self) -> DummyResponse:
        return self._response

    async def __aexit__(self, *_) -> bool:
        return False


def _run_fetch_with_response(response: DummyResponse) -> PageMetadata | None:
    """Run fetch_metadata while forcing httpx.AsyncClient to return the provided response."""

    class FakeAsyncClient:
        def __init__(self, *_, **__):
            self._response = response

        async def __aenter__(self) -> "FakeAsyncClient":
            return self

        async def __aexit__(self, *_) -> bool:
            return False

        def stream(self, method: str, url: str) -> FakeStreamContext:
            return FakeStreamContext(self._response)

    async def _call() -> PageMetadata | None:
        return await fetch_metadata("https://www.facebook.com/dialog/test", timeout=5, user_agent="pytest")

    with patch("bot.metadata.httpx.AsyncClient", FakeAsyncClient):
        return asyncio.run(_call())


def _make_response(
    final_url: str,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> DummyResponse:
    merged_headers = {
        "content-type": "text/html; charset=utf-8",
    }
    if headers:
        merged_headers.update(headers)
    return DummyResponse(final_url=final_url, headers=merged_headers, body=body)


def test_fetch_title_rejects_non_facebook_redirect() -> None:
    response = _make_response(
        final_url="https://example.com/page",
        body=b"<html><head><title>Safe</title></head><body></body></html>",
    )
    assert _run_fetch_with_response(response) is None


def test_fetch_metadata_reads_only_head_of_large_page() -> None:
    # Large listing pages (e.g. carfromjapan.com) exceed the cap overall, but
    # their <head> is small; the tags we need are there.
    head = b'<html><head><meta property="og:title" content="Big Page"></HEAD >'
    response = _make_response(
        final_url="https://carfromjapan.com/listing",
        headers={"content-length": str(MAX_HTML_RESPONSE_BYTES * 2)},
        body=head + b"a" * (MAX_HTML_RESPONSE_BYTES * 2),
    )
    assert _run_fetch_with_response(response) == PageMetadata(title="Big Page", image_url=None)


def test_fetch_metadata_rejects_huge_head() -> None:
    response = _make_response(
        final_url="https://www.facebook.com/page",
        body=b"a" * (MAX_HTML_RESPONSE_BYTES + 1),
    )
    assert _run_fetch_with_response(response) is None


def test_fetch_title_prefer_og_title() -> None:
    body = b"""
        <html>
            <head>
                <meta property="og:title" content="OG Title">
                <title>Fallback Title</title>
            </head>
            <body></body>
        </html>
    """
    response = _make_response(final_url="https://www.facebook.com/page", body=body)
    assert _run_fetch_with_response(response) == PageMetadata(title="OG Title", image_url=None)


def test_fetch_metadata_returns_og_image() -> None:
    body = b"""
        <html><head>
            <meta property="og:title" content="2000 Honda Acty Van">
            <meta property="og:image" content="https://static.carfromjapan.com/car_abc">
            <meta name="twitter:image" content="https://example.com/twitter.jpg">
        </head><body></body></html>
    """
    response = _make_response(final_url="https://carfromjapan.com/listing", body=body)
    assert _run_fetch_with_response(response) == PageMetadata(
        title="2000 Honda Acty Van",
        image_url="https://static.carfromjapan.com/car_abc",
    )


def test_fetch_metadata_resolves_relative_image_against_final_url() -> None:
    body = b'<html><head><title>T</title><meta property="og:image" content="/img/car.png"></head></html>'
    response = _make_response(final_url="https://www.ebay.com/itm/1", body=body)
    assert _run_fetch_with_response(response) == PageMetadata(
        title="T", image_url="https://www.ebay.com/img/car.png"
    )


def test_fetch_metadata_falls_back_to_twitter_image() -> None:
    body = b'<html><head><title>T</title><meta name="twitter:image" content="https://x.test/a.jpg"></head></html>'
    response = _make_response(final_url="https://www.ebay.com/itm/1", body=body)
    assert _run_fetch_with_response(response).image_url == "https://x.test/a.jpg"


def test_fetch_metadata_drops_non_http_image() -> None:
    body = b'<html><head><title>T</title><meta property="og:image" content="data:image/png;base64,AAAA"></head></html>'
    response = _make_response(final_url="https://www.ebay.com/itm/1", body=body)
    assert _run_fetch_with_response(response) == PageMetadata(title="T", image_url=None)


def test_fetch_metadata_rejects_head_end_past_cap() -> None:
    # </head> arrives in the same chunk that crosses the cap.
    body = b"<html><head><title>T</title>" + b"a" * MAX_HTML_RESPONSE_BYTES + b"</head>"

    class OneChunk(DummyResponse):
        async def aiter_bytes(self):
            yield self._body

    response = OneChunk("https://www.ebay.com/itm/1", {"content-type": "text/html"}, body)
    assert _run_fetch_with_response(response) is None


def test_fetch_metadata_skips_bad_og_image_for_twitter_image() -> None:
    for bad in (b"http://[bad", b"http:///car.jpg"):
        body = (
            b'<html><head><title>T</title>'
            b'<meta property="og:image" content="' + bad + b'">'
            b'<meta name="twitter:image" content="https://x.test/a.jpg"></head></html>'
        )
        response = _make_response(final_url="https://www.ebay.com/itm/1", body=body)
        assert _run_fetch_with_response(response).image_url == "https://x.test/a.jpg", bad


@pytest.mark.parametrize("amount,currency,expected", [
    ("5000.00", "USD", "$5,000"),
    ("1250.50", "CAD", "CA$1,250.50"),
    ("0", "USD", "$0"),
    ("5000", "", None),
    ("not a price", "USD", None),
])
def test_marketplace_structured_price(amount, currency, expected) -> None:
    body = (
        f'<html><head><title>Listing</title>'
        f'<meta property="product:price:amount" content="{amount}">'
        f'<meta property="product:price:currency" content="{currency}"></head></html>'
    ).encode()
    metadata = _run_fetch_with_response(_make_response(
        final_url="https://www.facebook.com/marketplace/item/123/", body=body
    ))
    assert metadata.price == expected


@pytest.mark.parametrize("description,expected", [
    ("2001 Mazda Miata NB2: modded project car, clean title, $5,000\n\nSelling my Miata", "$5,000 (seller description)"),
    ("Clean car. Spent $2,000 on repairs.\nAsking $5,000 OBO.", "$5,000 (seller description)"),
    ("Price: £1,250.50", "£1,250.50 (seller description)"),
    ("Asking $5,000.", "$5,000 (seller description)"),
    ("Asking $5k", None),
    ("Price: $500/month", None),
    ("2001 Miata, needs repairs, $5,000", "$5,000 (seller description)"),
    ("2001 Miata, original paint, $5,000", "$5,000 (seller description)"),
    ("Clean car with 77,680 km, approximately 48,268 miles.", None),
    ("Spent $2,000 on repairs.", None),
    ("Spent on repairs, $2,000", None),
    ("2001 Miata, spent on repairs, parts and labor, $2,000", None),
    ("Deposit, $500", None),
    ("Was asking $7,000, now open to offers.", None),
    ("Car, $5,000, deposit $500", None),
])
def test_marketplace_description_price(description, expected) -> None:
    body = (
        '<html><head><title>Listing</title>'
        f'<meta property="og:description" content="{escape(description, quote=True)}"></head></html>'
    ).encode()
    metadata = _run_fetch_with_response(_make_response(
        final_url="https://www.facebook.com/marketplace/item/123/", body=body
    ))
    assert metadata.price == expected


def test_marketplace_price_uses_canonical_url_for_share_links() -> None:
    body = b'''<html><head><title>Listing</title>
        <meta property="og:url" content="https://www.facebook.com/marketplace/item/123/">
        <meta property="og:description" content="Asking $5,000"></head></html>'''
    metadata = _run_fetch_with_response(_make_response(
        final_url="https://www.facebook.com/share/abc/", body=body
    ))
    assert metadata.price == "$5,000 (seller description)"


@pytest.mark.parametrize("url", ["https://www.facebook.com/posts/123", "https://www.ebay.com/itm/123"])
def test_price_is_limited_to_marketplace_listings(url) -> None:
    body = b'''<html><head><title>Unrelated post</title>
        <meta property="og:description" content="Asking $5,000"></head></html>'''
    assert _run_fetch_with_response(_make_response(final_url=url, body=body)).price is None


@pytest.mark.parametrize("url,title", [
    ("https://www.amazon.com/dp/B0CM95RBLL", "Amazon.com"),
    ("https://www.bestbuy.com/site/tv/123.p", "Access Denied"),
])
def test_retail_bot_check_is_not_a_product_title(url, title) -> None:
    body = f"<html><head><title>{title}</title></head></html>".encode()
    assert _run_fetch_with_response(_make_response(final_url=url, body=body)) is None


@pytest.mark.parametrize("url", [
    "https://www.amazon.com/dp/B0CM95RBLL", "https://www.bestbuy.com/product/tv/ID/sku/123",
])
def test_retail_product_metadata_uses_existing_title_and_image_fetcher(url) -> None:
    body = b'''<html><head><meta property="og:title" content="Product title">
        <meta property="og:image" content="https://images.test/product.jpg"></head></html>'''
    assert _run_fetch_with_response(_make_response(final_url=url, body=body)) == PageMetadata(
        title="Product title", image_url="https://images.test/product.jpg"
    )
