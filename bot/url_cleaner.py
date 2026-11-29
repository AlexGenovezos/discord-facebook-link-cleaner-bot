import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# Matches http/https URLs, stopping at whitespace and common enclosing characters.
URL_PATTERN = re.compile(r"https?://[^\s<>()\[\]{}\"']+")

# Domains we support for URL cleaning and title fetching.
SUPPORTED_DOMAINS = {
    "facebook.com",
    "www.facebook.com",
    "m.facebook.com",
    "mbasic.facebook.com",
    "business.facebook.com",
    "fb.watch",
    "www.fb.watch",
    "carsandbids.com",
    "www.carsandbids.com",
    "cycletrader.com",
    "www.cycletrader.com",
    "ebay.com",
    "www.ebay.com",
    "shopgoodwill.com",
    "www.shopgoodwill.com",
    "bringatrailer.com",
    "www.bringatrailer.com",
    "autotrader.com",
    "www.autotrader.com",
    "carfromjapan.com",
    "www.carfromjapan.com",
    "amazon.com",
    "www.amazon.com",
    "smile.amazon.com",
    "bestbuy.com",
    "www.bestbuy.com",
}

# Facebook-owned domains (subset of SUPPORTED_DOMAINS for tracking param stripping).
FACEBOOK_DOMAINS = {
    "facebook.com",
    "www.facebook.com",
    "m.facebook.com",
    "mbasic.facebook.com",
    "business.facebook.com",
    "fb.watch",
    "www.fb.watch",
}

# Query parameters that are pure tracking noise and carry no content value.
JUNK_QUERY_PARAMS = {
    "fbclid",        # Facebook click ID (added to every outbound link)
    "mibextid",      # Mobile app referral token
    "rdid",          # Redirect / referral ID
    "sfnsn",         # Surface/notification source
    "paipv",         # Internal A/B flag
    "__cft__",       # Content feed token
    "__tn__",        # Tracking node
    "ref",           # Generic referral source
    "refsrc",        # Referral source URL
    "referral_code",
    "referral_story_type",
    "tracking",
    "acontext",      # App context blob
    "notif_id",      # Notification identifier
    "notif_t",       # Notification type
    "locale",        # UI locale (not needed in a shared link)
}

EBAY_JUNK_QUERY_PARAMS = {
    "mkevt",         # Marketing event
    "mkcid",         # Marketing channel ID
    "mkrid",         # Marketing rule ID
    "campid",        # Affiliate campaign ID
    "toolid",        # Affiliate tool ID
    "customid",      # Affiliate custom ID
    "hash",          # Internal eBay hash
    "_trkparms",     # Tracking parameters blob
    "epid",          # eBay partner ID
    "norover",       # Internal flag
    "pub",           # Publisher/affiliate ID
    "ext",           # Extension data
    "_skw",          # Search keyword used to find the item
    "itmmeta",       # Item metadata token
    "itmprp",        # Encoded item properties/tracking blob
}


def extract_urls(text: str) -> list[str]:
    """Return all http/https URLs found in text."""
    return URL_PATTERN.findall(text or "")


def is_facebook_url(url: str) -> bool:
    """Return True if the URL's host is a known Facebook domain."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.netloc or "").lower()
    # Strip a leading www. that isn't in our domain set so subdomain checks
    # like business.facebook.com still match correctly.
    if host.startswith("www.") and host not in FACEBOOK_DOMAINS:
        host = host[4:]
    return host in FACEBOOK_DOMAINS


def _canonical_host(host: str) -> str:
    """Normalise a Facebook host to its preferred form.

    Collapses mobile subdomains to www.facebook.com and drops the redundant
    www. prefix on fb.watch short links.
    """
    host = host.lower()
    if host in {"m.facebook.com", "mbasic.facebook.com"}:
        return "www.facebook.com"
    if host == "www.fb.watch":
        return "fb.watch"
    return host


def clean_facebook_url(url: str) -> str:
    """Strip tracking parameters and normalise a Facebook URL.

    - Removes all known junk query params.
    - For marketplace item URLs, strips the entire query string because
      the item ID in the path is the only stable identifier.
    - Upgrades the scheme to https and drops URL fragments.
    """
    parsed = urlparse(url)
    host = _canonical_host(parsed.netloc)
    path = parsed.path or "/"

    # Marketplace item links are fully identified by item id in the path.
    # Query params on these are always referral/tracking noise.
    strip_all_query = path.startswith("/marketplace/item/")

    kept_params = []
    if not strip_all_query:
        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            if key.lower() in JUNK_QUERY_PARAMS:
                continue
            kept_params.append((key, value))

    query = urlencode(kept_params, doseq=True)

    cleaned = parsed._replace(
        scheme="https",
        netloc=host,
        query=query,
        fragment="",  # fragments are never needed in shared links
        path=path,
    )
    return urlunparse(cleaned)


AUTOTRADER_DOMAINS = {"autotrader.com", "www.autotrader.com"}
CARFROMJAPAN_DOMAINS = {"carfromjapan.com", "www.carfromjapan.com"}
CYCLETRADER_DOMAINS = {"cycletrader.com", "www.cycletrader.com"}
EBAY_DOMAINS = {"ebay.com", "www.ebay.com"}
AMAZON_DOMAINS = {"amazon.com", "www.amazon.com", "smile.amazon.com"}
BESTBUY_DOMAINS = {"bestbuy.com", "www.bestbuy.com"}
_AMAZON_PRODUCT = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})(?:/|$)", re.I)
_RETAIL_TRACKING_PARAMS = {
    "tag", "linkcode", "ascsubtag", "camp", "creative", "creativeasin", "ref", "ref_",
    "ie", "qid", "sr", "keywords", "content-id", "cv_ct_cx", "sbo", "aref", "sp_csd",
    "intl", "loc", "acampid", "irclickid", "irgwc", "referrer", "affgroup", "affid",
    "cmp", "gclid", "fbclid", "dclid", "gad_source", "gad_campaignid",
}


def _clean_retail_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.netloc.lower() in AMAZON_DOMAINS:
        product = _AMAZON_PRODUCT.search(parsed.path)
        if product:
            # The ASIN identifies the product/variant; merchant selectors keep
            # a link for a specific seller from reopening on the default offer.
            selectors = [
                (key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
                if key.lower() in {"m", "smid"}
            ]
            canonical = f"https://www.amazon.com/dp/{product.group(1).upper()}"
            return f"{canonical}?{urlencode(selectors)}" if selectors else canonical
    params = [
        (key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in _RETAIL_TRACKING_PARAMS
        and not key.lower().startswith(("utm_", "pf_rd_", "pd_rd_"))
    ]
    return urlunparse(parsed._replace(scheme="https", query=urlencode(params), fragment=""))


def is_autotrader_url(url: str) -> bool:
    """Return True if the URL's host is a known AutoTrader domain."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return (parsed.netloc or "").lower() in AUTOTRADER_DOMAINS


def clean_autotrader_url(url: str) -> str:
    """Strip search-context query params from an AutoTrader vehicle URL.

    Vehicle listings are fully identified by the ID in the path; all query
    params are search filters that add noise to a shared link.
    """
    parsed = urlparse(url)
    return urlunparse(parsed._replace(scheme="https", query="", fragment=""))


def is_ebay_url(url: str) -> bool:
    """Return True if the URL's host is a known eBay domain."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    return (parsed.netloc or "").lower() in EBAY_DOMAINS


def clean_ebay_url(url: str) -> str:
    """Strip tracking parameters and normalise an eBay URL."""
    parsed = urlparse(url)
    kept_params = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if key.lower() not in EBAY_JUNK_QUERY_PARAMS
    ]
    cleaned = parsed._replace(
        scheme="https",
        query=urlencode(kept_params, doseq=True),
        fragment="",
    )
    return urlunparse(cleaned)


def first_facebook_url(text: str) -> str | None:
    """Return the first Facebook URL found in text, or None."""
    for url in extract_urls(text):
        if is_facebook_url(url):
            return url
    return None


def is_supported_url(url: str) -> bool:
    """Return True if the URL's host is in a supported domain."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    host = (parsed.netloc or "").lower()
    # Strip a leading www. that isn't in our domain set so subdomain checks work.
    if host.startswith("www.") and host not in SUPPORTED_DOMAINS:
        host = host[4:]
    return host in SUPPORTED_DOMAINS


def site_label(url: str) -> str:
    """Return a human-readable fallback label for a supported URL.

    Used when the page title cannot be fetched (e.g. bot-detection blocks).
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return "Link"

    host = (parsed.netloc or "").lower()
    path = parsed.path or ""

    if host in AMAZON_DOMAINS:
        product = _AMAZON_PRODUCT.search(path)
        return f"Amazon Product {product.group(1).upper()}" if product else "Amazon"

    if host in BESTBUY_DOMAINS:
        # Both legacy /site/name/123.p and current /product/name/ID/sku/123.
        parts = [part for part in path.split("/") if part]
        if len(parts) > 2 and parts[0] in {"site", "product"}:
            return parts[1].replace("-", " ").title()
        return "Best Buy"

    if host in AUTOTRADER_DOMAINS:
        # /cars-for-sale/vehicle/<listing_id>
        parts = [p for p in path.split("/") if p]
        if parts and parts[-1].isdigit():
            return f"AutoTrader Listing #{parts[-1]}"
        return "AutoTrader Listing"

    if host in CARFROMJAPAN_DOMAINS:
        # /cheap-used-honda-acty-van-2000-for-sale-6afc0d8dc15b58c118a210c2
        parts = [p for p in path.split("/") if p]
        if parts:
            match = re.fullmatch(r"(?:cheap-)?(?:used-)?(.+)-for-sale-[0-9a-f]+", parts[-1])
            if match:
                return " ".join(w.capitalize() for w in match.group(1).split("-") if w)
        return "CAR FROM JAPAN Listing"

    if host in CYCLETRADER_DOMAINS:
        # /listing/2014-Honda-INTERCEPTOR+VFR800-5039024568
        # Humanize the slug: replace + and - with spaces, strip trailing numeric ID.
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "listing":
            slug = parts[1].replace("+", "-")
            segments = slug.split("-")
            # Drop the last segment if it's a pure numeric listing ID.
            if segments and segments[-1].isdigit():
                segments = segments[:-1]
            return " ".join(s for s in segments if s)
        return "CycleTrader Listing"

    if host in EBAY_DOMAINS:
        # /itm/<item_id>
        parts = [p for p in path.split("/") if p]
        if len(parts) >= 2 and parts[0] == "itm":
            return f"eBay Listing #{parts[1]}"
        return "eBay Listing"

    return "Link"


def first_supported_url(text: str) -> str | None:
    """Return the first supported URL found in text, or None."""
    for url in extract_urls(text):
        if is_supported_url(url):
            return url
    return None


def clean_url(url: str) -> str:
    """Clean a supported URL.

    For Facebook URLs, strips tracking parameters.
    For other supported URLs, normalizes the scheme to https and removes fragments.
    """
    if is_facebook_url(url):
        return clean_facebook_url(url)
    if is_autotrader_url(url):
        return clean_autotrader_url(url)
    if is_ebay_url(url):
        return clean_ebay_url(url)
    if urlparse(url).netloc.lower() in AMAZON_DOMAINS | BESTBUY_DOMAINS:
        return _clean_retail_url(url)

    parsed = urlparse(url)
    cleaned = parsed._replace(
        scheme="https",
        fragment="",
    )
    return urlunparse(cleaned)
