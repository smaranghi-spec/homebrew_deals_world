"""Worldwide Affiliate Link Engine & URL Normalizer.

Supports:
- Amazon Associates across 8 global marketplaces (US, UK, DE, IT, FR, ES, CA, AU)
  with ASIN canonicalization and optional Geniuslink geo-routing
- eBay Partner Network (worldwide TLDs)
- AliExpress deep-link templates
- Awin / Impact / ShareASale / CJ / AvantLink per-merchant templates
- Custom merchant query parameter injection
- Safe shortener / redirect resolution with SSRF protection
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Optional
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse

from ..config import AffiliateConfig


AMAZON_DOMAINS: dict[str, str] = {
    "amazon.com": "US",
    "smile.amazon.com": "US",
    "amazon.co.uk": "UK",
    "amazon.de": "DE",
    "amazon.it": "IT",
    "amazon.fr": "FR",
    "amazon.es": "ES",
    "amazon.ca": "CA",
    "amazon.com.au": "AU",
}

AMAZON_REGION_TO_GROUP: dict[str, str] = {
    "US": "US",
    "UK": "UK",
    "DE": "EU",
    "IT": "IT",
    "FR": "EU",
    "ES": "EU",
    "CA": "CA",
    "AU": "AU",
}

EBAY_DOMAIN_MKRID: dict[str, tuple[str, str]] = {
    "ebay.com": ("711-53200-19255-0", "US"),
    "ebay.co.uk": ("710-53481-19255-0", "UK"),
    "ebay.de": ("707-53477-19255-0", "EU"),
    "ebay.it": ("724-53478-19255-0", "IT"),
    "ebay.fr": ("709-53476-19255-0", "EU"),
    "ebay.es": ("1185-53479-19255-0", "EU"),
    "ebay.ca": ("706-53473-19255-0", "CA"),
    "ebay.com.au": ("705-53470-19255-0", "AU"),
}

SHORTENER_DOMAINS: set[str] = {
    "amzn.to",
    "a.co",
    "amzn.eu",
    "bit.ly",
    "tinyurl.com",
    "t.co",
    "ow.ly",
    "rb.gy",
    "cutt.ly",
    "geni.us",
    "go.skimresources.com",
    "fave.co",
    "shrsl.com",
    "avantlink.com",
}

TRACKING_PARAMS_TO_STRIP: set[str] = {
    "tag",
    "ascsubtag",
    "linkcode",
    "linkid",
    "creative",
    "creativeasin",
    "ref",
    "ref_",
    "psc",
    "pd_rd_w",
    "pd_rd_wg",
    "pd_rd_r",
    "pf_rd_p",
    "pf_rd_r",
    "qid",
    "sr",
    "th",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "campid",
    "customid",
    "mkevt",
    "mkcid",
    "mkrid",
    "toolid",
}

ASIN_REGEX = re.compile(
    r"/(?:dp|gp/product|gp/aw/d|exec/obidos/ASIN|o/ASIN)/([A-Z0-9]{10})(?:[/?#]|$)",
    re.IGNORECASE,
)

MERCHANT_PRETTY_NAMES: dict[str, str] = {
    "amazon.com": "Amazon US",
    "amazon.co.uk": "Amazon UK",
    "amazon.de": "Amazon DE",
    "amazon.it": "Amazon IT",
    "amazon.fr": "Amazon FR",
    "amazon.es": "Amazon ES",
    "amazon.ca": "Amazon CA",
    "amazon.com.au": "Amazon AU",
    "morebeer.com": "MoreBeer",
    "northernbrewer.com": "Northern Brewer",
    "homebrewing.org": "Adventures in Homebrewing",
    "brewhardware.com": "BrewHardware",
    "kegland.com.au": "KegLand",
    "kegfactory.com": "Keg Factory",
    "kegconnection.com": "Kegconnection",
    "williamsbrewing.com": "Williams Brewing",
    "yakimavalleyhops.com": "Yakima Valley Hops",
    "braumarkt.com": "Braumarkt",
    "brouwland.com": "Brouwland",
    "themaltmiller.co.uk": "The Malt Miller",
    "geterbrewed.com": "Get Er Brewed",
    "birramia.it": "Birramia",
    "mr-malt.it": "Mr. Malt",
    "pinta.it": "Pinta.it",
    "polsinelli.it": "Polsinelli",
    "beerewine.it": "Beer&Wine",
    "bacbrewing.com": "BacBrewing",
    "mashcamp.shop": "MashCamp",
    "ontariobeerkegs.com": "OntarioBeerKegs",
    "aliexpress.com": "AliExpress",
    "aliexpress.us": "AliExpress",
    "homebrewfinds.com": "Homebrew Finds",
    "ssbrewtech.com": "Ss Brewtech",
    "spikebrewing.com": "Spike Brewing",
    "anvilbrewing.com": "Anvil Brewing",
    "grainfather.com": "Grainfather",
}


@dataclass
class AffiliateResult:
    original_url: str
    resolved_url: str
    affiliate_url: str
    merchant: str
    asin: Optional[str] = None
    region_detected: Optional[str] = None
    fingerprint: str = ""
    monetized: bool = False


def strip_www(host: str) -> str:
    host = host.lower().strip().split(":")[0]
    for prefix in ("www.", "m.", "mobile."):
        if host.startswith(prefix):
            host = host[len(prefix) :]
    return host


def is_safe_public_url(url: str) -> bool:
    """Prevent SSRF by allowing only http/https URLs pointing to public hosts."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.lower()
    if host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    except ValueError:
        # Domain name — check DNS only when resolving live; block obvious internal names
        if "." not in host:
            return False
    return True


def _check_resolved_host_safe(hostname: str) -> bool:
    try:
        infos = socket.getaddrinfo(hostname, None)
    except OSError:
        return False
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        except ValueError:
            return False
    return True


def extract_asin(url: str) -> Optional[str]:
    match = ASIN_REGEX.search(url)
    if match:
        return match.group(1).upper()
    return None


def detect_merchant(url: str) -> str:
    host = strip_www(urlparse(url).netloc)
    if host in MERCHANT_PRETTY_NAMES:
        return MERCHANT_PRETTY_NAMES[host]
    for known, label in MERCHANT_PRETTY_NAMES.items():
        if host.endswith("." + known):
            return label
    if not host:
        return "Online Store"
    base = host.split(".")[0]
    return base.replace("-", " ").title()


def clean_url(url: str) -> str:
    """Strip common tracking/affiliate query parameters while keeping product identifiers."""
    parsed = urlparse(url.strip())
    kept = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS_TO_STRIP
    ]
    cleaned = parsed._replace(query=urlencode(kept, doseq=True), fragment="")
    return urlunparse(cleaned)


def compute_fingerprint(resolved_url: str, asin: Optional[str] = None) -> str:
    """Generate deterministic SHA-256 fingerprint for deduplication."""
    parsed = urlparse(resolved_url)
    host = strip_www(parsed.netloc)
    if asin and host in AMAZON_DOMAINS:
        canonical = f"amazon:{AMAZON_DOMAINS[host]}:{asin}"
    else:
        canonical = f"{host}{parsed.path.rstrip('/')}?{parsed.query}".lower()
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


class AffiliateEngine:
    """Resolves redirects (optional) and applies worldwide affiliate tags."""

    def __init__(self, config: AffiliateConfig, resolve_redirects: bool = True) -> None:
        self.config = config
        self.resolve_redirects = resolve_redirects

    async def resolve_url(self, url: str, client: object | None = None) -> str:
        """Follow redirects for shorteners or blog outbound links safely."""
        if not self.resolve_redirects or not is_safe_public_url(url):
            return url

        host = strip_www(urlparse(url).netloc)
        should_resolve = host in SHORTENER_DOMAINS or "/go/" in url.lower() or "/out/" in url.lower()
        if not should_resolve:
            return url

        if client is None:
            return url

        try:
            if not _check_resolved_host_safe(host):
                return url
            response = await client.get(  # type: ignore[attr-defined]
                url,
                follow_redirects=True,
                timeout=8.0,
                headers={"User-Agent": "Mozilla/5.0 (compatible; HomebrewDealsBot/1.0)"},
            )
            final_url = str(response.url)
            if is_safe_public_url(final_url):
                return final_url
        except Exception:
            return url
        return url

    def rewrite(self, url: str, resolved_url: Optional[str] = None) -> AffiliateResult:
        """Synchronously rewrite a target URL into a monetized affiliate URL."""
        target = clean_url(resolved_url or url)
        parsed = urlparse(target)
        host = strip_www(parsed.netloc)
        merchant = detect_merchant(target)
        asin: Optional[str] = None
        region_detected: Optional[str] = None
        monetized = False
        affiliate_url = target

        # 1. Amazon Associates (multi-region)
        if host in AMAZON_DOMAINS:
            amz_country = AMAZON_DOMAINS[host]
            region_detected = AMAZON_REGION_TO_GROUP.get(amz_country, "GLOBAL")
            asin = extract_asin(target)
            tag = self.config.amazon_tags.get(amz_country) or self.config.amazon_tags.get("US", "")

            if asin:
                canonical_amz = f"https://www.{host}/dp/{asin}"
                if tag:
                    affiliate_url = f"{canonical_amz}?tag={quote(tag, safe='')}"
                    monetized = True
                else:
                    affiliate_url = canonical_amz
            elif tag:
                params = dict(parse_qsl(parsed.query, keep_blank_values=False))
                params["tag"] = tag
                affiliate_url = urlunparse(parsed._replace(query=urlencode(params)))
                monetized = True

            if self.config.geniuslink_domain and monetized:
                gdom = self.config.geniuslink_domain.rstrip("/")
                if not gdom.startswith("http"):
                    gdom = f"https://{gdom}"
                affiliate_url = f"{gdom}?url={quote(affiliate_url, safe='')}"

        # 2. eBay Partner Network (multi-region)
        elif host in EBAY_DOMAIN_MKRID:
            mkrid, ebay_region = EBAY_DOMAIN_MKRID[host]
            region_detected = ebay_region
            if self.config.ebay_campid:
                params = dict(parse_qsl(parsed.query, keep_blank_values=False))
                params.update(
                    {
                        "mkevt": "1",
                        "mkcid": "1",
                        "mkrid": mkrid,
                        "campid": self.config.ebay_campid,
                        "toolid": "10001",
                    }
                )
                affiliate_url = urlunparse(parsed._replace(query=urlencode(params)))
                monetized = True

        # 3. AliExpress deep-link wrapper
        elif host.endswith("aliexpress.com") or host.endswith("aliexpress.us"):
            region_detected = "GLOBAL"
            tpl = self.config.aliexpress_deeplink_template
            if tpl and "{url}" in tpl:
                affiliate_url = tpl.replace("{url}", quote(target, safe=""))
                monetized = True

        # 4. Merchant-specific affiliate network template (Awin, Impact, ShareASale, CJ, AvantLink)
        else:
            template = self._match_domain_map(host, self.config.merchant_templates)
            if template:
                affiliate_url = template.replace("{url}", quote(target, safe=""))
                monetized = True
            else:
                extra_params = self._match_domain_map(host, self.config.merchant_query_params)
                if extra_params:
                    params = dict(parse_qsl(parsed.query, keep_blank_values=False))
                    params.update(extra_params)
                    affiliate_url = urlunparse(parsed._replace(query=urlencode(params)))
                    monetized = True

        fingerprint = compute_fingerprint(target, asin=asin)
        return AffiliateResult(
            original_url=url,
            resolved_url=target,
            affiliate_url=affiliate_url,
            merchant=merchant,
            asin=asin,
            region_detected=region_detected,
            fingerprint=fingerprint,
            monetized=monetized,
        )

    @staticmethod
    def _match_domain_map(host: str, mapping: dict[str, object]) -> Optional[object]:
        if host in mapping:
            return mapping[host]
        for domain, val in mapping.items():
            if host.endswith("." + domain):
                return val
        return None
